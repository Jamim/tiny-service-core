import asyncio
import json
import time
from datetime import UTC, datetime, timedelta
from unittest.mock import patch

import pytest
from fakeredis import FakeAsyncRedis, FakeServer
from fastapi import HTTPException, status
from fastapi.testclient import TestClient

from core import get_key_hash, make_app, settings
from core.admin import (
    ADMIN_SESSION_COOKIE,
    AdminSession,
    confirm_admin_action,
    create_admin_session,
    end_admin_session,
    end_all_admin_sessions,
    log_admin_event,
    use_admin_confirmation,
)
from core.deps import Admin

ORIGIN = 'https://admin.test'
ORIGIN_HEADERS = {'Origin': ORIGIN}
URL = '/api/v1/admin/core/thing'
OPEN_URL = '/api/v1/admin/core/open'


@pytest.fixture
def server():
    return FakeServer()


@pytest.fixture
def redis(server):
    """Run a coroutine function with its own client of the shared server."""

    def run(func, *args):
        async def call():
            async with FakeAsyncRedis(server=server) as cache:
                return await func(cache, *args)

        return asyncio.run(call())

    return run


@pytest.fixture
def client(api, server):
    def thing(admin: Admin):
        return {'id': admin.id, 'name': admin.name}

    def add_admin_api(router):
        router.add_api_route('/thing', thing, methods=['GET', 'POST'])

    def add_admin_open_api(router):
        router.add_api_route('/open', lambda: 'ok', methods=['POST'])

    api.add_admin_api = add_admin_api
    api.add_admin_open_api = add_admin_open_api

    with (
        patch.object(settings, 'admin_origin', ORIGIN),
        patch(
            'redis.asyncio.client.Redis.from_url',
            lambda url: FakeAsyncRedis(server=server),
        ),
        TestClient(make_app(), base_url=ORIGIN) as client,
    ):
        yield client


@pytest.fixture
def token(client, redis):
    token = redis(create_admin_session, 1, 'Alice')
    client.cookies.set(ADMIN_SESSION_COOKIE, token)
    return token


def session_key(token):
    return f'common:admin-session:{get_key_hash(token)}'


def set_started(redis, token, seconds_ago):
    async def update(cache):
        key = session_key(token)
        value = json.loads(await cache.get(key))
        value['started_at'] = int(time.time()) - seconds_ago
        await cache.set(key, json.dumps(value), keepttl=True)

    redis(update)


def get_ttl(redis, token):
    async def ttl(cache):
        return await cache.ttl(session_key(token))

    return redis(ttl)


def assert_refused(response, status_code, detail):
    assert response.status_code == status_code
    assert response.json() == {'detail': detail}


def assert_no_session(response):
    assert_refused(
        response, status.HTTP_401_UNAUTHORIZED, 'ADMIN_SESSION_REQUIRED'
    )


def test_no_session(client):
    assert_no_session(client.get(URL))


@pytest.mark.parametrize('credentials', ('user-token', settings.app_key))
def test_other_credentials_refused(client, credentials):
    headers = {'Authorization': f'Bearer {credentials}'}
    assert_no_session(client.get(URL, headers=headers))


def test_session_gives_admin(client, token):
    response = client.get(URL)
    assert response.status_code == status.HTTP_200_OK
    assert response.json() == {'id': 1, 'name': 'Alice'}


def test_unknown_token(client):
    client.cookies.set(ADMIN_SESSION_COOKIE, 'unknown')
    assert_no_session(client.get(URL))


def test_token_is_stored_hashed(token, redis):
    async def get_all(cache):
        return [
            (key.decode(), (await cache.get(key)).decode())
            for key in await cache.keys('*')
        ]

    stored = redis(get_all)
    assert [key for key, _ in stored] == [session_key(token)]
    assert token not in str(stored)


@pytest.mark.parametrize(
    'headers',
    ({}, {'Origin': 'https://api.example.com'}, {'Origin': 'null'}),
)
@pytest.mark.parametrize('url', (URL, OPEN_URL))
def test_origin(client, token, url, headers):
    assert_refused(
        client.post(url, headers=headers),
        status.HTTP_403_FORBIDDEN,
        'ORIGIN_NOT_ALLOWED',
    )


