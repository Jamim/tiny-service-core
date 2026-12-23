import json
import secrets
import time
from dataclasses import dataclass

from redis.asyncio.client import Redis

from .crypto import get_key_hash

ADMIN_SESSION_COOKIE = '__Host-admin_session'
ADMIN_SESSION_IDLE_TTL = 1800  # 30 minutes
ADMIN_SESSION_MAX_AGE = 43200  # 12 hours

SESSION_PREFIX = 'common:admin-session'


@dataclass(frozen=True)
class AdminSession:
    id: int
    name: str
    token_hash: str


def session_key(token_hash: str) -> str:
    return f'{SESSION_PREFIX}:{token_hash}'


async def create_admin_session(cache: Redis, admin_id: int, name: str) -> str:
    """Start a session and return its token, which isn't stored."""
    token = secrets.token_urlsafe(32)
    value = {'id': admin_id, 'name': name, 'started_at': int(time.time())}
    await cache.set(
        session_key(get_key_hash(token)),
        json.dumps(value),
        ex=ADMIN_SESSION_IDLE_TTL,
    )
    return token


async def load_admin_session(cache: Redis, token: str) -> AdminSession | None:
    """Return the session of a token and prolongs it."""
    token_hash = get_key_hash(token)
    key = session_key(token_hash)
    value = await cache.get(key)
    if value is None:
        return None

    session = json.loads(value)
    time_left = session['started_at'] + ADMIN_SESSION_MAX_AGE - time.time()
    if time_left < 1:
        await cache.delete(key)
        return None

    # EXPIRE doesn't recreate a session that has just been ended
    await cache.expire(key, min(ADMIN_SESSION_IDLE_TTL, int(time_left)))

    return AdminSession(
        id=session['id'], name=session['name'], token_hash=token_hash
    )


async def end_admin_session(cache: Redis, token_hash: str) -> None:
    await cache.delete(session_key(token_hash))


async def end_all_admin_sessions(cache: Redis, admin_id: int) -> None:
    async for key in cache.scan_iter(f'{SESSION_PREFIX}:*'):
        value = await cache.get(key)
        if value is not None and json.loads(value)['id'] == admin_id:
            await cache.delete(key)
