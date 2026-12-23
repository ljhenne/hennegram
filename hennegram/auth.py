from __future__ import annotations

import hashlib
import re
import secrets
import uuid
from datetime import datetime, timedelta, timezone
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pwdlib import PasswordHash
from pwdlib.hashers.argon2 import Argon2Hasher
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session as DbSession
from sqlalchemy.orm import joinedload

from hennegram.config import settings
from hennegram.db import get_db
from hennegram.models import AuthIdentity, User
from hennegram.models import Session as SessionModel

LOCAL_PASSWORD_PROVIDER = "local_password"
USERNAME_PATTERN = re.compile(r"^[A-Za-z0-9_.-]+$")

password_hasher = PasswordHash((Argon2Hasher(),))
_dummy_password_hash: str | None = None

router = APIRouter()


def _get_dummy_password_hash() -> str:
    global _dummy_password_hash
    if _dummy_password_hash is None:
        _dummy_password_hash = password_hasher.hash("hennegram-dummy-password")
    return _dummy_password_hash


def hash_password(password: str) -> str:
    return password_hasher.hash(password)


def verify_password(password: str, secret_hash: str) -> bool:
    return password_hasher.verify(password, secret_hash)


def generate_session_token() -> str:
    return secrets.token_urlsafe(32)


def hash_session_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def set_session_cookie(response: Response, token: str) -> None:
    response.set_cookie(
        key=settings.session_cookie_name,
        value=token,
        max_age=settings.session_ttl_days * 86400,
        httponly=True,
        secure=settings.cookie_secure,
        samesite="lax",
        path="/",
    )


def clear_session_cookie(response: Response) -> None:
    response.delete_cookie(
        key=settings.session_cookie_name,
        httponly=True,
        secure=settings.cookie_secure,
        samesite="lax",
        path="/",
    )


def create_session(
    db: DbSession,
    *,
    user_id: uuid.UUID,
    auth_identity_id: uuid.UUID | None,
    device_label: str | None = None,
) -> tuple[SessionModel, str]:
    raw_token = generate_session_token()
    now = datetime.now(timezone.utc)
    session = SessionModel(
        user_id=user_id,
        auth_identity_id=auth_identity_id,
        token_hash=hash_session_token(raw_token),
        device_label=device_label,
        expires_at=now + timedelta(days=settings.session_ttl_days),
    )
    db.add(session)
    return session, raw_token


def extract_token(request: Request) -> str | None:
    auth_header = request.headers.get("authorization")
    if auth_header:
        scheme, _, value = auth_header.partition(" ")
        if scheme.lower() == "bearer" and value.strip():
            return value.strip()

    cookie_token = request.cookies.get(settings.session_cookie_name)
    if cookie_token and cookie_token.strip():
        return cookie_token.strip()

    return None


def lookup_active_session(db: DbSession, raw_token: str) -> SessionModel | None:
    token_hash = hash_session_token(raw_token)
    session = db.scalar(
        select(SessionModel)
        .options(joinedload(SessionModel.user))
        .where(SessionModel.token_hash == token_hash)
    )
    if session is None or session.revoked_at is not None:
        return None
    if _as_utc(session.expires_at) <= datetime.now(timezone.utc):
        return None
    return session


def get_active_session(
    request: Request,
    db: DbSession = Depends(get_db),
) -> SessionModel:
    raw_token = extract_token(request)
    if raw_token is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Not authenticated",
        )

    session = lookup_active_session(db, raw_token)
    if session is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired session",
        )
    return session


def get_current_user(session: SessionModel = Depends(get_active_session)) -> User:
    return session.user


def get_current_admin(user: User = Depends(get_current_user)) -> User:
    if not user.is_admin:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Admin access required",
        )
    return user


def get_optional_user(
    request: Request,
    db: DbSession = Depends(get_db),
) -> User | None:
    raw_token = extract_token(request)
    if raw_token is None:
        return None
    session = lookup_active_session(db, raw_token)
    return session.user if session is not None else None


