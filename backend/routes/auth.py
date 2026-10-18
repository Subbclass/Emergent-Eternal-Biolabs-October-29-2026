import uuid
import secrets
import bcrypt
import httpx
from datetime import datetime, timezone, timedelta
from fastapi import APIRouter, HTTPException, Request, Response, Depends

from core import db, ADMIN_EMAILS, SUPER_ADMIN_EMAILS, GENERAL_ADMIN_EMAILS, AUTH_SESSION_URL, EMAIL_RE
from deps import get_current_user, client_ip, _bearer_or_cookie_token
from models import User, SessionRequest, RegisterIn, LoginIn, SetPasswordIn

router = APIRouter()

PASSWORD_MIN_LEN = 8
LOGIN_MAX_ATTEMPTS = 5
LOGIN_LOCKOUT_MINUTES = 15


async def _resolve_referrer(referral_email: str | None, new_email: str, strict: bool = False) -> str | None:
    """Validate a referrer email: must be an existing, different account. strict=True raises 400."""
    ref = (referral_email or "").strip().lower()
    if not ref:
        return None
    if ref == new_email:
        if strict:
            raise HTTPException(status_code=400, detail="You can't refer yourself.")
        return None
    if not await db.users.find_one({"email": ref}, {"_id": 0, "user_id": 1}):
        if strict:
            raise HTTPException(status_code=400, detail="We couldn't find an account with that referrer email.")
        return None
    return ref


@router.post("/auth/session")
async def create_session(body: SessionRequest, response: Response) -> dict:
    async with httpx.AsyncClient() as hc:
        resp = await hc.get(AUTH_SESSION_URL, headers={"X-Session-ID": body.session_id})
    if resp.status_code != 200:
        raise HTTPException(status_code=401, detail="Invalid session ID")
    data = resp.json()
    email = data["email"].lower()
    existing = await db.users.find_one({"email": email}, {"_id": 0})
    is_general = email in GENERAL_ADMIN_EMAILS
    is_super = email in SUPER_ADMIN_EMAILS or is_general
    is_admin = email in ADMIN_EMAILS or is_super
    if existing:
        if existing.get("is_blocked"):
            raise HTTPException(status_code=403, detail="This account has been blocked. Contact support if you believe this is a mistake.")
        user_id = existing["user_id"]
        is_admin = existing.get("is_admin", False) or is_admin
        is_super = existing.get("is_super_admin", False) or is_super
        is_general = existing.get("is_general_admin", False) or is_general
        await db.users.update_one({"user_id": user_id}, {"$set": {
            "name": data["name"], "picture": data.get("picture"),
            "is_admin": is_admin, "is_super_admin": is_super, "is_general_admin": is_general
        }})
    else:
        user_id = f"user_{uuid.uuid4().hex[:12]}"
        referred_by = await _resolve_referrer(body.referral_email, email)
        await db.users.insert_one({
            "user_id": user_id, "email": email, "name": data["name"],
            "picture": data.get("picture"), "is_admin": is_admin, "is_super_admin": is_super,
            "is_general_admin": is_general, "is_blocked": False,
            "points": 0,
            "referred_by": referred_by, "referral_awarded": False,
            "created_at": datetime.now(timezone.utc).isoformat()
        })
    session_token = data["session_token"]
    await db.user_sessions.insert_one({
        "user_id": user_id, "session_token": session_token,
        "expires_at": (datetime.now(timezone.utc) + timedelta(days=7)).isoformat(),
        "created_at": datetime.now(timezone.utc).isoformat()
    })
    response.set_cookie(
        key="session_token", value=session_token, httponly=True,
        secure=True, samesite="none", path="/", max_age=7 * 24 * 3600
    )
    doc = await db.users.find_one({"user_id": user_id}, {"_id": 0})
    return _user_payload(doc)

@router.get("/auth/me", response_model=User)
async def get_me(user: User = Depends(get_current_user)) -> User:
    return user

