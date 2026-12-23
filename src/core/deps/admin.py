from typing import Annotated

from fastapi import Depends, HTTPException, Request, status

import core
from ..admin import ADMIN_SESSION_COOKIE, AdminSession, load_admin_session
from .cache import Cache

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
    admin = await load_admin_session(cache, token) if token else None
    if admin is None:
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED, 'ADMIN_SESSION_REQUIRED'
        )
    return admin


VerifyAdminOrigin = Depends(verify_admin_origin)
VerifyAdmin = Depends(get_admin)
Admin = Annotated[AdminSession, VerifyAdmin]
