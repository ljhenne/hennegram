from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy import func, select
from sqlalchemy.orm import Session as DbSession

from hennegram.auth import get_current_admin, get_optional_user
from hennegram.db import get_db
from hennegram.models import AuthIdentity, User
from hennegram.models import Session as SessionModel

PACKAGE_DIR = Path(__file__).resolve().parent
TEMPLATES_DIR = PACKAGE_DIR / "templates"
STATIC_DIR = PACKAGE_DIR / "static"

templates = Jinja2Templates(directory=str(TEMPLATES_DIR))
router = APIRouter()


def _format_utc(value: datetime | None) -> str:
    if value is None:
        return "Never"
    if value.tzinfo is None:
        utc_value = value.replace(tzinfo=timezone.utc)
    else:
        utc_value = value.astimezone(timezone.utc)
    return utc_value.strftime("%Y-%m-%d %H:%M:%S UTC")


@router.get("/", response_class=HTMLResponse)
def index(
    request: Request,
    user: User | None = Depends(get_optional_user),
) -> HTMLResponse:
    return templates.TemplateResponse(
        request=request,
        name="index.html",
        context={"user": user},
    )


@router.get("/admin", response_class=HTMLResponse)
def admin_users(
    request: Request,
    admin_user: User = Depends(get_current_admin),
    db: DbSession = Depends(get_db),
) -> HTMLResponse:
    now = datetime.now(timezone.utc)
    last_login_subq = (
        select(
            AuthIdentity.user_id.label("user_id"),
            func.max(AuthIdentity.last_used_at).label("last_login"),
        )
        .group_by(AuthIdentity.user_id)
        .subquery()
    )
    active_sessions_subq = (
        select(
            SessionModel.user_id.label("user_id"),
            func.count(SessionModel.id).label("active_session_count"),
        )
        .where(
            SessionModel.revoked_at.is_(None),
            SessionModel.expires_at > now,
        )
        .group_by(SessionModel.user_id)
        .subquery()
    )

    rows = db.execute(
        select(
            User.id,
            User.username,
            User.display_name,
            User.created_at,
            last_login_subq.c.last_login,
            func.coalesce(active_sessions_subq.c.active_session_count, 0).label(
                "active_session_count"
            ),
        )
        .outerjoin(last_login_subq, last_login_subq.c.user_id == User.id)
        .outerjoin(active_sessions_subq, active_sessions_subq.c.user_id == User.id)
        .order_by(User.created_at.desc(), User.username.asc())
    ).all()

    users = [
        {
            "id": str(row.id),
            "username": row.username,
            "display_name": row.display_name,
            "created_at": _format_utc(row.created_at),
            "last_login": _format_utc(row.last_login),
            "active_session_count": row.active_session_count,
        }
        for row in rows
    ]

    return templates.TemplateResponse(
        request=request,
        name="admin.html",
        context={"admin_user": admin_user, "users": users},
    )
