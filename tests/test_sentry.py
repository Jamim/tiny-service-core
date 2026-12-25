import json
from unittest.mock import ANY, patch

import pytest
import sentry_sdk
from fastapi.testclient import TestClient
from sentry_sdk.transport import Transport

from core import make_app, settings


@patch('sentry_sdk.init')
@patch.object(settings, 'sentry_dsn', 'sentry-dsn')
def test_sentry(init, api):
    make_app()

    init.assert_called_once_with(
        dsn=settings.sentry_dsn,
        environment=settings.app_env,
        traces_sample_rate=settings.traces_sample_rate,
        integrations=[ANY],
    )


@pytest.fixture
def sent():
    """Whatever would be sent to Sentry."""
    payloads = []

    class FakeTransport(Transport):
        def capture_envelope(self, envelope):
            for item in envelope.items:
                payloads.append(item.payload.get_bytes().decode())

    init = sentry_sdk.init

    with (
        patch.object(settings, 'sentry_dsn', 'https://key@sentry.test/1'),
        patch(
            'sentry_sdk.init',
            lambda **kwargs: init(**kwargs, transport=FakeTransport),
        ),
    ):
        yield payloads

    sentry_sdk.get_global_scope().set_client(None)


@pytest.mark.parametrize(
    ('origin', 'is_sent'), ((None, True), ('https://admin.test', False))
)
def test_sentry_gets_no_admin_requests(api, sent, origin, is_sent):
    """Passwords, codes and cookies are in requests to an admin API."""

    def fail(data: dict[str, str]):
        raise RuntimeError(len(data))

    api.add_public_api = lambda router: router.add_api_route(
        '/fail', fail, methods=['POST']
    )
    with (
        patch.object(settings, 'admin_origin', origin),
        TestClient(make_app(), raise_server_exceptions=False) as client,
    ):
        response = client.post(
            '/api/v1/core/fail',
            json={'word': 'MARKER-BODY'},
            headers={'Cookie': 'x=MARKER-COOKIE'},
        )
    sentry_sdk.flush()

    assert response.status_code == 500
    assert any('RuntimeError' in payload for payload in sent)
    assert ('MARKER' in json.dumps(sent)) is is_sent
