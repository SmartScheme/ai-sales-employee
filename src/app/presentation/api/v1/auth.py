from fastapi import APIRouter, HTTPException, Request, Response, status
from pydantic import BaseModel, Field

from app.core.config import get_settings
from app.modules.identity.application import service
from app.modules.identity.application.rate_limit import login_limiter
from app.modules.identity.domain.passwords import WeakPasswordError
from app.presentation.api.deps import SESSION_COOKIE, CurrentUser, DbSession

router = APIRouter(prefix="/auth", tags=["auth"])


class LoginIn(BaseModel):
    email: str = Field(min_length=3, max_length=320)
    password: str = Field(min_length=1, max_length=200)


@router.post("/login")
async def login(body: LoginIn, request: Request, response: Response, session: DbSession) -> dict:
    client_ip = request.client.host if request.client else "unknown"
    keys = (f"ip:{client_ip}", f"email:{body.email.strip().lower()}")
    if not all(login_limiter.hit(k) for k in keys):
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "Too many attempts, try later")
    user = await service.authenticate(session, body.email, body.password)
    if user is None:
        await session.commit()
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid email or password")
    for k in keys:
        login_limiter.reset(k)
    token, expires = await service.open_session(session, user.id)
    await session.commit()
    response.set_cookie(
        SESSION_COOKIE,
        token,
        expires=expires,
        httponly=True,
        secure=get_settings().public_base_url.startswith("https://")
        and request.url.scheme == "https",
        samesite="lax",
        path="/",
    )
    return {"email": user.email, "full_name": user.full_name, "role": user.role}


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
async def logout(request: Request, response: Response, session: DbSession) -> None:
    token = request.cookies.get(SESSION_COOKIE)
    if token:
        await service.revoke_session(session, token)
        await session.commit()
    response.delete_cookie(SESSION_COOKIE, path="/")


@router.get("/session")
async def current(user: CurrentUser) -> dict:
    if user is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Not authenticated")
    return {"email": user.email, "full_name": user.full_name, "role": user.role}


class PasswordChangeIn(BaseModel):
    current_password: str = Field(min_length=1, max_length=200)
    new_password: str = Field(min_length=1, max_length=200)


@router.post("/change-password", status_code=status.HTTP_204_NO_CONTENT)
async def change_password(
    body: PasswordChangeIn, request: Request, user: CurrentUser, session: DbSession
) -> None:
    if user is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Not authenticated")
    if not request.headers.get("x-requested-with"):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Missing CSRF header")
    if not login_limiter.hit(f"pwchange:{user.id}"):
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "Too many attempts, try later")
    try:
        await service.change_password(
            session,
            user.id,
            body.current_password,
            body.new_password,
            keep_token=request.cookies.get(SESSION_COOKIE),
        )
    except service.InvalidCredentialsError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Current password is wrong") from exc
    except WeakPasswordError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc
    await session.commit()
