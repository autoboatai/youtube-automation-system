from __future__ import annotations

import os
from typing import Any

import firebase_admin
from fastapi import Header, HTTPException
from firebase_admin import auth as firebase_auth
from google.auth.transport.requests import Request
from google.oauth2 import id_token


def _bearer_token(authorization: str | None) -> str:
    if not authorization:
        raise HTTPException(status_code=401, detail="Sign in to continue")
    scheme, _, token = authorization.partition(" ")
    if scheme.lower() != "bearer" or not token:
        raise HTTPException(status_code=401, detail="Sign in to continue")
    return token


def require_firebase_user(
    authorization: str | None = Header(default=None),
) -> dict[str, Any]:
    token = _bearer_token(authorization)
    try:
        try:
            firebase_app = firebase_admin.get_app()
        except ValueError:
            firebase_app = firebase_admin.initialize_app()
        claims = firebase_auth.verify_id_token(token, app=firebase_app)
    except firebase_auth.InvalidIdTokenError as exc:
        raise HTTPException(status_code=401, detail="Your sign-in expired; sign in again") from exc

    allowed_emails = {
        email.strip().lower()
        for email in os.getenv("ALLOWED_EMAILS", "").split(",")
        if email.strip()
    }
    if not allowed_emails:
        raise HTTPException(status_code=503, detail="Mobile sign-in is not configured")
    email = str(claims.get("email", "")).lower()
    if not claims.get("email_verified") or email not in allowed_emails:
        raise HTTPException(status_code=403, detail="This Google account is not allowed")
    return claims


def require_scheduler_identity(
    authorization: str | None = Header(default=None),
) -> dict[str, Any]:
    token = _bearer_token(authorization)
    audience = os.getenv("JOB_OIDC_AUDIENCE")
    expected_email = os.getenv("SCHEDULER_SERVICE_ACCOUNT_EMAIL", "").lower()
    if not audience or not expected_email:
        raise HTTPException(status_code=503, detail="Scheduler authentication is not configured")
    try:
        claims = id_token.verify_oauth2_token(token, Request(), audience=audience)
    except ValueError as exc:
        raise HTTPException(status_code=401, detail="Invalid scheduler identity") from exc
    if (
        str(claims.get("email", "")).lower() != expected_email
        or not claims.get("email_verified")
    ):
        raise HTTPException(status_code=403, detail="Scheduler identity is not allowed")
    return claims