@router.post("/auth/logout")
async def logout(request: Request, response: Response) -> dict:
    token = request.cookies.get("session_token")
    if token:
        await db.user_sessions.delete_one({"session_token": token})
    response.delete_cookie("session_token", path="/", samesite="none", secure=True)
    return {"message": "Logged out"}


def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode("utf-8"), bcrypt.gensalt()).decode("utf-8")

def verify_password(plain: str, hashed: str) -> bool:
    try:
        return bcrypt.checkpw(plain.encode("utf-8"), hashed.encode("utf-8"))
    except ValueError:
        return False

def _env_role_flags(email: str) -> tuple[bool, bool, bool]:
    is_general = email in GENERAL_ADMIN_EMAILS
    is_super = email in SUPER_ADMIN_EMAILS or is_general
    is_admin = email in ADMIN_EMAILS or is_super
    return is_admin, is_super, is_general

async def _issue_session(user_id: str, response: Response) -> str:
    token = secrets.token_urlsafe(32)
    await db.user_sessions.insert_one({
        "user_id": user_id, "session_token": token,
        "expires_at": (datetime.now(timezone.utc) + timedelta(days=7)).isoformat(),
        "created_at": datetime.now(timezone.utc).isoformat()
    })
    response.set_cookie(
        key="session_token", value=token, httponly=True,
        secure=True, samesite="none", path="/", max_age=7 * 24 * 3600
    )
    return token

def _user_payload(u: dict) -> dict:
    return {"user_id": u["user_id"], "email": u["email"], "name": u.get("name", ""),
            "picture": u.get("picture"), "is_admin": bool(u.get("is_admin")),
            "is_super_admin": bool(u.get("is_super_admin")),
            "is_general_admin": bool(u.get("is_general_admin")),
            "points": int(u.get("points") or 0),
            "has_password": bool(u.get("password_hash"))}

