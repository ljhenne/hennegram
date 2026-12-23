from __future__ import annotations

import argparse
import sys
import uuid
from collections.abc import Sequence

from sqlalchemy.orm import Session as DbSession
from sqlalchemy.orm import sessionmaker

from hennegram.db import SessionLocal
from hennegram.models import User


def set_user_admin(db: DbSession, user_id: uuid.UUID, *, is_admin: bool) -> User:
    user = db.get(User, user_id)
    if user is None:
        raise LookupError(f"User not found: {user_id}")
    user.is_admin = is_admin
    db.commit()
    db.refresh(user)
    return user


def _parse_uuid(value: str) -> uuid.UUID:
    try:
        return uuid.UUID(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"Invalid UUID: {value!r}") from exc


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m hennegram.admin",
        description="Manage Hennegram admin privileges by immutable user UUID.",
    )
    parser.add_argument(
        "action",
        choices=("grant", "revoke"),
        help="Whether to grant or revoke admin access.",
    )
    parser.add_argument(
        "user_id",
        type=_parse_uuid,
        help="Immutable users.id UUID.",
    )
    return parser


def main(
    argv: Sequence[str] | None = None,
    *,
    session_factory: sessionmaker[DbSession] = SessionLocal,
) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    is_admin = args.action == "grant"

    with session_factory() as db:
        try:
            user = set_user_admin(db, args.user_id, is_admin=is_admin)
        except LookupError as exc:
            print(str(exc), file=sys.stderr)
            return 1

    verb = "Granted" if is_admin else "Revoked"
    preposition = "to" if is_admin else "from"
    print(f"{verb} admin {preposition} {user.username} ({user.id})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
