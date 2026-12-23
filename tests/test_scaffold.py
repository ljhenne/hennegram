from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import CheckConstraint, UniqueConstraint

import hennegram.models  # noqa: F401
from hennegram.config import settings
from hennegram.db import Base, engine
from hennegram.main import app


def test_health_endpoint() -> None:
    client = TestClient(app)
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_auth_schema_metadata() -> None:
    assert set(Base.metadata.tables.keys()) == {"users", "auth_identities", "sessions"}

    users = Base.metadata.tables["users"]
    users_indexes = {idx.name: idx for idx in users.indexes}
    assert "ix_users_username_lower" in users_indexes
    assert users_indexes["ix_users_username_lower"].unique is True

    auth_identities = Base.metadata.tables["auth_identities"]
    ai_uniques = {
        c.name: tuple(col.name for col in c.columns)
        for c in auth_identities.constraints
        if isinstance(c, UniqueConstraint)
    }
    assert ai_uniques["uq_auth_identities_provider_subject"] == ("provider", "subject")

    ai_checks = {
        c.name: str(c.sqltext)
        for c in auth_identities.constraints
        if isinstance(c, CheckConstraint)
    }
    assert "ck_auth_identities_secret_hash_by_provider" in ai_checks
    assert "local_password" in ai_checks["ck_auth_identities_secret_hash_by_provider"]

    ai_indexes = {idx.name for idx in auth_identities.indexes}
    assert "ix_auth_identities_user_id" in ai_indexes

    sessions = Base.metadata.tables["sessions"]
    assert sessions.c.auth_identity_id.nullable is True
    ai_fks = [
        fk for fk in sessions.foreign_keys if fk.column.table.name == "auth_identities"
    ]
    assert len(ai_fks) == 1
    assert ai_fks[0].ondelete == "SET NULL"

    session_uniques = {
        c.name: tuple(col.name for col in c.columns)
        for c in sessions.constraints
        if isinstance(c, UniqueConstraint)
    }
    assert session_uniques["uq_sessions_token_hash"] == ("token_hash",)


def test_db_engine_pool_configuration() -> None:
    assert engine.pool.size() == 2
    assert engine.pool._max_overflow == 3
    assert engine.pool._recycle == 1800
    assert engine.pool._pre_ping is True


def test_alembic_offline_accepts_percent_encoded_database_url(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(
        settings,
        "database_url",
        "postgresql+psycopg://user:p%40ss%25word@localhost:5432/hennegram",
    )
    repo_root = Path(__file__).resolve().parent.parent
    alembic_cfg = Config(str(repo_root / "alembic.ini"))
    alembic_cfg.set_main_option("script_location", str(repo_root / "migrations"))

    command.upgrade(alembic_cfg, "head", sql=True)

    assert "CREATE TABLE users" in capsys.readouterr().out
