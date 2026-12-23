from fastapi.testclient import TestClient
from sqlalchemy import CheckConstraint, UniqueConstraint

import hennegram.models  # noqa: F401
from hennegram.db import Base
from hennegram.main import app


def test_health_endpoint() -> None:
    client = TestClient(app)
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_auth_schema_metadata() -> None:
    assert set(Base.metadata.tables.keys()) == {"users", "auth_identities", "sessions"}

    users = Base.metadata.tables["users"]
    assert users.c.is_admin.nullable is False
    assert users.c.is_admin.server_default is not None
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