class RegisterRequest(BaseModel):
    username: str = Field(min_length=3, max_length=64)
    password: str = Field(min_length=8, max_length=128)
    display_name: str | None = Field(default=None, max_length=128)
    device_label: str | None = Field(default=None, max_length=128)

    @field_validator("username")
    @classmethod
    def validate_username(cls, value: str) -> str:
        cleaned = value.strip()
        if len(cleaned) < 3 or len(cleaned) > 64:
            raise ValueError("Username must be between 3 and 64 characters")
        if not USERNAME_PATTERN.match(cleaned):
            raise ValueError(
                "Username may only contain letters, numbers, "
                "underscores, dots, and hyphens"
            )
        return cleaned

    @field_validator("display_name", "device_label")
    @classmethod
    def normalize_optional_text(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned or None


class LoginRequest(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=128)
    device_label: str | None = Field(default=None, max_length=128)

    @field_validator("username")
    @classmethod
    def strip_username(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Username is required")
        return cleaned

    @field_validator("device_label")
    @classmethod
    def normalize_device_label(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned or None


class UserResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    username: str
    display_name: str
    created_at: datetime


class AuthResponse(BaseModel):
    access_token: str
    token_type: Literal["bearer"] = "bearer"
    expires_at: datetime
    user: UserResponse


@router.post(
    "/auth/register",
    response_model=AuthResponse,
    status_code=status.HTTP_201_CREATED,
)
def register(
    payload: RegisterRequest,
    response: Response,
    db: DbSession = Depends(get_db),
) -> AuthResponse:
    existing = db.scalar(
        select(User.id).where(func.lower(User.username) == payload.username.lower())
    )
    if existing is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Username is already taken",
        )

    now = datetime.now(timezone.utc)
    user_id = uuid.uuid4()
    user = User(
        id=user_id,
        username=payload.username,
        display_name=payload.display_name or payload.username,
    )
    identity = AuthIdentity(
        id=uuid.uuid4(),
        user_id=user_id,
        provider=LOCAL_PASSWORD_PROVIDER,
        subject=str(user_id),
        secret_hash=hash_password(payload.password),
        last_used_at=now,
    )
    db.add(user)
    db.add(identity)
    session, raw_token = create_session(
        db,
        user_id=user_id,
        auth_identity_id=identity.id,
        device_label=payload.device_label,
    )

    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Username is already taken",
        ) from exc

    db.refresh(user)
    set_session_cookie(response, raw_token)
    return AuthResponse(
        access_token=raw_token,
        expires_at=session.expires_at,
        user=UserResponse.model_validate(user),
    )


@router.post("/auth/login", response_model=AuthResponse)
def login(
    payload: LoginRequest,
    response: Response,
    db: DbSession = Depends(get_db),
) -> AuthResponse:
    user = db.scalar(
        select(User).where(func.lower(User.username) == payload.username.lower())
    )
    identity: AuthIdentity | None = None
    if user is not None:
        identity = db.scalar(
            select(AuthIdentity).where(
                AuthIdentity.user_id == user.id,
                AuthIdentity.provider == LOCAL_PASSWORD_PROVIDER,
            )
        )

    if user is None or identity is None or identity.secret_hash is None:
        verify_password(payload.password, _get_dummy_password_hash())
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid username or password",
        )

    if not verify_password(payload.password, identity.secret_hash):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid username or password",
        )

    identity.last_used_at = datetime.now(timezone.utc)
    session, raw_token = create_session(
        db,
        user_id=user.id,
        auth_identity_id=identity.id,
        device_label=payload.device_label,
    )
    db.commit()

    set_session_cookie(response, raw_token)
    return AuthResponse(
        access_token=raw_token,
        expires_at=session.expires_at,
        user=UserResponse.model_validate(user),
    )


@router.post("/auth/logout", status_code=status.HTTP_204_NO_CONTENT)
def logout(
    response: Response,
    session: SessionModel = Depends(get_active_session),
    db: DbSession = Depends(get_db),
) -> Response:
    session.revoked_at = datetime.now(timezone.utc)
    db.commit()
    clear_session_cookie(response)
    response.status_code = status.HTTP_204_NO_CONTENT
    return response


@router.get("/me", response_model=UserResponse)
def me(user: User = Depends(get_current_user)) -> UserResponse:
    return UserResponse.model_validate(user)
