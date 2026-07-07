from __future__ import annotations

import base64
import hashlib
import hmac
import re
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any

from . import config, db, storage


USERNAME_PATTERN = re.compile(r"^[A-Za-z0-9_.@-]{3,40}$")
PASSWORD_MIN_LENGTH = 6
PASSWORD_ITERATIONS = 210_000


class AuthError(ValueError):
    """认证错误基类，供接口层映射成明确的 HTTP 状态码。"""


class DuplicateUserError(AuthError):
    pass


class InvalidCredentialsError(AuthError):
    pass


def _normalize_username(username: str) -> str:
    value = username.strip().lower()
    if not USERNAME_PATTERN.match(value):
        raise AuthError("invalid_username")
    return value


def _validate_password(password: str) -> None:
    if len(password) < PASSWORD_MIN_LENGTH:
        raise AuthError("password_too_short")


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode("ascii").rstrip("=")


def _unb64(text: str) -> bytes:
    padding = "=" * (-len(text) % 4)
    return base64.urlsafe_b64decode((text + padding).encode("ascii"))


def _hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac(
        "sha256",
        password.encode("utf-8"),
        salt,
        PASSWORD_ITERATIONS,
    )
    return f"pbkdf2_sha256${PASSWORD_ITERATIONS}${_b64(salt)}${_b64(digest)}"


def _verify_password(password: str, stored_hash: str) -> bool:
    try:
        algorithm, iterations, salt, digest = stored_hash.split("$", 3)
        if algorithm != "pbkdf2_sha256":
            return False
        expected = hashlib.pbkdf2_hmac(
            "sha256",
            password.encode("utf-8"),
            _unb64(salt),
            int(iterations),
        )
        return hmac.compare_digest(expected, _unb64(digest))
    except (ValueError, TypeError):
        return False


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _expires_at() -> str:
    expires = datetime.now(timezone.utc).astimezone() + timedelta(seconds=config.AUTH_TOKEN_TTL_SECONDS)
    return expires.isoformat(timespec="seconds")


def _public_user(user: dict[str, Any]) -> dict[str, Any]:
    return {
        "user_id": user.get("user_id"),
        "username": user.get("username"),
        "display_name": user.get("display_name") or user.get("username"),
        "role": user.get("role") or "annotator",
        "created_at": user.get("created_at"),
        "last_login_at": user.get("last_login_at"),
    }


def _issue_token(user: dict[str, Any]) -> dict[str, Any]:
    token = secrets.token_urlsafe(32)
    expires_at = _expires_at()
    db.create_auth_token(_token_hash(token), str(user["user_id"]), expires_at)
    return {
        "token": token,
        "token_type": "bearer",
        "expires_at": expires_at,
        "user": _public_user(user),
    }


def register_user(username: str, password: str, display_name: str = "") -> dict[str, Any]:
    normalized_username = _normalize_username(username)
    _validate_password(password)
    user_id = f"user_{secrets.token_hex(8)}"
    try:
        user = db.create_user(
            {
                "user_id": user_id,
                "username": normalized_username,
                "display_name": display_name.strip() or normalized_username,
                "password_hash": _hash_password(password),
                "role": "annotator",
            }
        )
    except ValueError as exc:
        if str(exc) == "username_already_exists":
            raise DuplicateUserError("username_already_exists") from exc
        raise
    db.mark_user_login(str(user["user_id"]))
    user = db.get_user_by_id(str(user["user_id"])) or user
    return _issue_token(user)


def login_user(username: str, password: str) -> dict[str, Any]:
    normalized_username = _normalize_username(username)
    user = db.get_user_by_username(normalized_username)
    if not user or not _verify_password(password, str(user.get("password_hash") or "")):
        raise InvalidCredentialsError("invalid_username_or_password")
    db.mark_user_login(str(user["user_id"]))
    user = db.get_user_by_id(str(user["user_id"])) or user
    return _issue_token(user)


def parse_bearer_token(authorization: str | None) -> str | None:
    if not authorization:
        return None
    parts = authorization.strip().split()
    if len(parts) == 2 and parts[0].lower() == "bearer":
        return parts[1]
    return None


def authenticate_token(token: str | None) -> dict[str, Any] | None:
    if not token:
        return None
    session = db.get_auth_session(_token_hash(token))
    if not session or session.get("revoked_at"):
        return None
    expires_at = storage.parse_iso_time(str(session.get("expires_at") or ""))
    if expires_at is None:
        return None
    now = datetime.now(expires_at.tzinfo) if expires_at.tzinfo else datetime.now()
    if expires_at <= now:
        return None
    return _public_user(session)


def logout_token(token: str | None) -> None:
    if token:
        db.revoke_auth_token(_token_hash(token))
