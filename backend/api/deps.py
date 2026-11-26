"""Shared FastAPI dependencies.

`require_admin` guards the admin routes (upload, delete). The browser sends the
token from `.env`'s ADMIN_TOKEN in an `X-Admin-Token` header. This is a simple
shared secret for a single-user local app (PRD §6), not real user accounts.
"""

import secrets

from fastapi import Header, HTTPException

from core.config import settings


def require_admin(x_admin_token: str | None = Header(default=None)) -> None:
    expected = settings.admin_token.get_secret_value()
    # compare_digest takes the same time whether the first or last character is wrong.
    if not x_admin_token or not secrets.compare_digest(x_admin_token.encode(), expected.encode()):
        raise HTTPException(status_code=401, detail="Admin token missing or wrong.")
