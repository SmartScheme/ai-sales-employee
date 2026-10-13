import secrets
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import hash_api_key
from app.modules.identity.domain.passwords import (
    DUMMY_HASH,
    hash_password,
    validate_password,
    verify_password,
)
from app.modules.identity.infrastructure.models import UserModel, UserSessionModel

SESSION_TTL = timedelta(days=7)


class EmailTakenError(Exception):
    pass


@dataclass(frozen=True)
class AuthenticatedUser:
    id: UUID
    tenant_id: UUID
    email: str
    full_name: str | None
    role: str


def _normalize(email: str) -> str:
    return email.strip().lower()


def _to_user(m: UserModel) -> AuthenticatedUser:
    return AuthenticatedUser(m.id, m.tenant_id, m.email, m.full_name, m.role)


async def create_user(
    session: AsyncSession,
    tenant_id: UUID,
    email: str,
    password: str,
    full_name: str | None = None,
    role: str = "manager",
) -> AuthenticatedUser:
    validate_password(password)
    user = UserModel(
        tenant_id=tenant_id,
        email=_normalize(email),
        full_name=full_name,
        password_hash=hash_password(password),
        role=role,
    )
    session.add(user)
    try:
        await session.flush()
    except IntegrityError as exc:
        await session.rollback()
        raise EmailTakenError(email) from exc
    return _to_user(user)


async def authenticate(
    session: AsyncSession, email: str, password: str
) -> AuthenticatedUser | None:
    user = await session.scalar(
        select(UserModel).where(UserModel.email == _normalize(email), UserModel.is_active.is_(True))
    )
    ok = verify_password(password, user.password_hash if user else DUMMY_HASH)
    if not (user and ok):
        return None
    user.last_login_at = datetime.now(UTC)
    return _to_user(user)


async def open_session(session: AsyncSession, user_id: UUID) -> tuple[str, datetime]:
    raw = secrets.token_urlsafe(32)
    expires = datetime.now(UTC) + SESSION_TTL
    session.add(UserSessionModel(user_id=user_id, token_hash=hash_api_key(raw), expires_at=expires))
    return raw, expires


async def resolve_session(session: AsyncSession, raw_token: str) -> AuthenticatedUser | None:
    row = (
        await session.execute(
            select(UserModel)
            .join(UserSessionModel, UserSessionModel.user_id == UserModel.id)
            .where(
                UserSessionModel.token_hash == hash_api_key(raw_token),
                UserSessionModel.revoked_at.is_(None),
                UserSessionModel.expires_at > datetime.now(UTC),
                UserModel.is_active.is_(True),
            )
        )
    ).scalar_one_or_none()
    return _to_user(row) if row else None


async def revoke_session(session: AsyncSession, raw_token: str) -> None:
    await session.execute(
        update(UserSessionModel)
        .where(UserSessionModel.token_hash == hash_api_key(raw_token))
        .values(revoked_at=datetime.now(UTC))
    )


class InvalidCredentialsError(Exception):
    pass


async def change_password(
    session: AsyncSession, user_id: UUID, current: str, new: str, keep_token: str | None
) -> None:
    """Verify the current password, set the new one and sign out every other session."""
    user = await session.get(UserModel, user_id)
    if user is None or not verify_password(current, user.password_hash):
        raise InvalidCredentialsError
    validate_password(new)
    user.password_hash = hash_password(new)
    stmt = (
        update(UserSessionModel)
        .where(UserSessionModel.user_id == user_id, UserSessionModel.revoked_at.is_(None))
        .values(revoked_at=datetime.now(UTC))
    )
    if keep_token:
        stmt = stmt.where(UserSessionModel.token_hash != hash_api_key(keep_token))
    await session.execute(stmt)
