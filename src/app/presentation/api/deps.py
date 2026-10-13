from typing import Annotated

from fastapi import Depends, Header, HTTPException, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_session
from app.modules.identity.application.service import AuthenticatedUser, resolve_session
from app.modules.tenant.application.queries import get_tenant, get_tenant_by_api_key
from app.modules.tenant.domain.entities import Tenant
from app.modules.voice.infrastructure.vapi_client import VapiClient

DbSession = Annotated[AsyncSession, Depends(get_session)]

SESSION_COOKIE = "ase_session"
CSRF_HEADER = "x-requested-with"
_SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}


async def current_user(request: Request, session: DbSession) -> AuthenticatedUser | None:
    token = request.cookies.get(SESSION_COOKIE)
    return await resolve_session(session, token) if token else None


async def current_tenant(
    request: Request,
    session: DbSession,
    user: Annotated[AuthenticatedUser | None, Depends(current_user)],
    x_api_key: Annotated[str | None, Header()] = None,
) -> Tenant:
    """Machine clients use X-API-Key; the dashboard uses an HttpOnly session cookie."""
    if x_api_key:
        tenant = await get_tenant_by_api_key(session, x_api_key)
    elif user is not None:
        # A custom header cannot be set cross-site without a CORS preflight, which we never
        # grant, so requiring it on writes blocks CSRF for cookie-authenticated requests.
        if request.method not in _SAFE_METHODS and not request.headers.get(CSRF_HEADER):
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Missing CSRF header")
        tenant = await get_tenant(session, user.tenant_id)
        tenant = tenant if tenant and tenant.is_active else None
    else:
        tenant = None
    if tenant is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Not authenticated")
    return tenant


async def require_owner(
    user: Annotated[AuthenticatedUser | None, Depends(current_user)],
    x_api_key: Annotated[str | None, Header()] = None,
) -> None:
    """Destructive actions: API keys (integrations) or dashboard users with the owner role."""
    if x_api_key:
        return  # the key itself is validated by current_tenant
    if user is None or user.role != "owner":
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only the agency owner can do this")


def vapi_client(request: Request) -> VapiClient:
    return request.app.state.vapi


CurrentTenant = Annotated[Tenant, Depends(current_tenant)]
CurrentUser = Annotated[AuthenticatedUser | None, Depends(current_user)]
OwnerOnly = Depends(require_owner)
Vapi = Annotated[VapiClient, Depends(vapi_client)]
