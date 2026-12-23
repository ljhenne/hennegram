from __future__ import annotations

import hashlib
import os
import re
import uuid
from collections.abc import Generator
from datetime import datetime, timedelta, timezone

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, select
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import Session as DbSession
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import hennegram.models  # noqa: F401
from hennegram.admin import main as admin_cli_main
from hennegram.db import Base, get_db
from hennegram.main import app
from hennegram.models import AuthIdentity, User
from hennegram.models import Session as SessionModel


@compiles(UUID, "sqlite")
def _compile_uuid_sqlite(element: object, compiler: object, **kw: object) -> str:
    return "CHAR(36)"


@pytest.fixture()
def session_factory() -> Generator[sessionmaker[DbSession], None, None]:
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
    try:
        yield testing_session_local
    finally:
        app.dependency_overrides.clear()
        Base.metadata.drop_all(engine)
        engine.dispose()


@pytest.fixture()
def db_session(
    session_factory: sessionmaker[DbSession],
) -> Generator[DbSession, None, None]:
    session = session_factory()
    try:
        yield session
    finally:
        session.close()


@pytest.fixture()
def client(db_session: DbSession) -> Generator[TestClient, None, None]:
    with TestClient(app, base_url="https://testserver") as test_client:
        yield test_client


def _extract_row_cells(html: str, user_id: str) -> list[str]:
    rows = re.findall(r"<tr>(.*?)</tr>", html, flags=re.DOTALL)
    for row in rows:
        if user_id in row:
            cells = re.findall(r"<td[^>]*>(.*?)</td>", row, flags=re.DOTALL)
            return [cell.strip() for cell in cells]
    raise AssertionError(f"Row for user {user_id} not found in HTML")


def test_register_defaults_is_admin_false(
    client: TestClient, db_session: DbSession
) -> None:
    response = client.post(
        "/auth/register",
        json={
            "username": "regular_user",
            "password": "strong-password-1",
            "is_admin": True,
        },
    )
    assert response.status_code == 201
    user_id = uuid.UUID(response.json()["user"]["id"])

    db_session.expire_all()
    user = db_session.scalar(select(User).where(User.id == user_id))
    assert user is not None
    assert user.is_admin is False


def test_admin_page_returns_401_when_unauthenticated(client: TestClient) -> None:
    response = client.get("/admin")
    assert response.status_code == 401


def test_admin_page_returns_403_for_non_admin(client: TestClient) -> None:
    reg = client.post(
        "/auth/register",
        json={"username": "member", "password": "strong-password-1"},
    )
    assert reg.status_code == 201
    token = reg.json()["access_token"]

    # Cookie auth
    assert client.get("/admin").status_code == 403

    # Bearer auth
    client.cookies.clear()
    bearer_resp = client.get("/admin", headers={"Authorization": f"Bearer {token}"})
    assert bearer_resp.status_code == 403


