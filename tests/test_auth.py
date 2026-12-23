from __future__ import annotations

import hashlib
import os
import threading
import uuid
from collections.abc import Generator
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, select
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import Session as DbSession
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import hennegram.models  # noqa: F401
from hennegram.auth import (
    _password_hash_semaphore,
    hash_password,
    verify_password,
)
from hennegram.db import Base, get_db
from hennegram.main import app
from hennegram.models import AuthIdentity, User
from hennegram.models import Session as SessionModel


@compiles(UUID, "sqlite")
def _compile_uuid_sqlite(element: object, compiler: object, **kw: object) -> str:
    return "CHAR(36)"


@pytest.fixture()
def db_session() -> Generator[DbSession, None, None]:
    test_db_url = os.environ.get("TEST_DATABASE_URL")
    if test_db_url:
        engine = create_engine(test_db_url)
    else:
        engine = create_engine(
            "sqlite:///:memory:",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )

        @event.listens_for(engine, "connect")
        def _set_sqlite_pragma(
            dbapi_connection: object, _connection_record: object
        ) -> None:
            cursor = dbapi_connection.cursor()  # type: ignore[attr-defined]
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.close()

    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    testing_session_local = sessionmaker(
        bind=engine, autoflush=False, expire_on_commit=False
    )

    def _override_get_db() -> Generator[DbSession, None, None]:
        db = testing_session_local()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = _override_get_db
    session = testing_session_local()
    try:
        yield session
    finally:
        session.close()
        app.dependency_overrides.clear()
        Base.metadata.drop_all(engine)
        engine.dispose()


@pytest.fixture()
def client(db_session: DbSession) -> Generator[TestClient, None, None]:
    with TestClient(app, base_url="https://testserver") as test_client:
        yield test_client


def test_register_creates_user_identity_and_hashed_session(
    client: TestClient, db_session: DbSession
) -> None:
    response = client.post(
        "/auth/register",
        json={
            "username": "Alice",
            "display_name": "Alice Henne",
            "password": "correct-horse-battery-staple",
            "device_label": "Web Browser",
        },
    )

    assert response.status_code == 201
    data = response.json()
    raw_token = data["access_token"]
    assert data["token_type"] == "bearer"
    assert data["user"]["username"] == "Alice"
    assert data["user"]["display_name"] == "Alice Henne"
    user_id = uuid.UUID(data["user"]["id"])
    assert user_id.version == 4

    set_cookie = response.headers.get("set-cookie", "")
    assert f"hennegram_session={raw_token}" in set_cookie
    assert "HttpOnly" in set_cookie
    assert "Secure" in set_cookie
    assert "SameSite=lax" in set_cookie

    db_session.expire_all()
    user = db_session.scalar(select(User).where(User.id == user_id))
    assert user is not None

    identity = db_session.scalar(
        select(AuthIdentity).where(AuthIdentity.user_id == user_id)
    )
    assert identity is not None
    assert identity.provider == "local_password"
    assert identity.subject == str(user_id)
    assert identity.secret_hash is not None
    assert identity.secret_hash.startswith("$argon2")
    assert "correct-horse-battery-staple" not in identity.secret_hash

    stored_session = db_session.scalar(
        select(SessionModel).where(SessionModel.user_id == user_id)
    )
    assert stored_session is not None
    assert stored_session.auth_identity_id == identity.id
    assert stored_session.device_label == "Web Browser"
    assert stored_session.token_hash != raw_token
    assert (
        stored_session.token_hash
        == hashlib.sha256(raw_token.encode("utf-8")).hexdigest()
    )
    assert stored_session.revoked_at is None


def test_register_rejects_case_insensitive_duplicate_username(
    client: TestClient,
) -> None:
    first = client.post(
        "/auth/register",
        json={"username": "Alice", "password": "strong-password-1"},
    )
    assert first.status_code == 201

    duplicate = client.post(
        "/auth/register",
        json={"username": "aLiCe", "password": "strong-password-2"},
    )
    assert duplicate.status_code == 409
    assert duplicate.json()["detail"] == "Username is already taken"


def test_register_validates_username_and_password(client: TestClient) -> None:
    short_pw = client.post(
        "/auth/register",
        json={"username": "bob", "password": "short"},
    )
    assert short_pw.status_code == 422

    bad_username = client.post(
        "/auth/register",
        json={"username": "bad name!", "password": "long-enough-password"},
    )
    assert bad_username.status_code == 422


def test_me_supports_bearer_and_cookie_and_rejects_unauthenticated(
    client: TestClient,
) -> None:
    assert client.get("/me").status_code == 401

    reg = client.post(
        "/auth/register",
        json={"username": "logan", "password": "strong-password-1"},
    )
    assert reg.status_code == 201
    token = reg.json()["access_token"]

    # Cookie-based auth (sent automatically by https TestClient)
    via_cookie = client.get("/me")
    assert via_cookie.status_code == 200
    assert via_cookie.json()["username"] == "logan"

    # Bearer-based auth without cookies
    client.cookies.clear()
    via_bearer = client.get("/me", headers={"Authorization": f"Bearer {token}"})
    assert via_bearer.status_code == 200
    assert via_bearer.json()["username"] == "logan"

    # Invalid bearer token
    bad = client.get("/me", headers={"Authorization": "Bearer not-a-real-token"})
    assert bad.status_code == 401


