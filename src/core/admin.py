import json
import secrets
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Literal

from fastapi import HTTPException, status
from redis.asyncio.client import Redis

from .crypto import get_key_hash

ADMIN_SESSION_COOKIE = '__Host-admin_session'
ADMIN_SESSION_IDLE_TTL = 1800  # 30 minutes
ADMIN_SESSION_MAX_AGE = 43200  # 12 hours

ADMIN_CONFIRM_TTL = 120  # 2 minutes

SESSION_PREFIX = 'common:admin-session'

type AdminAction = Literal['maintenance-on']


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


async def load_admin_session(
    cache: Redis, token: str, *, is_used: bool = True
) -> AdminSession | None:
    """Return the session of a token, and prolong it if it's used."""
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

    if is_used:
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


def confirmation_key(admin: AdminSession, action: AdminAction) -> str:
    return f'common:admin-confirm:{admin.token_hash}:{action}'


async def confirm_admin_action(
    cache: Redis, admin: AdminSession, action: AdminAction
) -> None:
    """Allow one action after the admin has entered a fresh code."""
    await cache.set(confirmation_key(admin, action), 1, ex=ADMIN_CONFIRM_TTL)


async def use_admin_confirmation(
    cache: Redis, admin: AdminSession, action: AdminAction
) -> None:
    # a single DELETE, so two requests can't use the same confirmation
    if not await cache.delete(confirmation_key(admin, action)):
        raise HTTPException(status.HTTP_403_FORBIDDEN, 'CODE_REQUIRED')


def log_admin_event(
    event: str, admin_id: int | None, **details: str | int | None
) -> None:
    """Write a JSON line to the container's log.

    It's printed, because services don't configure logging: Python drops
    info messages then, and Sentry reports warnings as problems.
    """
    line = {
        'time': datetime.now(UTC).isoformat(timespec='seconds'),
        'event': event,
        'admin_id': admin_id,
        **details,
    }
    print(json.dumps(line, ensure_ascii=False), flush=True)