def test_admin_page_renders_users_with_accurate_last_login_and_session_counts(
    client: TestClient, db_session: DbSession
) -> None:
    # 1. Admin user: 2 active sessions, 1 revoked session, 1 expired session
    admin_reg = client.post(
        "/auth/register",
        json={
            "username": "admin_alice",
            "display_name": "Alice Admin",
            "password": "strong-password-1",
        },
    )
    assert admin_reg.status_code == 201
    admin_id = uuid.UUID(admin_reg.json()["user"]["id"])
    admin_token = admin_reg.json()["access_token"]

    admin_login_2 = client.post(
        "/auth/login",
        json={"username": "admin_alice", "password": "strong-password-1"},
    )
    assert admin_login_2.status_code == 200

    admin_login_revoked = client.post(
        "/auth/login",
        json={"username": "admin_alice", "password": "strong-password-1"},
    )
    assert admin_login_revoked.status_code == 200
    assert client.post("/auth/logout").status_code == 204

    admin_login_expired = client.post(
        "/auth/login",
        json={"username": "admin_alice", "password": "strong-password-1"},
    )
    assert admin_login_expired.status_code == 200
    expired_token = admin_login_expired.json()["access_token"]
    expired_hash = hashlib.sha256(expired_token.encode("utf-8")).hexdigest()

    # 2. Multi-identity user: 1 active session + 2 auth_identities (no fan-out)
    client.cookies.clear()
    bob_reg = client.post(
        "/auth/register",
        json={
            "username": "bob_user",
            "display_name": "Bob Example",
            "password": "strong-password-1",
        },
    )
    assert bob_reg.status_code == 201
    bob_id = uuid.UUID(bob_reg.json()["user"]["id"])

    # 3. Dormant user: 0 active sessions and last_used_at = None
    client.cookies.clear()
    dormant_reg = client.post(
        "/auth/register",
        json={
            "username": "dormant_carol",
            "display_name": "Carol Dormant",
            "password": "strong-password-1",
        },
    )
    assert dormant_reg.status_code == 201
    dormant_id = uuid.UUID(dormant_reg.json()["user"]["id"])
    assert client.post("/auth/logout").status_code == 204

    # Adjust DB records directly for deterministic assertions
    admin_user = db_session.get(User, admin_id)
    assert admin_user is not None
    admin_user.is_admin = True

    expired_session = db_session.scalar(
        select(SessionModel).where(SessionModel.token_hash == expired_hash)
    )
    assert expired_session is not None
    expired_session.expires_at = datetime.now(timezone.utc) - timedelta(minutes=5)

    bob_local_identity = db_session.scalar(
        select(AuthIdentity).where(AuthIdentity.user_id == bob_id)
    )
    assert bob_local_identity is not None
    bob_local_identity.last_used_at = datetime(
        2026, 12, 19, 10, 0, 0, tzinfo=timezone.utc
    )

    bob_latest_login = datetime(2026, 12, 20, 15, 30, 0, tzinfo=timezone.utc)
    db_session.add(
        AuthIdentity(
            id=uuid.uuid4(),
            user_id=bob_id,
            provider="oidc_example",
            subject="sub-bob-123",
            secret_hash=None,
            last_used_at=bob_latest_login,
        )
    )

    dormant_identity = db_session.scalar(
        select(AuthIdentity).where(AuthIdentity.user_id == dormant_id)
    )
    assert dormant_identity is not None
    dormant_identity.last_used_at = None

    db_session.commit()

    response = client.get(
        "/admin",
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    assert response.status_code == 200
    assert "text/html" in response.headers["content-type"]

    html = response.text
    assert 'href="/static/styles.css"' in html
    assert "<style" not in html.lower()
    assert "style=" not in html.lower()
    assert "<form" not in html.lower()

    admin_cells = _extract_row_cells(html, str(admin_id))
    assert admin_cells[0] == str(admin_id)
    assert admin_cells[1] == "admin_alice"
    assert admin_cells[2] == "Alice Admin"
    assert admin_cells[3].endswith("UTC")
    assert admin_cells[4].endswith("UTC")
    assert admin_cells[5] == "2"

    bob_cells = _extract_row_cells(html, str(bob_id))
    assert bob_cells[0] == str(bob_id)
    assert bob_cells[1] == "bob_user"
    assert bob_cells[2] == "Bob Example"
    assert bob_cells[3].endswith("UTC")
    assert bob_cells[4] == "2026-12-20 15:30:00 UTC"
    assert bob_cells[5] == "1"

    dormant_cells = _extract_row_cells(html, str(dormant_id))
    assert dormant_cells[0] == str(dormant_id)
    assert dormant_cells[1] == "dormant_carol"
    assert dormant_cells[2] == "Carol Dormant"
    assert dormant_cells[3].endswith("UTC")
    assert dormant_cells[4] == "Never"
    assert dormant_cells[5] == "0"


def test_admin_cli_grant_and_revoke(
    client: TestClient,
    session_factory: sessionmaker[DbSession],
    capsys: pytest.CaptureFixture[str],
) -> None:
    reg = client.post(
        "/auth/register",
        json={"username": "cli_user", "password": "strong-password-1"},
    )
    assert reg.status_code == 201
    user_id = reg.json()["user"]["id"]

    assert client.get("/admin").status_code == 403

    # Grant admin via CLI by immutable UUID
    rc_grant = admin_cli_main(["grant", user_id], session_factory=session_factory)
    assert rc_grant == 0
    captured = capsys.readouterr()
    assert f"Granted admin to cli_user ({user_id})" in captured.out
    assert client.get("/admin").status_code == 200

    # Revoke admin via CLI by immutable UUID
    rc_revoke = admin_cli_main(["revoke", user_id], session_factory=session_factory)
    assert rc_revoke == 0
    captured = capsys.readouterr()
    assert f"Revoked admin from cli_user ({user_id})" in captured.out
    assert client.get("/admin").status_code == 403

    # Unknown UUID exits non-zero
    missing_id = str(uuid.uuid4())
    rc_missing = admin_cli_main(["grant", missing_id], session_factory=session_factory)
    assert rc_missing == 1
    captured = capsys.readouterr()
    assert missing_id in captured.err

    # Invalid UUID is rejected by argument parser
    with pytest.raises(SystemExit) as exc_info:
        admin_cli_main(["grant", "not-a-uuid"], session_factory=session_factory)
    assert exc_info.value.code == 2


def test_alembic_0002_migration_generates_reversible_sql(
    capsys: pytest.CaptureFixture[str],
) -> None:
    alembic_cfg = Config("alembic.ini")
    command.upgrade(
        alembic_cfg,
        "0001_initial_auth_schema:0002_add_user_is_admin",
        sql=True,
    )
    upgrade_sql = capsys.readouterr().out
    assert "ADD COLUMN is_admin BOOLEAN DEFAULT false NOT NULL" in upgrade_sql

    command.downgrade(
        alembic_cfg,
        "0002_add_user_is_admin:0001_initial_auth_schema",
        sql=True,
    )
    downgrade_sql = capsys.readouterr().out
    assert "DROP COLUMN is_admin" in downgrade_sql