def test_login_case_insensitive_and_invalid_credentials(
    client: TestClient, db_session: DbSession
) -> None:
    reg = client.post(
        "/auth/register",
        json={"username": "Casey", "password": "strong-password-1"},
    )
    assert reg.status_code == 201
    client.cookies.clear()

    wrong_pw = client.post(
        "/auth/login",
        json={"username": "Casey", "password": "wrong-password"},
    )
    assert wrong_pw.status_code == 401

    unknown_user = client.post(
        "/auth/login",
        json={"username": "nobody", "password": "strong-password-1"},
    )
    assert unknown_user.status_code == 401

    ok = client.post(
        "/auth/login",
        json={
            "username": "casey",
            "password": "strong-password-1",
            "device_label": "iOS",
        },
    )
    assert ok.status_code == 200
    assert ok.json()["user"]["username"] == "Casey"
    assert ok.json()["access_token"] != reg.json()["access_token"]

    db_session.expire_all()
    identity = db_session.scalar(select(AuthIdentity))
    assert identity is not None
    assert identity.last_used_at is not None


def test_logout_revokes_only_current_session(
    client: TestClient, db_session: DbSession
) -> None:
    assert client.post("/auth/logout").status_code == 401

    reg = client.post(
        "/auth/register",
        json={"username": "jordan", "password": "strong-password-1"},
    )
    token_one = reg.json()["access_token"]

    login = client.post(
        "/auth/login",
        json={"username": "jordan", "password": "strong-password-1"},
    )
    token_two = login.json()["access_token"]

    # Logout session two via cookie
    logout_resp = client.post("/auth/logout")
    assert logout_resp.status_code == 204

    # Cookie and bearer for session two are now rejected
    assert client.get("/me").status_code == 401
    assert (
        client.get("/me", headers={"Authorization": f"Bearer {token_two}"}).status_code
        == 401
    )

    # Session one remains active
    still_ok = client.get("/me", headers={"Authorization": f"Bearer {token_one}"})
    assert still_ok.status_code == 200
    assert still_ok.json()["username"] == "jordan"

    # Confirm revoked_at was persisted for session two
    db_session.expire_all()
    revoked_hash = hashlib.sha256(token_two.encode("utf-8")).hexdigest()
    revoked_session = db_session.scalar(
        select(SessionModel).where(SessionModel.token_hash == revoked_hash)
    )
    assert revoked_session is not None
    assert revoked_session.revoked_at is not None


def test_expired_session_is_rejected(
    client: TestClient, db_session: DbSession
) -> None:
    reg = client.post(
        "/auth/register",
        json={"username": "taylor", "password": "strong-password-1"},
    )
    token = reg.json()["access_token"]
    token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()

    stored = db_session.scalar(
        select(SessionModel).where(SessionModel.token_hash == token_hash)
    )
    assert stored is not None
    stored.expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
    db_session.commit()

    assert client.get("/me").status_code == 401
    assert (
        client.get("/me", headers={"Authorization": f"Bearer {token}"}).status_code
        == 401
    )


def test_html_home_page_auth_flow(client: TestClient) -> None:
    logged_out = client.get("/")
    assert logged_out.status_code == 200
    assert "text/html" in logged_out.headers["content-type"]
    assert "/static/styles.css" in logged_out.text
    assert "/static/auth.js" in logged_out.text
    assert 'id="login-form"' in logged_out.text
    assert 'id="register-form"' in logged_out.text

    css_resp = client.get("/static/styles.css")
    assert css_resp.status_code == 200
    assert "text/css" in css_resp.headers["content-type"]

    js_resp = client.get("/static/auth.js")
    assert js_resp.status_code == 200
    assert "javascript" in js_resp.headers["content-type"]

    reg = client.post(
        "/auth/register",
        json={"username": "Sam_1", "password": "strong-password-1"},
    )
    assert reg.status_code == 201

    logged_in = client.get("/")
    assert logged_in.status_code == 200
    assert "You're logged in as <strong>Sam_1</strong>" in logged_in.text
    assert 'id="logout-btn"' in logged_in.text

    assert client.post("/auth/logout").status_code == 204

    after_logout = client.get("/")
    assert after_logout.status_code == 200
    assert 'id="login-form"' in after_logout.text


def test_home_page_uses_relative_static_urls_behind_https_proxy(
    db_session: DbSession,
) -> None:
    with TestClient(app, base_url="http://testserver") as http_client:
        response = http_client.get("/", headers={"X-Forwarded-Proto": "https"})

    assert response.status_code == 200
    assert 'href="/static/styles.css"' in response.text
    assert 'src="/static/auth.js"' in response.text
    assert "http://testserver/static/" not in response.text


def test_password_hashing_uses_bounded_concurrency() -> None:
    assert isinstance(_password_hash_semaphore, threading.Semaphore)
    assert _password_hash_semaphore.acquire(blocking=False) is True
    assert _password_hash_semaphore.acquire(blocking=False) is True
    assert _password_hash_semaphore.acquire(blocking=False) is False
    _password_hash_semaphore.release()
    _password_hash_semaphore.release()

    hashed = hash_password("strong-password-1")
    assert verify_password("strong-password-1", hashed) is True
    assert verify_password("wrong-password", hashed) is False
