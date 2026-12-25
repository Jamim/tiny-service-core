from typing import Annotated

from fastapi import Depends, HTTPException, Request, status

import core
from ..admin import ADMIN_SESSION_COOKIE, AdminSession, load_admin_session
from .cache import Cache

# sent with requests a page makes by itself, which don't prolong a session
ADMIN_BACKGROUND_HEADER = 'Admin-Background'

SAFE_METHODS = {'GET', 'HEAD', 'OPTIONS'}


def verify_admin_origin(request: Request) -> None:
    """Refuse changes requested by pages of other hosts.

    SameSite cookies alone don't protect from other subdomains.
    """
    if (
        request.method not in SAFE_METHODS
        and request.headers.get('Origin') != core.settings.admin_origin
    ):
        raise HTTPException(status.HTTP_403_FORBIDDEN, 'ORIGIN_NOT_ALLOWED')


async def get_admin(request: Request, cache: Cache) -> AdminSession:
    token = request.cookies.get(ADMIN_SESSION_COOKIE)
    is_used = ADMIN_BACKGROUND_HEADER not in request.headers
    admin = (
        await load_admin_session(cache, token, is_used=is_used)
        if token
        else None
    )
    if admin is None:
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED, 'ADMIN_SESSION_REQUIRED'
        )
    return admin


VerifyAdminOrigin = Depends(verify_admin_origin)
VerifyAdmin = Depends(get_admin)
Admin = Annotated[AdminSession, VerifyAdmin]