def test_origin_allowed(client, token):
    response = client.post(URL, headers=ORIGIN_HEADERS)
    assert response.status_code == status.HTTP_200_OK


def test_get_needs_no_origin(client, token):
    assert client.get(URL).status_code == status.HTTP_200_OK


def test_session_renewed(client, token, redis):
    async def shorten(cache):
        await cache.expire(session_key(token), 10)

    redis(shorten)
    client.get(URL)

    assert 1700 < get_ttl(redis, token) <= 1800


def test_background_request_does_not_renew(client, token, redis):
    """A page that only refreshes itself isn't used by anyone."""

    async def set_ttl(cache, ttl):
        (key,) = await cache.keys('common:admin-session:*')
        await cache.expire(key, ttl)

    async def get_ttl(cache):
        (key,) = await cache.keys('common:admin-session:*')
        return await cache.ttl(key)

    redis(set_ttl, 60)
    headers = {'Admin-Background': '1'}
    assert client.get(URL, headers=headers).status_code == status.HTTP_200_OK
    assert redis(get_ttl) <= 60

    assert client.get(URL).status_code == status.HTTP_200_OK
    assert redis(get_ttl) > 60


def test_session_max_age(client, token, redis):
    set_started(redis, token, 43_100)
    assert client.get(URL).status_code == status.HTTP_200_OK
    assert 0 < get_ttl(redis, token) <= 100

    set_started(redis, token, 43_201)
    assert_no_session(client.get(URL))


def test_ended_session_not_revived(client, token, redis):
    redis(end_admin_session, get_key_hash(token))
    assert_no_session(client.get(URL))
    assert get_ttl(redis, token) == -2


def test_end_all_sessions(client, redis):
    first, second = (redis(create_admin_session, 1, 'Alice') for _ in range(2))
    other = redis(create_admin_session, 2, 'Yaraslau')

    redis(end_all_admin_sessions, 1)

    assert get_ttl(redis, first) == get_ttl(redis, second) == -2
    assert get_ttl(redis, other) > 0


def test_open_api_without_session(client):
    response = client.post(OPEN_URL, headers=ORIGIN_HEADERS)
    assert response.status_code == status.HTTP_200_OK


@pytest.mark.parametrize('origin', (None, ''))
def test_not_mounted_without_origin(api, origin):
    def add_api(router):
        router.add_api_route('/thing', lambda: 'ok', methods=['GET'])

    api.add_admin_api = api.add_admin_open_api = add_api

    with patch.object(settings, 'admin_origin', origin):
        app = make_app()

    response = TestClient(app).get(URL)
    assert response.status_code == status.HTTP_404_NOT_FOUND


def make_session(token_hash):
    return AdminSession(id=1, name='Alice', token_hash=token_hash)


def assert_code_required(redis, session):
    with pytest.raises(HTTPException) as exc_info:
        redis(use_admin_confirmation, session, 'maintenance-on')

    assert exc_info.value.status_code == status.HTTP_403_FORBIDDEN
    assert exc_info.value.detail == 'CODE_REQUIRED'


def test_confirmation_works_once(redis):
    session = make_session('foo')
    redis(confirm_admin_action, session, 'maintenance-on')

    redis(use_admin_confirmation, session, 'maintenance-on')
    assert_code_required(redis, session)


def test_confirmation_is_per_session(redis):
    redis(confirm_admin_action, make_session('foo'), 'maintenance-on')
    assert_code_required(redis, make_session('bar'))


def test_confirmation_expires(redis):
    redis(confirm_admin_action, make_session('foo'), 'maintenance-on')

    async def get_ttl(cache):
        return await cache.ttl('common:admin-confirm:foo:maintenance-on')

    assert 0 < redis(get_ttl) <= 120


def test_log_admin_event(capsys):
    log_admin_event('maintenance_on', 1, reason='Оновлення\nDB')

    lines = capsys.readouterr().out.splitlines()
    assert len(lines) == 1
    event = json.loads(lines[0])
    logged_at = datetime.fromisoformat(event.pop('time'))
    assert abs(datetime.now(UTC) - logged_at) < timedelta(minutes=1)
    assert event == {
        'event': 'maintenance_on',
        'admin_id': 1,
        'reason': 'Оновлення\nDB',
    }
