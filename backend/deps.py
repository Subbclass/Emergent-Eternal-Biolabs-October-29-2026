import os
import secrets
import uuid
from datetime import datetime, timezone
from typing import Optional
from fastapi import HTTPException, Request, Depends

from core import db, logger
from models import User


def require_cron_secret(request: Request) -> None:
    """Platform cron dispatcher auth: `Authorization: Bearer $WEBHOOK_CRON_SECRET`, compared in constant time."""
    expected = os.environ.get("WEBHOOK_CRON_SECRET", "").strip()
    header = request.headers.get("Authorization", "")
    token = header[7:].strip() if header.startswith("Bearer ") else ""
    if not expected or not token or not secrets.compare_digest(token, expected):
        raise HTTPException(status_code=401, detail="Unauthorized")


def _request_host(request: Request) -> str:
    return (request.headers.get("x-forwarded-host") or request.headers.get("host", "")).split(":")[0].lower()


def _cookie_origin_trusted(request: Request) -> bool:
    """CSRF guard for the ambient session cookie: only first-party (CORS_ORIGINS) or same-host origins may
    ride the cookie — any other origin (sibling platform apps, arbitrary sites) must use a Bearer token.
    Origin is absent on same-origin GETs/curl; the edge proxy may rewrite it to the internal Host."""
    origin = request.headers.get("origin", "").strip().lower()
    if not origin:
        return True
    first_party = {o.strip().lower().rstrip("/") for o in os.environ.get("CORS_ORIGINS", "").split(",") if o.strip() and o.strip() != "*"}
    origin_host = origin.split("://", 1)[-1].split("/", 1)[0].split(":")[0]
    own_hosts = {_request_host(request), request.headers.get("host", "").split(":")[0].lower()}
    return origin in first_party or origin_host in own_hosts


def _bearer_or_cookie_token(request: Request) -> str:
    token = request.cookies.get("session_token")
    if token and not _cookie_origin_trusted(request):
        token = None
    if not token:
        auth_header = request.headers.get("Authorization", "")
        if auth_header.startswith("Bearer "):
            token = auth_header[7:]
    if not token:
        raise HTTPException(status_code=401, detail="Not authenticated")
    return token


def _is_preview_host(request: Request) -> bool:
    host = _request_host(request)
    return host.endswith(".preview.emergentagent.com") or host in ("localhost", "127.0.0.1")


def _session_expired(session: dict) -> bool:
    expires_at = session["expires_at"]
    if isinstance(expires_at, str):
        expires_at = datetime.fromisoformat(expires_at)
    if not expires_at.tzinfo:
        expires_at = expires_at.replace(tzinfo=timezone.utc)
    return expires_at < datetime.now(timezone.utc)


async def _load_session(request: Request) -> dict:
    session = await db.user_sessions.find_one({"session_token": _bearer_or_cookie_token(request)}, {"_id": 0})
    if not session:
        raise HTTPException(status_code=401, detail="Invalid session")
    # Seeded test sessions only work on preview/local hosts — never in production.
    if session.get("is_test") and not _is_preview_host(request):
        raise HTTPException(status_code=401, detail="Invalid session")
    if _session_expired(session):
        raise HTTPException(status_code=401, detail="Session expired")
    return session


async def _load_user(user_id: str) -> User:
    user_doc = await db.users.find_one({"user_id": user_id}, {"_id": 0})
    if not user_doc:
        raise HTTPException(status_code=401, detail="User not found")
    if user_doc.get("is_blocked"):
        raise HTTPException(status_code=403, detail="This account has been blocked.")
    user_doc.setdefault("is_admin", False)
    user_doc["has_password"] = bool(user_doc.get("password_hash"))
    return User(**user_doc)


async def get_current_user(request: Request) -> User:
    session = await _load_session(request)
    return await _load_user(session["user_id"])


async def get_optional_user(request: Request) -> Optional[User]:
    try:
        return await get_current_user(request)
    except HTTPException:
        return None


def role_level(u: dict) -> int:
    """0 customer, 1 admin, 2 super admin, 3 general admin."""
    if u.get("is_general_admin"):
        return 3
    if u.get("is_super_admin"):
        return 2
    if u.get("is_admin"):
        return 1
    return 0


async def require_admin(user: User = Depends(get_current_user)) -> User:
    if not user.is_admin:
        raise HTTPException(status_code=403, detail="Admin access required")
    return user

async def require_super_admin(user: User = Depends(get_current_user)) -> User:
    if not (user.is_super_admin or user.is_general_admin):
        raise HTTPException(status_code=403, detail="Super admin access required")
    return user

async def require_general_admin(user: User = Depends(get_current_user)) -> User:
    if not user.is_general_admin:
        raise HTTPException(status_code=403, detail="General admin access required")
    return user


async def log_admin_action(admin: User, action: str, target: str = "", details: str = "") -> None:
    try:
        await db.admin_logs.insert_one({
            "id": str(uuid.uuid4()),
            "admin_email": admin.email, "admin_name": admin.name or admin.email,
            "action": action, "target": target, "details": details,
            "created_at": datetime.now(timezone.utc).isoformat()})
    except Exception as e:
        logger.error(f"Audit log write failed: {e}")


def base_url_from(request: Request) -> str:
    """Links in emails: prefer the configured canonical URL; only fall back to the request host when none is set."""
    canonical = public_base_url()
    if canonical:
        return canonical
    host = request.headers.get("x-forwarded-host") or request.headers.get("host", "")
    return f"https://{host}" if host else ""


def public_base_url() -> str:
    """Canonical site URL for links in emails/background tasks (no request context)."""
    base = os.environ.get("SITE_BASE_URL", "").strip().rstrip("/")
    if base.startswith("http"):
        return base
    first = (os.environ.get("CORS_ORIGINS", "").split(",")[0] or "").strip().rstrip("/")
    return first if first.startswith("http") else ""


def client_ip(request: Request) -> str:
    # Real client sits TRUSTED_PROXY_HOPS entries from the right of X-Forwarded-For
    # (leftmost entries are client-controlled and spoofable).
    fwd = [p.strip() for p in request.headers.get("x-forwarded-for", "").split(",") if p.strip()]
    if fwd:
        hops = int(os.environ.get("TRUSTED_PROXY_HOPS", "1"))
        return fwd[-hops] if len(fwd) >= hops else fwd[0]
    return request.client.host if request.client else "unknown"


async def rewards_config() -> tuple[bool, float, float]:
    doc = await db.settings.find_one({"key": "store_settings"}, {"_id": 0}) or {}
    return (bool(doc.get("rewards_enabled", True)),
            float(doc.get("rewards_earn_rate", 1.0)),
            float(doc.get("rewards_redeem_rate", 100.0)))



async def notification_recipients() -> list:
    """Designated notification emails from settings; falls back to all admin accounts."""
    sdoc = await db.settings.find_one({"key": "store_settings"}, {"_id": 0, "notification_emails": 1}) or {}
    emails = [e for e in (sdoc.get("notification_emails") or []) if e]
    if emails:
        return emails
    admins = await db.users.find({"is_admin": True, "is_blocked": {"$ne": True}}, {"_id": 0, "email": 1}).to_list(50)
    return [a["email"] for a in admins if a.get("email")]