async def _check_login_lockout(identifier: str) -> None:
    doc = await db.login_attempts.find_one({"identifier": identifier}, {"_id": 0})
    locked_until = (doc or {}).get("locked_until")
    if not locked_until:
        return
    until = datetime.fromisoformat(locked_until)
    now = datetime.now(timezone.utc)
    if until > now:
        mins = int((until - now).total_seconds() // 60) + 1
        raise HTTPException(status_code=429, detail=f"Too many failed attempts. Try again in {mins} minute(s).")

async def _record_login_failure(identifier: str) -> None:
    now = datetime.now(timezone.utc)
    doc = await db.login_attempts.find_one({"identifier": identifier}, {"_id": 0})
    count = (doc or {}).get("count", 0) + 1
    update = {"identifier": identifier, "count": count, "updated_at": now.isoformat()}
    if count >= LOGIN_MAX_ATTEMPTS:
        update["locked_until"] = (now + timedelta(minutes=LOGIN_LOCKOUT_MINUTES)).isoformat()
        update["count"] = 0
    await db.login_attempts.update_one({"identifier": identifier}, {"$set": update}, upsert=True)

@router.post("/auth/register")
async def register_with_password(body: RegisterIn, request: Request, response: Response) -> dict:
    email = body.email.strip().lower()
    name = body.name.strip()
    throttle_id = f"register:{client_ip(request)}"
    await _check_login_lockout(throttle_id)
    try:
        _validate_registration(email, name, body.password)
        existing = await db.users.find_one({"email": email}, {"_id": 0, "is_blocked": 1, "password_hash": 1})
        if existing:
            _reject_existing_account(existing)
    except HTTPException:
        await _record_login_failure(throttle_id)  # repeated invalid/duplicate sign-ups from one IP → 15 min lockout
        raise
    is_admin, is_super, is_general = _env_role_flags(email)
    referred_by = await _resolve_referrer(body.referral_email, email, strict=True)
    user = {"user_id": f"user_{uuid.uuid4().hex[:12]}", "email": email, "name": name,
            "picture": None, "is_admin": is_admin, "is_super_admin": is_super,
            "is_general_admin": is_general, "is_blocked": False, "points": 0,
            "referred_by": referred_by, "referral_awarded": False,
            "password_hash": hash_password(body.password),
            "created_at": datetime.now(timezone.utc).isoformat()}
    await db.users.insert_one(dict(user))
    await _issue_session(user["user_id"], response)
    return _user_payload(user)


def _validate_registration(email: str, name: str, password: str) -> None:
    if not EMAIL_RE.match(email):
        raise HTTPException(status_code=400, detail="Please enter a valid email address.")
    if not name:
        raise HTTPException(status_code=400, detail="Please enter your name.")
    if len(password) < PASSWORD_MIN_LEN:
        raise HTTPException(status_code=400, detail=f"Password must be at least {PASSWORD_MIN_LEN} characters.")


def _reject_existing_account(existing: dict) -> None:
    if existing.get("is_blocked"):
        raise HTTPException(status_code=403, detail="This account has been blocked. Contact support if you believe this is a mistake.")
    # Never attach a password to someone else's Google account — ownership of the email is unproven here.
    hint = "Please sign in." if existing.get("password_hash") else \
        "Please sign in with Google — you can add a password from your account page afterwards."
    raise HTTPException(status_code=400, detail=f"An account with this email already exists. {hint}")


@router.post("/auth/set-password")
async def set_password(body: SetPasswordIn, request: Request, user: User = Depends(get_current_user)) -> dict:
    """Add (Google-only account) or change (password account) the password of the signed-in user."""
    if len(body.password) < PASSWORD_MIN_LEN:
        raise HTTPException(status_code=400, detail=f"Password must be at least {PASSWORD_MIN_LEN} characters.")
    throttle_id = f"setpw:{user.user_id}"
    await _check_login_lockout(throttle_id)
    doc = await db.users.find_one({"user_id": user.user_id}, {"_id": 0, "password_hash": 1}) or {}
    current_hash = doc.get("password_hash")
    if current_hash and not verify_password(body.current_password or "", current_hash):
        await _record_login_failure(throttle_id)
        raise HTTPException(status_code=400, detail="Your current password is incorrect.")
    await db.users.update_one({"user_id": user.user_id}, {"$set": {"password_hash": hash_password(body.password)}})
    await db.login_attempts.delete_one({"identifier": throttle_id})
    # Credential change: sign out every other device/session, keep the one that made the change
    await db.user_sessions.delete_many({"user_id": user.user_id, "session_token": {"$ne": _bearer_or_cookie_token(request)}})
    return {"message": "Password saved.", "has_password": True}

@router.post("/auth/login")
async def login_with_password(body: LoginIn, request: Request, response: Response) -> dict:
    email = body.email.strip().lower()
    identifier = f"{client_ip(request)}:{email}"
    await _check_login_lockout(identifier)
    user = await db.users.find_one({"email": email}, {"_id": 0})
    if not user:
        await _record_login_failure(identifier)
        raise HTTPException(status_code=401, detail="Invalid email or password.")
    if user.get("is_blocked"):
        raise HTTPException(status_code=403, detail="This account has been blocked. Contact support if you believe this is a mistake.")
    if not user.get("password_hash"):
        raise HTTPException(status_code=400, detail="This account was created with Google sign-in. Use 'Continue with Google' — you can add a password from your account page afterwards.")
    if not verify_password(body.password, user["password_hash"]):
        await _record_login_failure(identifier)
        raise HTTPException(status_code=401, detail="Invalid email or password.")
    await db.login_attempts.delete_one({"identifier": identifier})
    is_admin, is_super, is_general = _env_role_flags(email)
    flags = {"is_admin": bool(user.get("is_admin")) or is_admin,
             "is_super_admin": bool(user.get("is_super_admin")) or is_super,
             "is_general_admin": bool(user.get("is_general_admin")) or is_general}
    if any(flags[k] != bool(user.get(k)) for k in flags):
        await db.users.update_one({"user_id": user["user_id"]}, {"$set": flags})
        user.update(flags)
    await _issue_session(user["user_id"], response)
    return _user_payload(user)
