from fastapi import FastAPI, APIRouter, HTTPException, Request, Response, Depends, UploadFile, File, Form
from fastapi.responses import StreamingResponse
from dotenv import load_dotenv
from starlette.middleware.cors import CORSMiddleware
from motor.motor_asyncio import AsyncIOMotorClient
import os
import re
import uuid
import asyncio
import logging
import httpx
import requests
from pathlib import Path
from pydantic import BaseModel, Field
from typing import List, Optional
from datetime import datetime, timezone, timedelta
from emails import send_order_email, send_stock_alert_email, send_review_reminder_email, send_low_stock_email, send_new_chat_email
import base64
import bcrypt
import stripe

ROOT_DIR = Path(__file__).parent
load_dotenv(ROOT_DIR / '.env')

stripe.api_key = os.environ.get("STRIPE_SECRET_KEY") or "sk_test_emergent"
STRIPE_WEBHOOK_SECRET = os.environ.get("STRIPE_WEBHOOK_SECRET", "")

logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(name)s - %(levelname)s - %(message)s')
logger = logging.getLogger(__name__)

mongo_url = os.environ['MONGO_URL']
client = AsyncIOMotorClient(mongo_url)
db = client[os.environ['DB_NAME']]

ADMIN_EMAILS = [e.strip().lower() for e in os.environ.get('ADMIN_EMAILS', '').split(',') if e.strip()]
SUPER_ADMIN_EMAILS = [e.strip().lower() for e in os.environ.get('SUPER_ADMIN_EMAILS', '').split(',') if e.strip()]
GENERAL_ADMIN_EMAILS = [e.strip().lower() for e in os.environ.get('GENERAL_ADMIN_EMAILS', '').split(',') if e.strip()]
AUTH_SESSION_URL = "https://demobackend.emergentagent.com/auth/v1/env/oauth/session-data"

# ---------- Object storage ----------
STORAGE_URL = "https://integrations.emergentagent.com/objstore/api/v1/storage"
EMERGENT_KEY = os.environ.get("EMERGENT_LLM_KEY")
APP_NAME = "eternal-biolabs"
MIME_TYPES = {"jpg": "image/jpeg", "jpeg": "image/jpeg", "png": "image/png",
              "gif": "image/gif", "webp": "image/webp", "pdf": "application/pdf"}
storage_key = None

def init_storage() -> str:
    global storage_key
    if storage_key:
        return storage_key
    resp = requests.post(f"{STORAGE_URL}/init", json={"emergent_key": EMERGENT_KEY}, timeout=30)
    resp.raise_for_status()
    storage_key = resp.json()["storage_key"]
    return storage_key

def put_object(path: str, data: bytes, content_type: str) -> dict:
    key = init_storage()
    resp = requests.put(f"{STORAGE_URL}/objects/{path}",
                        headers={"X-Storage-Key": key, "Content-Type": content_type},
                        data=data, timeout=120)
    if resp.status_code == 403:
        global storage_key
        storage_key = None
        key = init_storage()
        resp = requests.put(f"{STORAGE_URL}/objects/{path}",
                            headers={"X-Storage-Key": key, "Content-Type": content_type},
                            data=data, timeout=120)
    resp.raise_for_status()
    return resp.json()

def get_object(path: str) -> tuple[bytes, str]:
    key = init_storage()
    resp = requests.get(f"{STORAGE_URL}/objects/{path}",
                        headers={"X-Storage-Key": key}, timeout=60)
    if resp.status_code == 403:
        global storage_key
        storage_key = None
        key = init_storage()
        resp = requests.get(f"{STORAGE_URL}/objects/{path}",
                            headers={"X-Storage-Key": key}, timeout=60)
    resp.raise_for_status()
    return resp.content, resp.headers.get("Content-Type", "application/octet-stream")

app = FastAPI()
api_router = APIRouter(prefix="/api")

# ---------- Anti-bot protection ----------
import time as _time
from collections import defaultdict, deque

TURNSTILE_SECRET_KEY = os.environ.get("TURNSTILE_SECRET_KEY", "").strip()
TURNSTILE_VERIFY_URL = "https://challenges.cloudflare.com/turnstile/v0/siteverify"
ORDER_MIN_SECONDS = 2.5          # min time on checkout before submitting
ORDER_COOLDOWN_SECONDS = 30      # min gap between successful orders per user
ORDER_RATE_LIMIT = 8             # max order attempts
ORDER_RATE_WINDOW = 60           # per this many seconds (per user)
_order_attempts = defaultdict(deque)   # user_id -> deque[timestamps]
_last_order_at = {}                    # user_id -> timestamp

def _rate_limited(user_id: str) -> bool:
    now = _time.time()
    dq = _order_attempts[user_id]
    while dq and now - dq[0] > ORDER_RATE_WINDOW:
        dq.popleft()
    if len(dq) >= ORDER_RATE_LIMIT:
        return True
    dq.append(now)
    return False

async def verify_turnstile(token: Optional[str], remote_ip: Optional[str]) -> bool:
    if not TURNSTILE_SECRET_KEY:
        return True  # not configured yet -> skip (still protected by rate limit/honeypot/cooldown)
    if not token:
        return False
    payload = {"secret": TURNSTILE_SECRET_KEY, "response": token}
    if remote_ip:
        payload["remoteip"] = remote_ip
    try:
        async with httpx.AsyncClient(timeout=8.0) as hc:
            resp = await hc.post(TURNSTILE_VERIFY_URL, data=payload)
        return resp.status_code == 200 and resp.json().get("success", False)
    except Exception as e:
        logger.error(f"Turnstile verify failed: {e}")
        return False


# ---------- Models ----------
class User(BaseModel):
    user_id: str
    email: str
    name: str
    picture: Optional[str] = None
    is_admin: bool = False
    is_super_admin: bool = False
    is_general_admin: bool = False
    is_blocked: bool = False
    points: int = 0

class SessionRequest(BaseModel):
    session_id: str

class VolumeTier(BaseModel):
    min_qty: int
    percent: float

class Product(BaseModel):
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    name: str
    category: str
    dosage: str = ""
    price: float
    image_url: str
    lab_result_url: Optional[str] = None
    coa_file_url: Optional[str] = None
    description: str = ""
    long_description: str = ""
    references: List[str] = []
    purity: Optional[str] = None
    lot_number: Optional[str] = None
    coa_test_date: Optional[str] = None
    coa_lab: Optional[str] = None
    in_stock: bool = True
    stock_quantity: int = 0
    featured: bool = False
    rating_avg: float = 0.0
    rating_count: int = 0
    volume_tiers: List[VolumeTier] = []
    created_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())

class ProductCreate(BaseModel):
    name: str
    category: str
    dosage: str = ""
    price: float
    image_url: str
    lab_result_url: Optional[str] = None
    coa_file_url: Optional[str] = None
    description: str = ""
    long_description: str = ""
    references: List[str] = []
    purity: Optional[str] = None
    lot_number: Optional[str] = None
    coa_test_date: Optional[str] = None
    coa_lab: Optional[str] = None
    stock_quantity: int = 0
    featured: bool = False
    volume_tiers: List[VolumeTier] = []

class StockAdjust(BaseModel):
    delta: Optional[int] = None
    set_to: Optional[int] = None

class ReviewCreate(BaseModel):
    rating: int
    comment: str = ""

class Review(BaseModel):
    id: str
    product_id: str
    user_id: str
    user_name: str
    rating: int
    comment: str = ""
    verified_purchase: bool = False
    created_at: str

DEFAULT_ETRANSFER_STEPS = [
    "Send {AMOUNT} to {ETRANSFER_EMAIL} (recipient: {RECIPIENT_NAME})",
    "Send it from {YOUR_EMAIL} — the email on your account. We match the sender email and exact amount to verify your payment.",
    "Include your order number {ORDER_NUMBER} in the transfer message.",
]

class StoreSettings(BaseModel):
    etransfer_email: str
    etransfer_name: str
    instructions: str
    etransfer_steps: List[str] = Field(default_factory=lambda: list(DEFAULT_ETRANSFER_STEPS))
    volume_discounts: List[VolumeTier] = []
    free_shipping_threshold: float = 300.0
    shipping_fee: float = 20.0
    under_construction: bool = False
    ship_from: str = ""
    bundles_visible: bool = False
    rewards_enabled: bool = True
    rewards_earn_rate: float = 1.0
    rewards_redeem_rate: float = 100.0
    card_payments_enabled: bool = False
    card_fee_percent: float = 2.9
    card_fee_fixed: float = 0.30
    low_stock_threshold: int = 5

class SiteModeUpdate(BaseModel):
    under_construction: bool

class OrderItemIn(BaseModel):
    product_id: str
    quantity: int

class ShippingAddress(BaseModel):
    name: str
    line1: str
    line2: Optional[str] = None
    city: str
    province: str
    postal_code: str
    country: str = "Canada"
    phone: Optional[str] = None

class OrderCreate(BaseModel):
    items: List[OrderItemIn]
    shipping_address: ShippingAddress
    redeem_points: bool = False
    coupon_code: Optional[str] = None
    payment_method: str = "etransfer"
    turnstile_token: Optional[str] = None
    elapsed_ms: Optional[int] = None
    company: Optional[str] = ""  # honeypot: must stay empty

class OrderItem(BaseModel):
    product_id: str
    name: str
    dosage: str = ""
    price: float
    quantity: int
    discount_percent: float = 0.0

class Order(BaseModel):
    id: str
    order_number: str
    user_id: str
    email: str
    customer_name: str = ""
    items: List[OrderItem]
    subtotal: float = 0.0
    discount_percent: float = 0.0
    discount_amount: float = 0.0
    rewards_discount: float = 0.0
    rewards_points_used: int = 0
    points_earned: int = 0
    coupon_code: Optional[str] = None
    coupon_discount: float = 0.0
    shipping_fee: float = 0.0
    payment_method: str = "etransfer"
    card_fee: float = 0.0
    stripe_session_id: Optional[str] = None
    total: float
    status: str = "pending"
    created_at: str
    verified_at: Optional[str] = None
    completed_at: Optional[str] = None
    tracking_number: Optional[str] = None
    shipping_address: Optional[ShippingAddress] = None

class StatusUpdate(BaseModel):
    status: str
    tracking_number: Optional[str] = None

class TrackingUpdate(BaseModel):
    tracking_number: str


# ---------- Auth helpers ----------
async def get_current_user(request: Request) -> User:
    token = request.cookies.get("session_token")
    if not token:
        auth_header = request.headers.get("Authorization", "")
        if auth_header.startswith("Bearer "):
            token = auth_header[7:]
    if not token:
        raise HTTPException(status_code=401, detail="Not authenticated")
    session = await db.user_sessions.find_one({"session_token": token}, {"_id": 0})
    if not session:
        raise HTTPException(status_code=401, detail="Invalid session")
    expires_at = session["expires_at"]
    if isinstance(expires_at, str):
        expires_at = datetime.fromisoformat(expires_at)
    if not expires_at.tzinfo:
        expires_at = expires_at.replace(tzinfo=timezone.utc)
    if expires_at < datetime.now(timezone.utc):
        raise HTTPException(status_code=401, detail="Session expired")
    user_doc = await db.users.find_one({"user_id": session["user_id"]}, {"_id": 0})
    if not user_doc:
        raise HTTPException(status_code=401, detail="User not found")
    if user_doc.get("is_blocked"):
        raise HTTPException(status_code=403, detail="This account has been blocked.")
    user_doc.setdefault("is_admin", False)
    return User(**user_doc)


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


# ---------- Auth routes ----------
@api_router.post("/auth/session")
async def create_session(body: SessionRequest, response: Response):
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
        await db.users.insert_one({
            "user_id": user_id, "email": email, "name": data["name"],
            "picture": data.get("picture"), "is_admin": is_admin, "is_super_admin": is_super,
            "is_general_admin": is_general, "is_blocked": False,
            "points": 0,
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
    return {"user_id": user_id, "email": email, "name": data["name"],
            "picture": data.get("picture"), "is_admin": is_admin, "is_super_admin": is_super,
            "is_general_admin": is_general}

@api_router.get("/auth/me", response_model=User)
async def get_me(user: User = Depends(get_current_user)):
    return user

@api_router.post("/auth/logout")
async def logout(request: Request, response: Response):
    token = request.cookies.get("session_token")
    if token:
        await db.user_sessions.delete_one({"session_token": token})
    response.delete_cookie("session_token", path="/", samesite="none", secure=True)
    return {"message": "Logged out"}


# ---------- Email/password auth ----------
PASSWORD_MIN_LEN = 8
LOGIN_MAX_ATTEMPTS = 5
LOGIN_LOCKOUT_MINUTES = 15

class RegisterIn(BaseModel):
    name: str
    email: str
    password: str

class LoginIn(BaseModel):
    email: str
    password: str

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
            "points": int(u.get("points") or 0)}

def _client_ip(request: Request) -> str:
    fwd = request.headers.get("x-forwarded-for", "").split(",")[0].strip()
    return fwd or (request.client.host if request.client else "unknown")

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

@api_router.post("/auth/register")
async def register_with_password(body: RegisterIn, response: Response) -> dict:
    email = body.email.strip().lower()
    name = body.name.strip()
    if not EMAIL_RE.match(email):
        raise HTTPException(status_code=400, detail="Please enter a valid email address.")
    if not name:
        raise HTTPException(status_code=400, detail="Please enter your name.")
    if len(body.password) < PASSWORD_MIN_LEN:
        raise HTTPException(status_code=400, detail=f"Password must be at least {PASSWORD_MIN_LEN} characters.")
    existing = await db.users.find_one({"email": email}, {"_id": 0})
    if existing:
        if existing.get("is_blocked"):
            raise HTTPException(status_code=403, detail="This account has been blocked. Contact support if you believe this is a mistake.")
        if existing.get("password_hash"):
            raise HTTPException(status_code=400, detail="An account with this email already exists. Please sign in.")
        # Google account with the same email: link by adding a password
        await db.users.update_one({"user_id": existing["user_id"]},
                                  {"$set": {"password_hash": hash_password(body.password)}})
        user = await db.users.find_one({"user_id": existing["user_id"]}, {"_id": 0})
    else:
        is_admin, is_super, is_general = _env_role_flags(email)
        user = {"user_id": f"user_{uuid.uuid4().hex[:12]}", "email": email, "name": name,
                "picture": None, "is_admin": is_admin, "is_super_admin": is_super,
                "is_general_admin": is_general, "is_blocked": False, "points": 0,
                "password_hash": hash_password(body.password),
                "created_at": datetime.now(timezone.utc).isoformat()}
        await db.users.insert_one(dict(user))
    await _issue_session(user["user_id"], response)
    return _user_payload(user)

@api_router.post("/auth/login")
async def login_with_password(body: LoginIn, request: Request, response: Response) -> dict:
    email = body.email.strip().lower()
    identifier = f"{_client_ip(request)}:{email}"
    await _check_login_lockout(identifier)
    user = await db.users.find_one({"email": email}, {"_id": 0})
    if not user:
        await _record_login_failure(identifier)
        raise HTTPException(status_code=401, detail="Invalid email or password.")
    if user.get("is_blocked"):
        raise HTTPException(status_code=403, detail="This account has been blocked. Contact support if you believe this is a mistake.")
    if not user.get("password_hash"):
        raise HTTPException(status_code=400, detail="This account was created with Google sign-in. Use 'Continue with Google', or add a password via Create Account.")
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


# ---------- Products ----------
@api_router.get("/products", response_model=List[Product])
async def list_products(category: Optional[str] = None, featured: Optional[bool] = None):
    query = {}
    if category:
        query["category"] = category
    if isinstance(featured, bool):
        query["featured"] = featured
    docs = await db.products.find(query, {"_id": 0}).sort("created_at", 1).to_list(200)
    return [Product(**d) for d in docs]

@api_router.get("/products/{product_id}", response_model=Product)
async def get_product(product_id: str):
    doc = await db.products.find_one({"id": product_id}, {"_id": 0})
    if not doc:
        raise HTTPException(status_code=404, detail="Product not found")
    return Product(**doc)


# ---------- Stock alerts (notify me when back in stock) ----------
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")

class StockAlertCreate(BaseModel):
    product_id: str
    email: Optional[str] = None

async def get_optional_user(request: Request) -> Optional[User]:
    try:
        return await get_current_user(request)
    except HTTPException:
        return None

@api_router.post("/stock-alerts")
async def create_stock_alert(body: StockAlertCreate, user: Optional[User] = Depends(get_optional_user)):
    email = ((user.email if user else body.email) or "").strip().lower()
    if not EMAIL_RE.match(email):
        raise HTTPException(status_code=400, detail="Please enter a valid email address.")
    prod = await db.products.find_one({"id": body.product_id}, {"_id": 0})
    if not prod:
        raise HTTPException(status_code=404, detail="Product not found")
    if prod.get("in_stock"):
        return {"status": "in_stock"}
    await db.stock_alerts.update_one(
        {"product_id": body.product_id, "email": email},
        {"$set": {"product_id": body.product_id, "email": email,
                  "user_id": user.user_id if user else None,
                  "created_at": datetime.now(timezone.utc).isoformat()}},
        upsert=True)
    return {"status": "subscribed"}

def _base_url_from(request: Request) -> str:
    host = request.headers.get("x-forwarded-host") or request.headers.get("host", "")
    return f"https://{host}" if host else ""

async def notify_stock_alerts(product_id: str, base_url: str = "") -> None:
    """Email everyone waiting on this product, then clear their alerts."""
    prod = await db.products.find_one({"id": product_id}, {"_id": 0})
    if not prod or not prod.get("in_stock"):
        return
    alerts = await db.stock_alerts.find({"product_id": product_id}, {"_id": 0}).to_list(2000)
    if not alerts:
        return
    for a in alerts:
        send_stock_alert_email(a["email"], prod, base_url)
    await db.stock_alerts.delete_many({"product_id": product_id})
    logger.info(f"Stock alerts dispatched for {prod.get('name')} to {len(alerts)} subscriber(s)")


# ---------- Reviews ----------
async def recompute_rating(product_id: str) -> None:
    reviews = await db.reviews.find({"product_id": product_id}, {"_id": 0, "rating": 1}).to_list(1000)
    count = len(reviews)
    avg = round(sum(r["rating"] for r in reviews) / count, 1) if count else 0.0
    await db.products.update_one({"id": product_id}, {"$set": {"rating_avg": avg, "rating_count": count}})

@api_router.get("/products/{product_id}/reviews", response_model=List[Review])
async def list_reviews(product_id: str):
    docs = await db.reviews.find({"product_id": product_id}, {"_id": 0}).sort("created_at", -1).to_list(500)
    return [Review(**d) for d in docs]

@api_router.post("/products/{product_id}/reviews", response_model=Review)
async def create_review(product_id: str, body: ReviewCreate, user: User = Depends(get_current_user)):
    if body.rating < 1 or body.rating > 5:
        raise HTTPException(status_code=400, detail="Rating must be between 1 and 5")
    product = await db.products.find_one({"id": product_id}, {"_id": 0})
    if not product:
        raise HTTPException(status_code=404, detail="Product not found")
    # Verified purchase = user has an order (verified or later) containing this product
    verified = bool(await db.orders.find_one({
        "user_id": user.user_id,
        "items.product_id": product_id,
        "status": {"$in": ["verified", "shipped", "completed"]},
    }))
    review = Review(
        id=str(uuid.uuid4()), product_id=product_id, user_id=user.user_id,
        user_name=user.name, rating=body.rating, comment=body.comment.strip()[:1000],
        verified_purchase=verified, created_at=datetime.now(timezone.utc).isoformat(),
    )
    # One review per user per product: replace existing
    await db.reviews.delete_many({"product_id": product_id, "user_id": user.user_id})
    await db.reviews.insert_one(review.model_dump())
    await recompute_rating(product_id)
    return review

@api_router.delete("/products/{product_id}/reviews/{review_id}")
async def delete_review(product_id: str, review_id: str, su: User = Depends(require_super_admin)) -> dict:
    result = await db.reviews.delete_one({"id": review_id, "product_id": product_id})
    if result.deleted_count == 0:
        raise HTTPException(status_code=404, detail="Review not found")
    await recompute_rating(product_id)
    return {"deleted": 1}

@api_router.post("/admin/products", response_model=Product)
async def create_product(body: ProductCreate, admin: User = Depends(require_admin)):
    data = body.model_dump()
    data["in_stock"] = data.get("stock_quantity", 0) > 0
    product = Product(**data)
    await db.products.insert_one(product.model_dump())
    await log_admin_action(admin, "Created product", f"{product.name} {product.dosage}".strip())
    return product

@api_router.put("/admin/products/{product_id}", response_model=Product)
async def update_product(product_id: str, body: ProductCreate, request: Request, admin: User = Depends(require_admin)):
    data = body.model_dump()
    data["in_stock"] = data.get("stock_quantity", 0) > 0
    prev = await db.products.find_one({"id": product_id}, {"_id": 0, "in_stock": 1})
    if not prev:
        raise HTTPException(status_code=404, detail="Product not found")
    await db.products.update_one({"id": product_id}, {"$set": data})
    doc = await db.products.find_one({"id": product_id}, {"_id": 0})
    if data["in_stock"] and not prev.get("in_stock"):
        await notify_stock_alerts(product_id, _base_url_from(request))
    await log_admin_action(admin, "Updated product", f"{data.get('name', '')} {data.get('dosage', '')}".strip())
    return Product(**doc)

@api_router.put("/admin/products/{product_id}/stock", response_model=Product)
async def adjust_stock(product_id: str, body: StockAdjust, request: Request, admin: User = Depends(require_admin)):
    doc = await db.products.find_one({"id": product_id}, {"_id": 0})
    if not doc:
        raise HTTPException(status_code=404, detail="Product not found")
    current = doc.get("stock_quantity", 0)
    was_in_stock = doc.get("in_stock", False)
    if isinstance(body.set_to, int):
        new_qty = max(0, body.set_to)
    elif isinstance(body.delta, int):
        new_qty = max(0, current + body.delta)
    else:
        raise HTTPException(status_code=400, detail="Provide delta or set_to")
    await db.products.update_one({"id": product_id},
                                 {"$set": {"stock_quantity": new_qty, "in_stock": new_qty > 0}})
    doc = await db.products.find_one({"id": product_id}, {"_id": 0})
    if new_qty > 0 and not was_in_stock:
        await notify_stock_alerts(product_id, _base_url_from(request))
    await log_admin_action(admin, "Adjusted stock", f"{doc.get('name', '')} {doc.get('dosage', '')}".strip(),
                           f"{current} → {new_qty} units")
    return Product(**doc)

@api_router.delete("/admin/products/{product_id}")
async def delete_product(product_id: str, admin: User = Depends(require_admin)):
    doc = await db.products.find_one({"id": product_id}, {"_id": 0, "name": 1, "dosage": 1})
    result = await db.products.delete_one({"id": product_id})
    if result.deleted_count == 0:
        raise HTTPException(status_code=404, detail="Product not found")
    await db.stock_alerts.delete_many({"product_id": product_id})
    await log_admin_action(admin, "Deleted product", f"{(doc or {}).get('name', product_id)} {(doc or {}).get('dosage', '')}".strip())
    return {"message": "Deleted"}


# ---------- Lab results ----------
LAB_RESULT_EXTS = {"pdf", "png", "jpg", "jpeg", "webp"}

@api_router.get("/lab-results")
async def list_lab_results() -> list:
    docs = await db.products.find(
        {"lab_result_url": {"$nin": [None, ""]}},
        {"_id": 0, "id": 1, "name": 1, "dosage": 1, "category": 1, "image_url": 1,
         "lab_result_url": 1, "purity": 1, "lot_number": 1, "coa_test_date": 1, "coa_lab": 1}
    ).sort("name", 1).to_list(500)
    return docs


@api_router.post("/admin/products/{product_id}/lab-result")
async def upload_lab_result(product_id: str, file: UploadFile = File(...), admin: User = Depends(require_admin)) -> dict:
    prod = await db.products.find_one({"id": product_id}, {"_id": 0, "id": 1})
    if not prod:
        raise HTTPException(status_code=404, detail="Product not found")
    ext = file.filename.split(".")[-1].lower() if "." in (file.filename or "") else ""
    if ext not in LAB_RESULT_EXTS:
        raise HTTPException(status_code=400, detail="Lab results must be PDF or image files (pdf, png, jpg, webp)")
    data = await file.read()
    if len(data) > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail="File too large (max 10MB)")
    path = f"{APP_NAME}/lab-results/{product_id}.{ext}"
    content_type = MIME_TYPES.get(ext, "application/octet-stream")
    try:
        result = await asyncio.to_thread(put_object, path, data, content_type)
    except Exception as e:
        logger.error(f"Lab result upload failed: {e}")
        raise HTTPException(status_code=502, detail="Upload failed")
    now = datetime.now(timezone.utc).isoformat()
    await db.files.update_one(
        {"storage_path": path},
        {"$set": {"original_filename": file.filename, "content_type": content_type,
                  "size": result.get("size", len(data)), "is_deleted": False, "updated_at": now},
         "$setOnInsert": {"id": str(uuid.uuid4()), "created_at": now}},
        upsert=True)
    url = f"/api/files/{path}?v={int(_time.time())}"
    await db.products.update_one({"id": product_id}, {"$set": {"lab_result_url": url}})
    await log_admin_action(admin, "Uploaded lab result", f"{prod.get('name', product_id)} {prod.get('dosage', '')}".strip())
    return {"lab_result_url": url}


@api_router.delete("/admin/products/{product_id}/lab-result")
async def remove_lab_result(product_id: str, admin: User = Depends(require_admin)) -> dict:
    prod = await db.products.find_one({"id": product_id}, {"_id": 0, "name": 1, "dosage": 1})
    result = await db.products.update_one({"id": product_id}, {"$set": {"lab_result_url": None}})
    if result.matched_count == 0:
        raise HTTPException(status_code=404, detail="Product not found")
    await log_admin_action(admin, "Removed lab result", f"{(prod or {}).get('name', product_id)} {(prod or {}).get('dosage', '')}".strip())
    return {"removed": True}


# ---------- File upload / serving ----------
MAX_UPLOAD_BYTES = 10 * 1024 * 1024

@api_router.post("/admin/upload")
async def upload_file(file: UploadFile = File(...), admin: User = Depends(require_admin)):
    ext = file.filename.split(".")[-1].lower() if "." in file.filename else "bin"
    if ext not in MIME_TYPES:
        raise HTTPException(status_code=400, detail="Unsupported file type")
    path = f"{APP_NAME}/uploads/{uuid.uuid4().hex}.{ext}"
    data = await file.read()
    if len(data) > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail="File too large (max 10MB)")
    content_type = MIME_TYPES.get(ext, file.content_type or "application/octet-stream")
    try:
        result = await asyncio.to_thread(put_object, path, data, content_type)
    except Exception as e:
        logger.error(f"Upload failed: {e}")
        raise HTTPException(status_code=502, detail="Upload failed")
    stored_path = result["path"]
    await db.files.insert_one({
        "id": str(uuid.uuid4()), "storage_path": stored_path,
        "original_filename": file.filename, "content_type": content_type,
        "size": result.get("size"), "is_deleted": False,
        "created_at": datetime.now(timezone.utc).isoformat()
    })
    return {"path": stored_path, "url_path": f"/api/files/{stored_path}"}

@api_router.get("/files/{path:path}")
async def serve_file(path: str, download: int = 0):
    record = await db.files.find_one({"storage_path": path, "is_deleted": False}, {"_id": 0})
    if not record:
        raise HTTPException(status_code=404, detail="File not found")
    data, content_type = b"", "application/octet-stream"
    try:
        data, content_type = await asyncio.to_thread(get_object, path)
    except Exception:
        raise HTTPException(status_code=404, detail="File not found")
    media_type = record.get("content_type") or content_type or "application/octet-stream"
    headers = {"Cache-Control": "public, max-age=86400"}
    if download:
        filename = (record.get("original_filename") or path.split("/")[-1]).replace('"', "")
        headers["Content-Disposition"] = f'attachment; filename="{filename}"'
    return Response(content=data, media_type=media_type, headers=headers)


# ---------- Settings ----------
@api_router.get("/sitemap.xml")
async def sitemap(request: Request):
    host = request.headers.get("x-forwarded-host") or request.headers.get("host", "")
    base = f"https://{host}"
    products = await db.products.find({}, {"_id": 0, "id": 1}).to_list(500)
    urls = [f"<url><loc>{base}/</loc><changefreq>daily</changefreq><priority>1.0</priority></url>"]
    urls += [f"<url><loc>{base}/product/{p['id']}</loc><changefreq>weekly</changefreq><priority>0.8</priority></url>" for p in products]
    xml = ('<?xml version="1.0" encoding="UTF-8"?>'
           '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">' + "".join(urls) + "</urlset>")
    return Response(content=xml, media_type="application/xml",
                    headers={"Cache-Control": "public, max-age=3600"})


async def rewards_config() -> tuple[bool, float, float]:
    doc = await db.settings.find_one({"key": "store_settings"}, {"_id": 0}) or {}
    return (bool(doc.get("rewards_enabled", True)),
            float(doc.get("rewards_earn_rate", 1.0)),
            float(doc.get("rewards_redeem_rate", 100.0)))

@api_router.get("/site-mode")
async def get_site_mode() -> dict:
    doc = await db.settings.find_one({"key": "store_settings"}, {"_id": 0, "under_construction": 1})
    return {"under_construction": bool((doc or {}).get("under_construction", False))}

@api_router.put("/admin/site-mode")
async def set_site_mode(body: SiteModeUpdate, admin: User = Depends(require_admin)):
    await db.settings.update_one({"key": "store_settings"},
                                 {"$set": {"under_construction": body.under_construction}}, upsert=True)
    await log_admin_action(admin, "Changed site mode", details="Under construction ON" if body.under_construction else "Store LIVE")
    return {"under_construction": body.under_construction}

@api_router.get("/settings", response_model=StoreSettings)
async def get_settings() -> StoreSettings:
    doc = await db.settings.find_one({"key": "store_settings"}, {"_id": 0})
    return StoreSettings(**doc)

@api_router.put("/admin/settings", response_model=StoreSettings)
async def update_settings(body: StoreSettings, admin: User = Depends(require_admin)) -> StoreSettings:
    current = await db.settings.find_one({"key": "store_settings"}, {"_id": 0}) or DEFAULT_SETTINGS
    body.etransfer_steps = [s.strip() for s in body.etransfer_steps if s.strip()]
    if not body.etransfer_steps:
        body.etransfer_steps = list(DEFAULT_ETRANSFER_STEPS)
    if not admin.is_super_admin:
        current_model = StoreSettings(**{k: v for k, v in current.items() if k != "key"})
        for field in ("etransfer_email", "etransfer_name", "instructions", "etransfer_steps"):
            if getattr(body, field) != getattr(current_model, field):
                raise HTTPException(status_code=403, detail="Only a super admin can change e-transfer settings.")
    await db.settings.update_one({"key": "store_settings"}, {"$set": body.model_dump()}, upsert=True)
    changed = [k for k, v in body.model_dump().items() if current.get(k) != v]
    if changed:
        await log_admin_action(admin, "Updated store settings", details=", ".join(changed[:12]))
    return body


# ---------- Coupons ----------
import secrets

COUPON_CODE_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"
COUPON_CODE_RE = re.compile(r"^[A-Z0-9\-]{3,24}$")

class CouponCreate(BaseModel):
    code: Optional[str] = None
    discount_type: str
    discount_value: float
    max_uses: Optional[int] = None
    expires_at: Optional[str] = None

class Coupon(BaseModel):
    id: str
    code: str
    discount_type: str
    discount_value: float
    max_uses: Optional[int] = None
    expires_at: Optional[str] = None
    uses_count: int = 0
    created_at: str
    created_by: str = ""

class CouponValidateIn(BaseModel):
    code: str


def _parse_expiry(value: str) -> datetime:
    try:
        exp = datetime.fromisoformat(value)
    except ValueError:
        exp = None
    if not exp:
        raise HTTPException(status_code=400, detail="Invalid expiry date")
    if not exp.tzinfo:
        exp = exp.replace(tzinfo=timezone.utc)
    return exp


def coupon_status(c: dict) -> str:
    if c.get("expires_at") and _parse_expiry(c["expires_at"]) < datetime.now(timezone.utc):
        return "expired"
    if c.get("max_uses") and c.get("uses_count", 0) >= c["max_uses"]:
        return "expired"
    return "unused" if c.get("uses_count", 0) == 0 else "live"


async def get_active_coupon(code: str) -> dict:
    normalized = (code or "").strip().upper()
    if not normalized:
        raise HTTPException(status_code=400, detail="Enter a coupon code")
    c = await db.coupons.find_one({"code": normalized}, {"_id": 0})
    if not c:
        raise HTTPException(status_code=404, detail="Coupon code not found")
    if coupon_status(c) == "expired":
        raise HTTPException(status_code=400, detail="This coupon has expired")
    return c


def coupon_discount_for(c: dict, merch_total: float) -> float:
    if c["discount_type"] == "percent":
        return round(merch_total * c["discount_value"] / 100, 2)
    return round(min(c["discount_value"], merch_total), 2)


async def claim_coupon_use(coupon: dict) -> None:
    query = {"id": coupon["id"]}
    if coupon.get("max_uses"):
        query["uses_count"] = {"$lt": coupon["max_uses"]}
    result = await db.coupons.update_one(query, {"$inc": {"uses_count": 1}})
    if result.modified_count == 0:
        raise HTTPException(status_code=400, detail="This coupon has been fully redeemed")


@api_router.post("/coupons/validate")
async def validate_coupon(body: CouponValidateIn, user: User = Depends(get_current_user)) -> dict:
    c = await get_active_coupon(body.code)
    return {"valid": True, "code": c["code"], "discount_type": c["discount_type"],
            "discount_value": c["discount_value"]}


def _validate_coupon_terms(body: CouponCreate) -> None:
    if body.discount_type not in ("percent", "fixed"):
        raise HTTPException(status_code=400, detail="Discount type must be 'percent' or 'fixed'")
    if body.discount_value <= 0:
        raise HTTPException(status_code=400, detail="Discount value must be greater than 0")
    if body.discount_type == "percent" and body.discount_value > 100:
        raise HTTPException(status_code=400, detail="Percent discount cannot exceed 100")
    if isinstance(body.max_uses, int) and body.max_uses <= 0:
        raise HTTPException(status_code=400, detail="Max uses must be at least 1")
    if body.expires_at and _parse_expiry(body.expires_at) < datetime.now(timezone.utc):
        raise HTTPException(status_code=400, detail="Expiry date must be in the future")


@api_router.post("/admin/coupons", response_model=Coupon)
async def create_coupon(body: CouponCreate, admin: User = Depends(require_admin)) -> Coupon:
    _validate_coupon_terms(body)
    code = (body.code or "").strip().upper()
    if code and not COUPON_CODE_RE.match(code):
        raise HTTPException(status_code=400, detail="Codes must be 3-24 letters, numbers or dashes")
    if not code:
        code = "".join(secrets.choice(COUPON_CODE_ALPHABET) for _ in range(8))
    if await db.coupons.find_one({"code": code}):
        raise HTTPException(status_code=400, detail=f"Coupon code {code} already exists")
    coupon = Coupon(
        id=str(uuid.uuid4()), code=code,
        discount_type=body.discount_type, discount_value=body.discount_value,
        max_uses=body.max_uses,
        expires_at=_parse_expiry(body.expires_at).isoformat() if body.expires_at else None,
        uses_count=0, created_at=datetime.now(timezone.utc).isoformat(), created_by=admin.email)
    await db.coupons.insert_one(coupon.model_dump())
    desc = f"{body.discount_value}% off" if body.discount_type == "percent" else f"${body.discount_value} off"
    await log_admin_action(admin, "Created coupon", code, desc)
    return coupon


COUPON_PAID_STATUSES = ["verified", "shipped", "completed"]

async def _coupon_order_stats() -> dict:
    stats = {}
    async for row in db.orders.aggregate([
        {"$match": {"coupon_code": {"$nin": [None, ""]}}},
        {"$group": {"_id": "$coupon_code",
                    "orders": {"$sum": 1},
                    "discount_given": {"$sum": {"$ifNull": ["$coupon_discount", 0]}},
                    "paid_orders": {"$sum": {"$cond": [{"$in": ["$status", COUPON_PAID_STATUSES]}, 1, 0]}},
                    "revenue": {"$sum": {"$cond": [{"$in": ["$status", COUPON_PAID_STATUSES]}, "$total", 0]}}}},
    ]):
        stats[row["_id"]] = row
    return stats


@api_router.get("/admin/coupons")
async def list_coupons(admin: User = Depends(require_admin)) -> dict:
    docs = await db.coupons.find({}, {"_id": 0}).sort("created_at", -1).to_list(1000)
    stats = await _coupon_order_stats()
    counts = {"unused": 0, "live": 0, "expired": 0}
    total_discount, total_revenue, total_redemptions = 0.0, 0.0, 0
    coupons = []
    for c in docs:
        st = coupon_status(c)
        counts[st] += 1
        s = stats.get(c["code"], {})
        discount_given = round(s.get("discount_given", 0.0), 2)
        revenue = round(s.get("revenue", 0.0), 2)
        total_discount += discount_given
        total_revenue += revenue
        total_redemptions += c.get("uses_count", 0)
        coupons.append({**c, "status": st, "orders": s.get("orders", 0),
                        "paid_orders": s.get("paid_orders", 0),
                        "discount_given": discount_given, "revenue": revenue})
    return {"coupons": coupons,
            "summary": {"total": len(docs), **counts,
                        "total_redemptions": total_redemptions,
                        "total_discount_given": round(total_discount, 2),
                        "coupon_revenue": round(total_revenue, 2)}}


@api_router.delete("/admin/coupons/{coupon_id}")
async def delete_coupon(coupon_id: str, admin: User = Depends(require_admin)) -> dict:
    existing = await db.coupons.find_one({"id": coupon_id}, {"_id": 0})
    if not existing:
        raise HTTPException(status_code=404, detail="Coupon not found")
    await db.coupons.delete_one({"id": coupon_id})
    await log_admin_action(admin, "Deleted coupon", existing.get("code", coupon_id))
    return {"deleted": True}


# ---------- Admin activity log ----------
async def log_admin_action(admin: User, action: str, target: str = "", details: str = "") -> None:
    try:
        await db.admin_logs.insert_one({
            "id": str(uuid.uuid4()),
            "admin_email": admin.email, "admin_name": admin.name or admin.email,
            "action": action, "target": target, "details": details,
            "created_at": datetime.now(timezone.utc).isoformat()})
    except Exception as e:
        logger.error(f"Audit log write failed: {e}")


@api_router.get("/admin/logs")
async def list_admin_logs(limit: int = 100, skip: int = 0, su: User = Depends(require_super_admin)) -> dict:
    limit = max(1, min(limit, 200))
    total = await db.admin_logs.count_documents({})
    docs = await db.admin_logs.find({}, {"_id": 0}).sort("created_at", -1).skip(max(0, skip)).to_list(limit)
    return {"logs": docs, "total": total}


# ---------- Bundles ----------
class BundleComponent(BaseModel):
    product_id: str
    quantity: int = 1

class BundleCreate(BaseModel):
    name: str
    description: str = ""
    image_url: Optional[str] = None
    components: List[BundleComponent]
    pricing_mode: str = "fixed"
    fixed_price: float = 0.0
    percent_off: float = 0.0
    is_active: bool = True

class Bundle(BundleCreate):
    id: str
    created_at: str


def _validate_bundle(body: BundleCreate) -> None:
    if not body.name.strip():
        raise HTTPException(status_code=400, detail="Bundle name is required")
    if len(body.components) < 2:
        raise HTTPException(status_code=400, detail="A bundle needs at least 2 products")
    if body.pricing_mode not in ("fixed", "percent"):
        raise HTTPException(status_code=400, detail="Pricing mode must be 'fixed' or 'percent'")
    if body.pricing_mode == "fixed" and body.fixed_price <= 0:
        raise HTTPException(status_code=400, detail="Fixed price must be greater than 0")
    if body.pricing_mode == "percent" and not (0 < body.percent_off < 100):
        raise HTTPException(status_code=400, detail="Percent off must be between 0 and 100")


async def _bundle_view(doc: dict) -> dict:
    """Enrich a bundle with live component details and computed pricing."""
    comps, total, available = [], 0.0, True
    for c in doc.get("components", []):
        p = await db.products.find_one({"id": c["product_id"]},
                                       {"_id": 0, "id": 1, "name": 1, "dosage": 1, "image_url": 1,
                                        "price": 1, "in_stock": 1, "stock_quantity": 1})
        if not p:
            available = False
            continue
        qty = max(1, int(c.get("quantity", 1)))
        comps.append({**p, "quantity": qty})
        total += p["price"] * qty
        if not p.get("in_stock") or p.get("stock_quantity", 0) < qty:
            available = False
    total = round(total, 2)
    if doc.get("pricing_mode") == "percent":
        price = round(total * (1 - float(doc.get("percent_off", 0)) / 100), 2)
    else:
        price = round(float(doc.get("fixed_price", 0)), 2)
    savings = round(max(0.0, total - price), 2)
    return {**doc, "components_detail": comps, "components_total": total,
            "bundle_price": price, "savings": savings, "available": available}


@api_router.get("/bundles")
async def list_bundles() -> list:
    docs = await db.bundles.find({"is_active": True}, {"_id": 0}).sort("created_at", -1).to_list(100)
    return [await _bundle_view(d) for d in docs]


@api_router.get("/admin/bundles")
async def admin_list_bundles(admin: User = Depends(require_admin)) -> list:
    docs = await db.bundles.find({}, {"_id": 0}).sort("created_at", -1).to_list(200)
    return [await _bundle_view(d) for d in docs]


@api_router.post("/admin/bundles")
async def create_bundle(body: BundleCreate, admin: User = Depends(require_admin)) -> dict:
    _validate_bundle(body)
    for c in body.components:
        if not await db.products.find_one({"id": c.product_id}, {"_id": 0, "id": 1}):
            raise HTTPException(status_code=400, detail=f"Product {c.product_id} not found")
    bundle = Bundle(**body.model_dump(), id=str(uuid.uuid4()), created_at=datetime.now(timezone.utc).isoformat())
    await db.bundles.insert_one(bundle.model_dump())
    await log_admin_action(admin, "Created bundle", body.name.strip())
    return await _bundle_view(bundle.model_dump())


@api_router.put("/admin/bundles/{bundle_id}")
async def update_bundle(bundle_id: str, body: BundleCreate, admin: User = Depends(require_admin)) -> dict:
    _validate_bundle(body)
    if not await db.bundles.find_one({"id": bundle_id}, {"_id": 0, "id": 1}):
        raise HTTPException(status_code=404, detail="Bundle not found")
    await db.bundles.update_one({"id": bundle_id}, {"$set": body.model_dump()})
    doc = await db.bundles.find_one({"id": bundle_id}, {"_id": 0})
    await log_admin_action(admin, "Updated bundle", body.name.strip())
    return await _bundle_view(doc)


@api_router.delete("/admin/bundles/{bundle_id}")
async def delete_bundle(bundle_id: str, admin: User = Depends(require_admin)) -> dict:
    existing = await db.bundles.find_one({"id": bundle_id}, {"_id": 0})
    if not existing:
        raise HTTPException(status_code=404, detail="Bundle not found")
    await db.bundles.delete_one({"id": bundle_id})
    await log_admin_action(admin, "Deleted bundle", existing.get("name", bundle_id))
    return {"deleted": True}


# ---------- Orders ----------
def _check_bot_signals(body: OrderCreate) -> None:
    if not body.items:
        raise HTTPException(status_code=400, detail="Cart is empty")
    if body.company:  # honeypot: hidden field must remain empty
        raise HTTPException(status_code=400, detail="Order rejected")
    if isinstance(body.elapsed_ms, int) and body.elapsed_ms < ORDER_MIN_SECONDS * 1000:
        raise HTTPException(status_code=400, detail="Please take a moment to review your order and try again.")


def _check_order_throttle(user: User) -> None:
    if _rate_limited(user.user_id):
        raise HTTPException(status_code=429, detail="Too many attempts. Please wait a minute and try again.")
    last = _last_order_at.get(user.user_id)
    if last and _time.time() - last < ORDER_COOLDOWN_SECONDS:
        wait = int(ORDER_COOLDOWN_SECONDS - (_time.time() - last))
        raise HTTPException(status_code=429, detail=f"Please wait {wait}s before placing another order.")


async def enforce_order_guards(body: OrderCreate, request: Request, user: User) -> None:
    """Anti-bot / abuse checks: honeypot, min-time, rate limit, cooldown, Turnstile."""
    _check_bot_signals(body)
    _check_order_throttle(user)
    remote_ip = request.headers.get("x-forwarded-for", "").split(",")[0].strip() or (request.client.host if request.client else None)
    if not await verify_turnstile(body.turnstile_token, remote_ip):
        raise HTTPException(status_code=400, detail="Human verification failed. Please try again.")


def tier_percent(tiers: list, qty: int) -> float:
    applicable = [t for t in tiers if qty >= t["min_qty"]]
    if not applicable:
        return 0.0
    return float(max(applicable, key=lambda t: t["min_qty"])["percent"])


async def build_order_items(items_in: List[OrderItemIn]) -> tuple[List[OrderItem], float, float]:
    """Per-product volume discounts: product's own tiers, falling back to the global default tiers."""
    sdoc = await db.settings.find_one({"key": "store_settings"}, {"_id": 0, "volume_discounts": 1}) or {}
    default_tiers = sdoc.get("volume_discounts") or []
    items, subtotal, discount_total = [], 0.0, 0.0
    for it in items_in:
        qty = max(1, it.quantity)
        if it.product_id.startswith("bundle:"):
            bdoc = await db.bundles.find_one({"id": it.product_id[7:], "is_active": True}, {"_id": 0})
            if not bdoc:
                raise HTTPException(status_code=400, detail="One of the bundles in your cart is no longer available")
            view = await _bundle_view(bdoc)
            items.append(OrderItem(product_id=it.product_id, name=bdoc["name"], dosage="Bundle",
                                   price=view["bundle_price"], quantity=qty, discount_percent=0.0))
            subtotal += view["bundle_price"] * qty
            continue
        doc = await db.products.find_one({"id": it.product_id}, {"_id": 0})
        if not doc:
            raise HTTPException(status_code=400, detail=f"Product {it.product_id} not found")
        tiers = doc.get("volume_tiers") or default_tiers
        pct = tier_percent(tiers, qty)
        line_total = doc["price"] * qty
        discount_total += round(line_total * pct / 100, 2)
        items.append(OrderItem(product_id=doc["id"], name=doc["name"], dosage=doc.get("dosage", ""),
                               price=doc["price"], quantity=qty, discount_percent=pct))
        subtotal += line_total
    return items, round(subtotal, 2), round(discount_total, 2)


async def shipping_for(merch_total: float) -> float:
    sdoc = await db.settings.find_one({"key": "store_settings"}, {"_id": 0}) or {}
    threshold = float(sdoc.get("free_shipping_threshold", 300.0))
    fee = float(sdoc.get("shipping_fee", 20.0))
    return 0.0 if merch_total >= threshold else fee


async def card_fee_for(pre_fee_total: float) -> float:
    sdoc = await db.settings.find_one({"key": "store_settings"}, {"_id": 0}) or {}
    pct = float(sdoc.get("card_fee_percent", 2.9))
    fixed = float(sdoc.get("card_fee_fixed", 0.30))
    return round(pre_fee_total * pct / 100 + fixed, 2)


POSTAL_RE = re.compile(r"^[A-Za-z]\d[A-Za-z][ -]?\d[A-Za-z]\d$")

def validate_shipping_address(sa: ShippingAddress) -> ShippingAddress:
    for field in ("name", "line1", "city", "province", "postal_code"):
        if not getattr(sa, field).strip():
            raise HTTPException(status_code=400, detail="Please complete your shipping address.")
    postal = sa.postal_code.strip().upper()
    if sa.country == "Canada" and not POSTAL_RE.match(postal):
        raise HTTPException(status_code=400, detail="Please enter a valid Canadian postal code (e.g. K1A 0B1).")
    sa.postal_code = postal
    return sa


async def _resolve_coupon(coupon_code: Optional[str], merch_total: float) -> tuple[Optional[dict], float]:
    """Validate an optional coupon code and compute its discount against the merch total."""
    if not coupon_code or not coupon_code.strip():
        return None, 0.0
    coupon = await get_active_coupon(coupon_code)
    return coupon, coupon_discount_for(coupon, merch_total)


async def _resolve_rewards(user: User, redeem_points: bool, cap: float) -> tuple[float, int]:
    """Compute (rewards_discount, points_used) capped at the post-coupon merch total."""
    if not redeem_points:
        return 0.0, 0
    enabled, _, redeem_rate = await rewards_config()
    if not enabled or redeem_rate <= 0:
        return 0.0, 0
    udoc = await db.users.find_one({"user_id": user.user_id}, {"_id": 0, "points": 1}) or {}
    pts = int(udoc.get("points") or 0)
    rewards_discount = round(min(pts / redeem_rate, cap), 2)
    points_used = int(round(rewards_discount * redeem_rate))
    if points_used <= 0:
        return 0.0, 0
    return rewards_discount, points_used


@api_router.post("/orders", response_model=Order)
async def create_order(body: OrderCreate, request: Request, user: User = Depends(get_current_user)) -> Order:
    await enforce_order_guards(body, request, user)
    if body.payment_method not in ("etransfer", "card"):
        raise HTTPException(status_code=400, detail="Invalid payment method")
    if body.payment_method == "card":
        sdoc_check = await db.settings.find_one({"key": "store_settings"}, {"_id": 0}) or {}
        if not sdoc_check.get("card_payments_enabled", False):
            raise HTTPException(status_code=400, detail="Card payments are currently unavailable. Please pay by Interac e-Transfer.")
    shipping_address = validate_shipping_address(body.shipping_address)
    items, subtotal, discount_amount = await build_order_items(body.items)
    merch_total = round(subtotal - discount_amount, 2)
    coupon, coupon_discount = await _resolve_coupon(body.coupon_code, merch_total)
    after_coupon = round(merch_total - coupon_discount, 2)
    rewards_discount, points_used = await _resolve_rewards(user, body.redeem_points, after_coupon)
    shipping = await shipping_for(merch_total)
    pre_fee_total = round(after_coupon - rewards_discount + shipping, 2)
    card_fee = await card_fee_for(pre_fee_total) if body.payment_method == "card" else 0.0
    if coupon:
        await claim_coupon_use(coupon)
    order = Order(
        id=str(uuid.uuid4()),
        order_number=f"SP-{uuid.uuid4().hex[:6].upper()}",
        user_id=user.user_id, email=user.email, customer_name=user.name,
        items=items, subtotal=subtotal,
        discount_percent=0.0, discount_amount=discount_amount,
        rewards_discount=rewards_discount, rewards_points_used=points_used,
        coupon_code=coupon["code"] if coupon else None, coupon_discount=coupon_discount,
        shipping_fee=shipping,
        payment_method=body.payment_method, card_fee=card_fee,
        total=round(pre_fee_total + card_fee, 2),
        status="awaiting_payment" if body.payment_method == "card" else "pending",
        shipping_address=shipping_address,
        created_at=datetime.now(timezone.utc).isoformat()
    )
    await db.orders.insert_one(order.model_dump())
    if points_used:
        await db.users.update_one({"user_id": user.user_id}, {"$inc": {"points": -points_used}})
    _last_order_at[user.user_id] = _time.time()
    if body.payment_method == "etransfer":
        sdoc = await db.settings.find_one({"key": "store_settings"}, {"_id": 0}) or {}
        send_order_email("placed", order.model_dump(), sdoc, _base_url_from(request))
    return order

@api_router.get("/orders/my", response_model=List[Order])
async def my_orders(user: User = Depends(get_current_user)) -> List[Order]:
    docs = await db.orders.find({"user_id": user.user_id}, {"_id": 0}).sort("created_at", -1).to_list(200)
    return [Order(**d) for d in docs]

@api_router.get("/orders/{order_id}", response_model=Order)
async def get_order(order_id: str, user: User = Depends(get_current_user)) -> Order:
    doc = await db.orders.find_one({"id": order_id}, {"_id": 0})
    if not doc:
        raise HTTPException(status_code=404, detail="Order not found")
    if doc["user_id"] != user.user_id and not user.is_admin:
        raise HTTPException(status_code=403, detail="Access denied")
    return Order(**doc)

@api_router.get("/admin/orders", response_model=List[Order])
async def admin_orders(status: Optional[str] = None, q: Optional[str] = None, sort: str = "date_desc",
                       admin: User = Depends(require_admin)):
    query = {}
    if status:
        query["status"] = status
    if q and q.strip():
        rx = {"$regex": re.escape(q.strip()), "$options": "i"}
        query["$or"] = [{"order_number": rx}, {"email": rx}, {"customer_name": rx}, {"tracking_number": rx}]
    sort_map = {"date_desc": ("created_at", -1), "date_asc": ("created_at", 1),
                "total_desc": ("total", -1), "total_asc": ("total", 1),
                "order_asc": ("order_number", 1), "order_desc": ("order_number", -1),
                "status_asc": ("status", 1), "status_desc": ("status", -1)}
    key, direction = sort_map.get(sort, ("created_at", -1))
    docs = await db.orders.find(query, {"_id": 0}).sort(key, direction).to_list(500)
    return [Order(**d) for d in docs]

async def _adjust_product_stock(product_id: str, delta: int) -> None:
    prod = await db.products.find_one({"id": product_id}, {"_id": 0})
    if not prod:
        return
    old_qty = prod.get("stock_quantity", 0)
    new_qty = max(0, old_qty + delta)
    await db.products.update_one({"id": product_id},
                                 {"$set": {"stock_quantity": new_qty, "in_stock": new_qty > 0}})
    if delta > 0 and new_qty > 0 and not prod.get("in_stock"):
        await notify_stock_alerts(product_id)
    if delta < 0:
        await _maybe_send_low_stock_alert(prod, old_qty, new_qty)


async def _maybe_send_low_stock_alert(prod: dict, old_qty: int, new_qty: int) -> None:
    """One-shot admin alert when stock crosses down through the configured threshold."""
    sdoc = await db.settings.find_one({"key": "store_settings"}, {"_id": 0, "low_stock_threshold": 1}) or {}
    threshold = int(sdoc.get("low_stock_threshold", 5) or 0)
    if threshold <= 0 or not (old_qty > threshold >= new_qty):
        return
    admins = await db.users.find({"is_admin": True, "is_blocked": {"$ne": True}}, {"_id": 0, "email": 1}).to_list(50)
    recipients = [a["email"] for a in admins if a.get("email")]
    if not recipients:
        return
    base_url = (os.environ.get("CORS_ORIGINS", "").split(",")[0] or "").strip().rstrip("/")
    send_low_stock_email(prod, new_qty, threshold, recipients, base_url)


async def adjust_inventory(order_items: list, direction: int) -> None:
    """direction=-1 decrements stock (order verified), +1 restores it (paid order cancelled).
    Bundle line items expand to their component products."""
    for item in order_items:
        qty = item.get("quantity", 0)
        pid = str(item.get("product_id", ""))
        if pid.startswith("bundle:"):
            bdoc = await db.bundles.find_one({"id": pid[7:]}, {"_id": 0, "components": 1})
            for c in (bdoc or {}).get("components", []):
                await _adjust_product_stock(c["product_id"], direction * max(1, int(c.get("quantity", 1))) * qty)
            continue
        await _adjust_product_stock(pid, direction * qty)


async def _apply_verification(existing: dict, update: dict) -> None:
    """Stock decrement + rewards points earn when an order is first verified."""
    update["verified_at"] = datetime.now(timezone.utc).isoformat()
    await adjust_inventory(existing.get("items", []), -1)
    enabled, earn_rate, _ = await rewards_config()
    if enabled and not existing.get("points_earned"):
        base = max(0.0, existing.get("total", 0.0) - existing.get("shipping_fee", 0.0))
        pts = round(base * earn_rate)
        if pts > 0:
            update["points_earned"] = pts
            await db.users.update_one({"user_id": existing["user_id"]}, {"$inc": {"points": pts}})


async def _apply_cancellation(existing: dict, update: dict, prev: str) -> None:
    """Restore stock, claw back earned points and refund redeemed points."""
    if prev in ("verified", "shipped", "completed"):
        await adjust_inventory(existing.get("items", []), +1)
        if existing.get("points_earned"):
            await db.users.update_one({"user_id": existing["user_id"]},
                                      {"$inc": {"points": -int(existing["points_earned"])}})
            update["points_earned"] = 0
    if existing.get("rewards_points_used"):
        await db.users.update_one({"user_id": existing["user_id"]},
                                  {"$inc": {"points": int(existing["rewards_points_used"])}})


VALID_ORDER_STATUSES = ("pending", "awaiting_payment", "verified", "shipped", "completed", "cancelled")


async def _apply_status_transition(existing: dict, update: dict, new_status: str, prev: str) -> None:
    if new_status == "verified" and prev != "verified":
        await _apply_verification(existing, update)
    elif new_status == "cancelled" and prev != "cancelled":
        await _apply_cancellation(existing, update, prev)


async def _send_status_email(doc: dict, new_status: str, prev: str, base_url: str) -> None:
    if new_status in ("verified", "shipped") and prev != new_status:
        sdoc = await db.settings.find_one({"key": "store_settings"}, {"_id": 0}) or {}
        send_order_email(new_status, doc, sdoc, base_url)


@api_router.put("/admin/orders/{order_id}/status", response_model=Order)
async def update_order_status(order_id: str, body: StatusUpdate, request: Request, admin: User = Depends(require_admin)) -> Order:
    if body.status not in VALID_ORDER_STATUSES:
        raise HTTPException(status_code=400, detail="Invalid status")
    existing = await db.orders.find_one({"id": order_id}, {"_id": 0})
    if not existing:
        raise HTTPException(status_code=404, detail="Order not found")
    prev = existing.get("status")
    update = {"status": body.status}
    if body.status == "completed" and prev != "completed":
        update["completed_at"] = datetime.now(timezone.utc).isoformat()
    if isinstance(body.tracking_number, str):
        update["tracking_number"] = body.tracking_number.strip()
    await _apply_status_transition(existing, update, body.status, prev)
    await db.orders.update_one({"id": order_id}, {"$set": update})
    doc = await db.orders.find_one({"id": order_id}, {"_id": 0})
    await _send_status_email(doc, body.status, prev, _base_url_from(request))
    if body.status != prev:
        await log_admin_action(admin, "Updated order status", existing.get("order_number", order_id), f"{prev} → {body.status}")
    return Order(**doc)

@api_router.put("/admin/orders/{order_id}/tracking", response_model=Order)
async def update_order_tracking(order_id: str, body: TrackingUpdate, admin: User = Depends(require_admin)) -> Order:
    result = await db.orders.update_one({"id": order_id}, {"$set": {"tracking_number": body.tracking_number.strip()}})
    if result.matched_count == 0:
        raise HTTPException(status_code=404, detail="Order not found")
    doc = await db.orders.find_one({"id": order_id}, {"_id": 0})
    await log_admin_action(admin, "Updated tracking", doc.get("order_number", order_id), body.tracking_number.strip())
    return Order(**doc)


class BulkDeleteOrders(BaseModel):
    order_ids: List[str]


async def _reverse_and_delete_order(existing: dict) -> None:
    """Reverse side-effects (stock + loyalty points) then remove the order."""
    if existing.get("status") != "cancelled":
        await _apply_cancellation(existing, {}, existing.get("status"))
    await db.orders.delete_one({"id": existing["id"]})


@api_router.delete("/admin/orders/{order_id}")
async def delete_order(order_id: str, su: User = Depends(require_super_admin)) -> dict:
    existing = await db.orders.find_one({"id": order_id}, {"_id": 0})
    if not existing:
        raise HTTPException(status_code=404, detail="Order not found")
    await _reverse_and_delete_order(existing)
    await log_admin_action(su, "Deleted order", existing.get("order_number", order_id))
    return {"deleted": 1}


@api_router.post("/admin/orders/bulk-delete")
async def bulk_delete_orders(body: BulkDeleteOrders, su: User = Depends(require_super_admin)) -> dict:
    if not body.order_ids:
        raise HTTPException(status_code=400, detail="No orders selected")
    deleted = 0
    numbers = []
    for oid in body.order_ids:
        existing = await db.orders.find_one({"id": oid}, {"_id": 0})
        if existing:
            await _reverse_and_delete_order(existing)
            numbers.append(existing.get("order_number", oid))
            deleted += 1
    if deleted:
        await log_admin_action(su, "Bulk-deleted orders", f"{deleted} order(s)", ", ".join(numbers[:20]))
    return {"deleted": deleted}


# ---------- Card payments (Stripe) ----------
class PaymentCheckoutIn(BaseModel):
    order_id: str
    origin_url: str


def _create_stripe_session(order: dict, origin_url: str):
    amount_cents = int(round(order["total"] * 100))
    return stripe.checkout.Session.create(
        line_items=[{"price_data": {
            "currency": "cad",
            "product_data": {"name": f"Eternal Biolabs — Order {order['order_number']}"},
            "unit_amount": amount_cents,
        }, "quantity": 1}],
        mode="payment",
        success_url=f"{origin_url}/order/{order['id']}?session_id={{CHECKOUT_SESSION_ID}}",
        cancel_url=f"{origin_url}/order/{order['id']}?canceled=1",
        metadata={"order_id": order["id"], "order_number": order["order_number"], "user_id": order["user_id"]},
    )


@api_router.post("/payments/checkout")
async def create_payment_checkout(body: PaymentCheckoutIn, user: User = Depends(get_current_user)) -> dict:
    sdoc_check = await db.settings.find_one({"key": "store_settings"}, {"_id": 0}) or {}
    if not sdoc_check.get("card_payments_enabled", False):
        raise HTTPException(status_code=400, detail="Card payments are currently unavailable. Please pay by Interac e-Transfer.")
    order = await db.orders.find_one({"id": body.order_id}, {"_id": 0})
    if not order:
        raise HTTPException(status_code=404, detail="Order not found")
    if order["user_id"] != user.user_id:
        raise HTTPException(status_code=403, detail="Access denied")
    if order.get("status") != "awaiting_payment":
        raise HTTPException(status_code=400, detail="This order is not awaiting card payment.")
    try:
        session = await asyncio.to_thread(_create_stripe_session, order, body.origin_url.rstrip("/"))
    except Exception as e:
        logger.error(f"Stripe session create failed for {order['order_number']}: {e}")
        raise HTTPException(status_code=502, detail="Could not start card payment. Please try again.")
    now = datetime.now(timezone.utc).isoformat()
    await db.payment_transactions.insert_one({
        "session_id": session.id, "order_id": order["id"], "user_id": order["user_id"],
        "amount": order["total"], "currency": "cad",
        "status": "initiated", "payment_status": "pending",
        "created_at": now, "updated_at": now})
    await db.orders.update_one({"id": order["id"]}, {"$set": {"stripe_session_id": session.id}})
    return {"checkout_url": session.url, "session_id": session.id}


async def _mark_paid(session_id: str, extra: Optional[dict] = None) -> bool:
    """Idempotent paid-flip on the transaction; only the winning caller gets True."""
    update = {"status": "completed", "payment_status": "paid",
              "updated_at": datetime.now(timezone.utc).isoformat()}
    if extra:
        update.update(extra)
    result = await db.payment_transactions.update_one(
        {"session_id": session_id, "payment_status": {"$ne": "paid"}}, {"$set": update})
    return result.modified_count > 0


async def _fulfill_card_order(session_id: str, base_url: str = "") -> None:
    """Auto-verify a paid card order: decrement stock, award points, email the customer."""
    tx = await db.payment_transactions.find_one({"session_id": session_id}, {"_id": 0})
    if not tx:
        return
    order = await db.orders.find_one({"id": tx["order_id"]}, {"_id": 0})
    if not order or order.get("status") != "awaiting_payment":
        return
    update = {"status": "verified"}
    await _apply_verification(order, update)
    await db.orders.update_one({"id": order["id"]}, {"$set": update})
    doc = await db.orders.find_one({"id": order["id"]}, {"_id": 0})
    sdoc = await db.settings.find_one({"key": "store_settings"}, {"_id": 0}) or {}
    send_order_email("verified", doc, sdoc, base_url)
    logger.info(f"Card payment fulfilled for order {order['order_number']}")


@api_router.get("/payments/status/{session_id}")
async def payment_status(session_id: str, request: Request) -> dict:
    tx = await db.payment_transactions.find_one({"session_id": session_id}, {"_id": 0})
    if not tx:
        raise HTTPException(status_code=404, detail="Transaction not found")
    if tx.get("payment_status") != "paid":
        # Webhook fallback: ask Stripe directly while still pending
        try:
            s = await asyncio.to_thread(stripe.checkout.Session.retrieve, session_id)
            if s.payment_status == "paid" or s.status == "complete":
                if await _mark_paid(session_id, {"stripe_payment_intent_id": s.payment_intent}):
                    await _fulfill_card_order(session_id, _base_url_from(request))
                tx = await db.payment_transactions.find_one({"session_id": session_id}, {"_id": 0})
        except Exception as e:
            logger.warning(f"Stripe status poll failed for {session_id}: {e}")
    return {"session_id": tx["session_id"], "status": tx["status"],
            "payment_status": tx["payment_status"], "order_id": tx.get("order_id")}


@api_router.post("/stripe/webhook")
async def stripe_webhook(request: Request) -> dict:
    payload = await request.body()
    sig = request.headers.get("stripe-signature", "")
    try:
        event = await asyncio.to_thread(stripe.Webhook.construct_event, payload, sig, STRIPE_WEBHOOK_SECRET)
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid signature")
    obj, event_type = event["data"]["object"], event["type"]
    session_id = obj.get("id")
    now = datetime.now(timezone.utc).isoformat()
    if event_type == "checkout.session.completed" and obj.get("payment_status") == "paid":
        if await _mark_paid(session_id, {"stripe_payment_intent_id": obj.get("payment_intent")}):
            await _fulfill_card_order(session_id, _base_url_from(request))
    elif event_type == "checkout.session.async_payment_succeeded":
        if await _mark_paid(session_id):
            await _fulfill_card_order(session_id, _base_url_from(request))
    elif event_type == "checkout.session.async_payment_failed":
        await db.payment_transactions.update_one({"session_id": session_id},
            {"$set": {"status": "failed", "payment_status": "failed", "updated_at": now}})
    elif event_type == "checkout.session.expired":
        await db.payment_transactions.update_one(
            {"session_id": session_id, "payment_status": {"$ne": "paid"}},
            {"$set": {"status": "expired", "payment_status": "expired", "updated_at": now}})
    return {"status": "ok"}


# ---------- Saved carts ----------
class CartSyncIn(BaseModel):
    items: List[dict]


@api_router.get("/cart")
async def get_saved_cart(user: User = Depends(get_current_user)) -> dict:
    doc = await db.carts.find_one({"user_id": user.user_id}, {"_id": 0})
    return {"items": (doc or {}).get("items", [])}


@api_router.put("/cart")
async def save_cart(body: CartSyncIn, user: User = Depends(get_current_user)) -> dict:
    items = [i for i in body.items if isinstance(i, dict) and i.get("product_id")][:100]
    await db.carts.update_one(
        {"user_id": user.user_id},
        {"$set": {"items": items, "updated_at": datetime.now(timezone.utc).isoformat()}},
        upsert=True)
    return {"saved": len(items)}


# ---------- Tracking number extraction (AI photo scan) ----------
TRACKING_IMG_EXTS = {"jpg", "jpeg", "png", "webp"}


@api_router.post("/admin/orders/extract-tracking")
async def extract_tracking_number(file: UploadFile = File(...), admin: User = Depends(require_admin)) -> dict:
    ext = file.filename.split(".")[-1].lower() if "." in (file.filename or "") else ""
    ctype = (file.content_type or "").lower()
    if ext not in TRACKING_IMG_EXTS and not ctype.startswith("image/"):
        raise HTTPException(status_code=400, detail="Please upload a photo (JPG, PNG or WEBP)")
    data = await file.read()
    if len(data) > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail="Photo too large (max 10MB)")
    from emergentintegrations.llm.chat import LlmChat, UserMessage, ImageContent
    chat = LlmChat(
        api_key=os.environ.get("EMERGENT_LLM_KEY", ""),
        session_id=f"tracking-ocr-{uuid.uuid4().hex[:8]}",
        system_message="You read shipping label photos and extract the carrier tracking number exactly as printed.",
    ).with_model("openai", "gpt-5.4")
    msg = UserMessage(
        text=("Extract the tracking number from this shipping label photo. Reply with ONLY the tracking number, "
              "keeping its exact characters and spacing. If no tracking number is visible, reply exactly NONE."),
        file_contents=[ImageContent(image_base64=base64.b64encode(data).decode())])
    try:
        resp = await chat.send_message(msg)
    except Exception as e:
        logger.error(f"Tracking OCR failed: {e}")
        raise HTTPException(status_code=502, detail="Could not read the photo — try again or type the number manually.")
    text = str(resp or "").strip().strip('"').strip()
    if not text or text.upper() == "NONE" or len(text) > 60 or "\n" in text:
        raise HTTPException(status_code=422, detail="No tracking number found in the photo — try a clearer shot.")
    return {"tracking_number": text}


# ---------- Users (admin) ----------
class AdminToggle(BaseModel):
    is_admin: bool

class SuperToggle(BaseModel):
    is_super_admin: bool

class BlockToggle(BaseModel):
    is_blocked: bool

@api_router.get("/admin/users")
async def list_users(admin: User = Depends(require_admin)) -> list:
    users = await db.users.find({}, {"_id": 0}).sort("created_at", -1).to_list(2000)
    stats = {}
    async for row in db.orders.aggregate([
        {"$match": {"status": {"$in": ["verified", "shipped", "completed"]}}},
        {"$group": {"_id": "$user_id", "orders_count": {"$sum": 1}, "total_spent": {"$sum": "$total"}}},
    ]):
        stats[row["_id"]] = row
    return [{
        "user_id": u["user_id"], "email": u["email"], "name": u.get("name", ""),
        "picture": u.get("picture"), "is_admin": bool(u.get("is_admin")),
        "is_super_admin": bool(u.get("is_super_admin")),
        "is_general_admin": bool(u.get("is_general_admin")),
        "is_blocked": bool(u.get("is_blocked")),
        "points": int(u.get("points") or 0),
        "created_at": u.get("created_at"),
        "orders_count": stats.get(u["user_id"], {}).get("orders_count", 0),
        "total_spent": round(stats.get(u["user_id"], {}).get("total_spent", 0.0), 2),
    } for u in users]


async def _get_target_user(user_id: str, actor: User, action: str) -> dict:
    """Fetch a managed user, enforcing self-protection and the role hierarchy."""
    target = await db.users.find_one({"user_id": user_id}, {"_id": 0})
    if not target:
        raise HTTPException(status_code=404, detail="User not found")
    if user_id == actor.user_id:
        raise HTTPException(status_code=400, detail=f"You cannot {action} your own account")
    if role_level(target) >= role_level(actor.model_dump()):
        raise HTTPException(status_code=403, detail=f"You can only {action} users below your admin level")
    return target


@api_router.put("/admin/users/{user_id}/admin")
async def toggle_user_admin(user_id: str, body: AdminToggle, su: User = Depends(require_super_admin)) -> dict:
    target = await _get_target_user(user_id, su, "change permissions for")
    update = {"is_admin": body.is_admin}
    if not body.is_admin:
        update["is_super_admin"] = False
    await db.users.update_one({"user_id": user_id}, {"$set": update})
    await log_admin_action(su, "Granted admin role" if body.is_admin else "Revoked admin role", target.get("email", user_id))
    return {"user_id": user_id, "is_admin": body.is_admin}


@api_router.put("/admin/users/{user_id}/super")
async def toggle_user_super(user_id: str, body: SuperToggle, ga: User = Depends(require_general_admin)) -> dict:
    target = await _get_target_user(user_id, ga, "change permissions for")
    update = {"is_super_admin": body.is_super_admin}
    if body.is_super_admin:
        update["is_admin"] = True
    await db.users.update_one({"user_id": user_id}, {"$set": update})
    await log_admin_action(ga, "Granted super admin role" if body.is_super_admin else "Revoked super admin role", target.get("email", user_id))
    return {"user_id": user_id, "is_super_admin": body.is_super_admin}


@api_router.put("/admin/users/{user_id}/block")
async def toggle_user_block(user_id: str, body: BlockToggle, actor: User = Depends(require_admin)) -> dict:
    target = await _get_target_user(user_id, actor, "block" if body.is_blocked else "unblock")
    await db.users.update_one({"user_id": user_id}, {"$set": {"is_blocked": body.is_blocked}})
    if body.is_blocked:
        await db.user_sessions.delete_many({"user_id": user_id})
    await log_admin_action(actor, "Blocked user" if body.is_blocked else "Unblocked user", target.get("email", user_id))
    return {"user_id": user_id, "is_blocked": body.is_blocked}


@api_router.delete("/admin/users/{user_id}")
async def delete_user(user_id: str, su: User = Depends(require_super_admin)) -> dict:
    target = await _get_target_user(user_id, su, "delete")
    await db.users.delete_one({"user_id": user_id})
    await db.user_sessions.delete_many({"user_id": user_id})
    await db.stock_alerts.delete_many({"email": target.get("email", "").lower()})
    await log_admin_action(su, "Deleted user", target.get("email", user_id))
    return {"deleted": True, "user_id": user_id}


# ---------- Stats (admin) ----------
PAID_STATUSES = ["verified", "shipped", "completed"]

async def _revenue_since(since_iso: Optional[str]) -> dict:
    match = {"status": {"$in": PAID_STATUSES}}
    if since_iso:
        match["created_at"] = {"$gte": since_iso}
    rows = await db.orders.aggregate([
        {"$match": match},
        {"$group": {"_id": None, "revenue": {"$sum": "$total"}, "orders": {"$sum": 1}}},
    ]).to_list(1)
    if not rows:
        return {"revenue": 0.0, "orders": 0}
    return {"revenue": round(rows[0]["revenue"], 2), "orders": rows[0]["orders"]}

async def _points_stats() -> dict:
    rows = await db.users.aggregate([
        {"$group": {"_id": None, "points": {"$sum": {"$ifNull": ["$points", 0]}}}}]).to_list(1)
    outstanding = int(rows[0]["points"]) if rows else 0
    _, _, redeem_rate = await rewards_config()
    liability = round(outstanding / redeem_rate, 2) if redeem_rate else 0.0
    return {"outstanding": outstanding, "liability": liability, "redeem_rate": redeem_rate}


async def _top_products_stats(since_iso: str) -> list:
    rows = await db.orders.aggregate([
        {"$match": {"status": {"$in": PAID_STATUSES}, "created_at": {"$gte": since_iso}}},
        {"$unwind": "$items"},
        {"$group": {"_id": {"name": "$items.name", "dosage": "$items.dosage"},
                    "units": {"$sum": "$items.quantity"},
                    "revenue": {"$sum": {"$multiply": ["$items.price", "$items.quantity",
                                {"$subtract": [1, {"$divide": [{"$ifNull": ["$items.discount_percent", 0]}, 100]}]}]}}}},
        {"$sort": {"revenue": -1}}, {"$limit": 5},
    ]).to_list(5)
    return [{"name": t["_id"]["name"], "dosage": t["_id"]["dosage"],
             "units": t["units"], "revenue": round(t["revenue"], 2)} for t in rows]


async def _customer_stats(since_iso: str) -> dict:
    total = await db.users.count_documents({})
    new_30d = await db.users.count_documents({"created_at": {"$gte": since_iso}})
    rows = await db.orders.aggregate([
        {"$match": {"status": {"$in": PAID_STATUSES}}},
        {"$group": {"_id": "$user_id", "n": {"$sum": 1}}},
        {"$group": {"_id": None, "buyers": {"$sum": 1}, "repeat": {"$sum": {"$cond": [{"$gt": ["$n", 1]}, 1, 0]}}}},
    ]).to_list(1)
    buyers = rows[0]["buyers"] if rows else 0
    repeat_rate = round(rows[0]["repeat"] / buyers * 100, 1) if buyers else 0.0
    return {"total": total, "new_30d": new_30d, "buyers": buyers, "repeat_rate": repeat_rate}


async def _demand_signals() -> list:
    """Out-of-stock demand: how many customers are waiting per product."""
    rows = await db.stock_alerts.aggregate([
        {"$group": {"_id": "$product_id", "waiting": {"$sum": 1}}},
        {"$sort": {"waiting": -1}}, {"$limit": 10},
    ]).to_list(10)
    out = []
    for r in rows:
        prod = await db.products.find_one({"id": r["_id"]}, {"_id": 0, "name": 1, "dosage": 1, "in_stock": 1})
        if prod:
            out.append({"product_id": r["_id"], "name": prod["name"], "dosage": prod.get("dosage", ""),
                        "waiting": r["waiting"], "in_stock": prod.get("in_stock", False)})
    return out


@api_router.get("/admin/stats")
async def admin_stats(admin: User = Depends(require_admin)) -> dict:
    now = datetime.now(timezone.utc)
    d30 = (now - timedelta(days=30)).isoformat()
    revenue = {
        "today": await _revenue_since(now.replace(hour=0, minute=0, second=0, microsecond=0).isoformat()),
        "week": await _revenue_since((now - timedelta(days=7)).isoformat()),
        "month": await _revenue_since(d30),
        "all_time": await _revenue_since(None),
    }
    status_counts = {row["_id"]: row["count"] async for row in db.orders.aggregate(
        [{"$group": {"_id": "$status", "count": {"$sum": 1}}}])}
    month = revenue["month"]
    return {
        "revenue": revenue,
        "aov_30d": round(month["revenue"] / month["orders"], 2) if month["orders"] else 0.0,
        "status_counts": status_counts,
        "pending_orders": status_counts.get("pending", 0),
        "points": await _points_stats(),
        "top_products_30d": await _top_products_stats(d30),
        "customers": await _customer_stats(d30),
        "demand_signals": await _demand_signals(),
    }


# ---------- Label PDFs (admin) ----------
LABEL_PREFIX = f"{APP_NAME}/labels/"

@api_router.get("/admin/labels")
async def list_labels(admin: User = Depends(require_admin)) -> list:
    docs = await db.files.find(
        {"storage_path": {"$regex": f"^{LABEL_PREFIX}"}, "is_deleted": False},
        {"_id": 0}).sort("original_filename", 1).to_list(300)
    return [{"name": d["original_filename"], "url_path": f"/api/files/{d['storage_path']}",
             "size": d.get("size"), "updated_at": d.get("updated_at") or d.get("created_at")} for d in docs]


def _safe_label_filename(name: str) -> str:
    base = re.sub(r"[^A-Za-z0-9._\- ()+]", "_", (name or "label.pdf").strip())
    if not base.lower().endswith(".pdf"):
        base += ".pdf"
    return base


@api_router.post("/admin/labels/upload")
async def upload_label(file: UploadFile = File(...), replace_path: Optional[str] = Form(None),
                       admin: User = Depends(require_admin)) -> dict:
    ext = file.filename.split(".")[-1].lower() if "." in (file.filename or "") else ""
    if ext != "pdf":
        raise HTTPException(status_code=400, detail="Labels must be PDF files")
    data = await file.read()
    if len(data) > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail="File too large (max 10MB)")
    if replace_path:
        if not replace_path.startswith(LABEL_PREFIX):
            raise HTTPException(status_code=400, detail="Invalid label path")
        existing = await db.files.find_one({"storage_path": replace_path, "is_deleted": False}, {"_id": 0})
        if not existing:
            raise HTTPException(status_code=404, detail="Label to replace not found")
        path, filename = replace_path, existing["original_filename"]
    else:
        filename = _safe_label_filename(file.filename)
        path = f"{LABEL_PREFIX}{filename}"
    try:
        result = await asyncio.to_thread(put_object, path, data, "application/pdf")
    except Exception as e:
        logger.error(f"Label upload failed: {e}")
        raise HTTPException(status_code=502, detail="Upload failed")
    replaced = bool(await db.files.find_one({"storage_path": path}))
    now = datetime.now(timezone.utc).isoformat()
    await db.files.update_one(
        {"storage_path": path},
        {"$set": {"original_filename": filename, "content_type": "application/pdf",
                  "size": result.get("size", len(data)), "is_deleted": False, "updated_at": now},
         "$setOnInsert": {"id": str(uuid.uuid4()), "created_at": now}},
        upsert=True)
    return {"name": filename, "url_path": f"/api/files/{path}", "replaced": replaced}


# ---------- Seed ----------
VIAL_IMAGES = [
    "https://images.unsplash.com/photo-1618015359860-99eb20ee6794?crop=entropy&cs=srgb&fm=jpg&ixid=M3w4NTYxODF8MHwxfHNlYXJjaHwzfHxtZWRpY2luZSUyMHZpYWwlMjB3aGl0ZSUyMGJhY2tncm91bmR8ZW58MHx8fHwxNzgyOTQwMjI4fDA&ixlib=rb-4.1.0&q=85",
    "https://images.unsplash.com/photo-1544991875-5dc1b05f607d?crop=entropy&cs=srgb&fm=jpg&ixid=M3w4NTYxODF8MHwxfHNlYXJjaHwyfHxtZWRpY2luZSUyMHZpYWwlMjB3aGl0ZSUyMGJhY2tncm91bmR8ZW58MHx8fHwxNzgyOTQwMjI4fDA&ixlib=rb-4.1.0&q=85",
]

SEED_PRODUCTS = [
    # Weight Loss
    ("Retatrutide", "Weight Loss", "10mg", 80.00, "A triple receptor agonist (GLP-1 / GIP / glucagon) studied for advanced metabolic regulation, appetite signaling, and fat metabolism research."),
    ("Retatrutide", "Weight Loss", "20mg", 120.00, "Higher-strength triple receptor agonist (GLP-1 / GIP / glucagon) for extended metabolic and weight regulation research protocols."),
    ("Tirzepatide", "Weight Loss", "10mg", 65.00, "A dual GIP / GLP-1 receptor agonist under extensive research for metabolic regulation and body-weight pathways."),
    ("AOD", "Weight Loss", "5mg", 75.00, "AOD-9604, a modified fragment of hGH, researched for its role in lipolysis and fat metabolism without affecting blood sugar."),
    ("AOD", "Weight Loss", "10mg", 120.00, "Higher-strength AOD-9604 fragment for extended lipolysis and fat-metabolism research."),
    ("Tesamorelin", "Weight Loss", "10mg", 85.00, "A stabilized GHRH analog studied for visceral fat reduction and growth hormone axis research."),
    # Recovery & Healing
    ("MOTS-c", "Recovery & Healing", "10mg", 50.00, "A mitochondrial-derived peptide researched for metabolic homeostasis, exercise capacity, and cellular energy regulation."),
    ("MOTS-c", "Recovery & Healing", "20mg", 75.00, "Mid-strength mitochondrial-derived peptide for extended metabolic and cellular-energy research."),
    ("MOTS-c", "Recovery & Healing", "40mg", 120.00, "High-strength mitochondrial-derived peptide for extended metabolic and endurance research protocols."),
    ("BPC-157", "Recovery & Healing", "10mg", 70.00, "Body Protection Compound-157, a synthetic pentadecapeptide studied for tissue repair, tendon healing, and gut-lining support."),
    ("TB-500", "Recovery & Healing", "10mg", 80.00, "Thymosin Beta-4 fragment researched for cell migration, wound repair, and flexibility in preclinical models."),
    ("Wolverine (BPC-157 + TB-500)", "Recovery & Healing", "10mg + 10mg", 100.00, "A synergistic recovery blend of BPC-157 and TB-500 studied together for accelerated tissue repair and healing research."),
    ("KPV", "Recovery & Healing", "10mg", 50.00, "A tripeptide fragment of alpha-MSH researched for its anti-inflammatory and gut-healing properties."),
    # Growth Hormone
    ("Ipamorelin", "Growth Hormone", "10mg", 70.00, "A selective growth hormone secretagogue researched for clean GH release without cortisol elevation."),
    ("Sermorelin", "Growth Hormone", "10mg", 70.00, "A GHRH analog studied for stimulating natural growth hormone production and pulsatile release."),
    ("CJC-1295 (No DAC) + Ipamorelin", "Growth Hormone", "5mg + 5mg", 90.00, "A GHRH analog and GH secretagogue blend researched together for amplified, synergistic growth hormone release."),
    ("IGF-1 LR3", "Growth Hormone", "1mg", 90.00, "Long R3 Insulin-like Growth Factor-1 researched for cellular growth, proliferation, and muscle-tissue pathways."),
    ("HGH", "Growth Hormone", "10IU", 60.00, "Recombinant human growth hormone studied for cellular growth, recovery, and metabolic research applications."),
    # Skin & Anti-Aging
    ("GHK-Cu", "Skin & Anti-Aging", "50mg", 50.00, "Copper peptide complex studied for skin remodeling, collagen synthesis, and hair-follicle research applications."),
    ("GHK-Cu", "Skin & Anti-Aging", "100mg", 80.00, "High-strength copper peptide complex for extended skin remodeling and collagen-synthesis research."),
    ("GLOW", "Skin & Anti-Aging", "70mg", 90.00, "A skin and recovery blend (GHK-Cu, BPC-157, TB-500) researched together for regeneration and anti-aging pathways."),
    ("KLOW", "Skin & Anti-Aging", "80mg", 100.00, "An advanced blend (GHK-Cu, BPC-157, TB-500, KPV) studied for combined healing, skin, and anti-inflammatory research."),
    ("Glutathione", "Skin & Anti-Aging", "1500mg", 90.00, "A master antioxidant tripeptide researched for oxidative-stress reduction, detoxification, and skin-brightening pathways."),
    ("Melanotan I", "Skin & Anti-Aging", "10mg", 50.00, "A melanocortin analog researched for melanogenesis and skin-pigmentation pathways with a longer safety profile."),
    ("Melanotan II", "Skin & Anti-Aging", "10mg", 50.00, "A synthetic melanocortin analog studied for melanogenesis and pigmentation pathways in dermatological research."),
    # Cognitive & Energy
    ("NAD+", "Cognitive & Energy", "500mg", 70.00, "Nicotinamide Adenine Dinucleotide researched for cellular energy production, mitochondrial function, and longevity pathways."),
    ("NAD+", "Cognitive & Energy", "1000mg", 110.00, "High-strength NAD+ for extended cellular-energy, mitochondrial, and longevity research protocols."),
    ("5-Amino-1MQ", "Cognitive & Energy", "10mg", 50.00, "A small-molecule NNMT inhibitor researched for metabolic regulation, energy expenditure, and cellular NAD+ pathways."),
    ("Selank", "Cognitive & Energy", "10mg", 55.00, "A synthetic anxiolytic peptide researched for stress modulation, cognition, and immune-regulation pathways."),
    ("Semax", "Cognitive & Energy", "10mg", 50.00, "A nootropic peptide studied for neuroprotection, cognitive enhancement, and BDNF-related pathways."),
    ("DSIP", "Cognitive & Energy", "10mg", 60.00, "Delta Sleep-Inducing Peptide researched for sleep regulation, stress response, and neuroendocrine pathways."),
    # Hormone & Libido
    ("Kisspeptin", "Hormone & Libido", "10mg", 55.00, "A neuropeptide researched for its role in reproductive-hormone signaling and the HPG axis."),
    ("PT-141 (Bremelanotide)", "Hormone & Libido", "10mg", 50.00, "A melanocortin receptor agonist researched for central-nervous-system libido and arousal pathways."),
    ("HCG", "Hormone & Libido", "5000IU", 50.00, "Human Chorionic Gonadotropin researched for reproductive-hormone signaling and endocrine-axis studies."),
    # Supplies
    ("Bacteriostatic Water", "Supplies", "3mL", 6.00, "Sterile bacteriostatic water (0.9% benzyl alcohol) for reconstituting lyophilized research peptides."),
    ("Bacteriostatic Water", "Supplies", "10mL", 8.00, "Sterile bacteriostatic water (0.9% benzyl alcohol) for reconstituting lyophilized research peptides."),
    ("Bacteriostatic Water", "Supplies", "30mL", 12.00, "Sterile bacteriostatic water (0.9% benzyl alcohol) for reconstituting lyophilized research peptides."),
]

DEFAULT_SETTINGS = {
    "key": "store_settings",
    "etransfer_email": "payments@eternalbiolabs.com",
    "etransfer_name": "Eternal Biolabs",
    "instructions": "Send an Interac e-Transfer for the EXACT order total from the same email address used on your account. Include your order number in the transfer message. Orders are verified and shipped within 24 hours of payment receipt.",
    "volume_discounts": [
        {"min_qty": 3, "percent": 5.0},
        {"min_qty": 5, "percent": 8.0},
        {"min_qty": 10, "percent": 12.0},
        {"min_qty": 15, "percent": 15.0},
    ],
    "free_shipping_threshold": 300.0,
    "shipping_fee": 20.0,
    "etransfer_steps": list(DEFAULT_ETRANSFER_STEPS),
    "ship_from": "",
    "bundles_visible": False,
    "rewards_enabled": True,
    "rewards_earn_rate": 1.0,
    "rewards_redeem_rate": 100.0,
    "card_payments_enabled": False,
    "card_fee_percent": 2.9,
    "card_fee_fixed": 0.30,
    "low_stock_threshold": 5,
}

BEST_SELLERS = {
    ("Retatrutide", "10mg"), ("Tirzepatide", "10mg"), ("KLOW", "80mg"),
    ("Wolverine (BPC-157 + TB-500)", "10mg + 10mg"), ("BPC-157", "10mg"),
    ("GHK-Cu", "50mg"), ("MOTS-c", "10mg"), ("NAD+", "500mg"), ("Glutathione", "1500mg"),
}

# ---------- Support chat (AI contact bot) ----------
class SupportChatIn(BaseModel):
    session_id: str
    message: str
    email: Optional[str] = None

class SupportStatusIn(BaseModel):
    status: str

_support_rate: dict = {}
SUPPORT_RATE_MAX = 15
SUPPORT_RATE_WINDOW = 600  # seconds


def _support_rate_ok(key: str) -> bool:
    now = _time.time()
    stamps = [t for t in _support_rate.get(key, []) if now - t < SUPPORT_RATE_WINDOW]
    if len(stamps) >= SUPPORT_RATE_MAX:
        _support_rate[key] = stamps
        return False
    stamps.append(now)
    _support_rate[key] = stamps
    return True


async def _support_bot_system_message(user: Optional[User] = None) -> str:
    sdoc = await db.settings.find_one({"key": "store_settings"}, {"_id": 0}) or {}
    ship_fee = float(sdoc.get("shipping_fee", 20.0))
    free_ship = float(sdoc.get("free_shipping_threshold", 300.0))
    earn = float(sdoc.get("rewards_earn_rate", 1.0))
    redeem = float(sdoc.get("rewards_redeem_rate", 100.0))
    if user:
        docs = await db.orders.find(
            {"user_id": user.user_id},
            {"_id": 0, "order_number": 1, "status": 1, "total": 1, "created_at": 1, "tracking_number": 1},
        ).sort("created_at", -1).to_list(5)
        if docs:
            lines = []
            for o in docs:
                placed = (o.get("created_at") or "")[:10]
                tracking = o.get("tracking_number") or "not yet assigned"
                lines.append(f"- Order {o['order_number']}: status {o.get('status')}, total ${float(o.get('total', 0)):.2f}, "
                             f"placed {placed}, tracking: {tracking}")
            order_context = (
                f"\nTHIS CUSTOMER IS SIGNED IN as {user.email}. Their most recent orders (newest first):\n"
                + "\n".join(lines)
                + "\nYou MAY share these order details (status, tracking, totals) with them when asked.\n"
            )
        else:
            order_context = f"\nTHIS CUSTOMER IS SIGNED IN as {user.email} and has not placed any orders yet.\n"
    else:
        order_context = ("\nThis visitor is NOT signed in. If they ask about a specific order's status or tracking, "
                         "ask them to sign in (My Orders shows everything) or leave their email so the team can look it up.\n")
    return (
        "You are the friendly support assistant for Eternal Biolabs (eternalbiolabs.ca), a Canadian online store "
        "selling research peptides for laboratory research use only.\n"
        "STORE FACTS:\n"
        "- Payment: Interac e-Transfer at checkout. Orders stay 'pending' until the transfer is matched, then they are verified and shipped.\n"
        f"- Shipping: ${ship_fee:.2f} flat across Canada, FREE on orders over ${free_ship:.2f}.\n"
        f"- Rewards: earn {earn:g} point(s) per $1 spent; {redeem:g} points = $1 off at checkout (requires an account).\n"
        "- Volume discounts apply automatically when buying multiples of the same product; the Bundles page has curated stacks at extra savings.\n"
        "- Third-party lab results are on the Lab Results page; a reconstitution calculator is on the Calculator page.\n"
        "- Customers can track orders under My Orders after signing in (email/password or Google — same email is the same account).\n"
        + order_context +
        "RULES:\n"
        "- Be concise (2-4 sentences), warm and professional.\n"
        "- NEVER give medical, dosing, or usage advice — all products are for laboratory research use only; politely decline such questions.\n"
        "- Transcript lines marked 'Support team (human)' are from real Eternal Biolabs staff — treat them as authoritative.\n"
        "- For order-specific issues, refunds, or anything needing a human: ask for their email if they haven't left one, gather a short description, and reassure them that the Eternal Biolabs team reads every conversation and will follow up by email.\n"
        "- Do not invent policies, prices, or stock information you don't have."
    )


async def _notify_admins_new_chat(who: str, preview: str) -> None:
    admins = await db.users.find({"is_admin": True, "is_blocked": {"$ne": True}}, {"_id": 0, "email": 1}).to_list(50)
    recipients = [a["email"] for a in admins if a.get("email")]
    if not recipients:
        return
    base_url = (os.environ.get("CORS_ORIGINS", "").split(",")[0] or "").strip().rstrip("/")
    send_new_chat_email(who, preview, recipients, base_url)


def _support_transcript(messages: list, limit: int = 12) -> str:
    labels = {"user": "Customer", "admin": "Support team (human)"}
    lines = []
    for m in messages[-limit:]:
        who = labels.get(m.get("role"), "Assistant")
        lines.append(f"{who}: {m.get('text', '')}")
    return "\n".join(lines)


@api_router.post("/support/chat")
async def support_chat(body: SupportChatIn, request: Request, user: Optional[User] = Depends(get_optional_user)):
    session_id = body.session_id.strip()[:64]
    message = body.message.strip()[:2000]
    if not session_id or not message:
        raise HTTPException(status_code=400, detail="Message is required")
    if not _support_rate_ok(f"{_client_ip(request)}:{session_id}"):
        raise HTTPException(status_code=429, detail="Too many messages — please wait a few minutes.")
    now = datetime.now(timezone.utc).isoformat()
    convo = await db.support_chats.find_one({"session_id": session_id}, {"_id": 0})
    if not convo:
        convo = {"session_id": session_id,
                 "user_id": user.user_id if user else None,
                 "email": ((body.email or "").strip().lower() or (user.email if user else None)),
                 "name": user.name if user else None,
                 "messages": [], "status": "open", "created_at": now, "updated_at": now}
        await db.support_chats.insert_one(dict(convo))
        asyncio.create_task(_notify_admins_new_chat(convo.get("name") or convo.get("email") or "an anonymous visitor", message))
    else:
        sets = {}
        if body.email and body.email.strip():
            sets["email"] = body.email.strip().lower()
        if user and not convo.get("user_id"):
            sets["user_id"] = user.user_id
            sets["name"] = convo.get("name") or user.name
            if not convo.get("email") and not sets.get("email"):
                sets["email"] = user.email
        if sets:
            await db.support_chats.update_one({"session_id": session_id}, {"$set": sets})
    history = convo.get("messages", [])
    await db.support_chats.update_one(
        {"session_id": session_id},
        {"$push": {"messages": {"role": "user", "text": message, "at": now}},
         "$set": {"updated_at": now, "status": "open"}})

    from emergentintegrations.llm.chat import LlmChat, UserMessage, TextDelta, StreamDone
    chat = LlmChat(
        api_key=os.environ.get("EMERGENT_LLM_KEY", ""),
        session_id=f"support-{session_id}-{uuid.uuid4().hex[:6]}",
        system_message=await _support_bot_system_message(user),
    ).with_model("openai", "gpt-5.4-mini")
    prompt = message if not history else (
        f"Conversation so far:\n{_support_transcript(history)}\n\nCustomer's new message: {message}")

    async def gen():
        reply = ""
        try:
            async for ev in chat.stream_message(UserMessage(text=prompt)):
                if isinstance(ev, TextDelta):
                    reply += ev.content
                    yield ev.content
                elif isinstance(ev, StreamDone):
                    break
        except Exception as e:
            logger.error(f"Support chat LLM error: {e}")
            if not reply:
                reply = ("Sorry — I'm having trouble responding right now. Leave your email and message here "
                         "and the team will follow up with you directly.")
                yield reply
        await db.support_chats.update_one(
            {"session_id": session_id},
            {"$push": {"messages": {"role": "assistant", "text": reply, "at": datetime.now(timezone.utc).isoformat()}},
             "$set": {"updated_at": datetime.now(timezone.utc).isoformat()}})

    return StreamingResponse(gen(), media_type="text/plain",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@api_router.get("/support/chat/{session_id}")
async def get_support_chat(session_id: str) -> dict:
    convo = await db.support_chats.find_one({"session_id": session_id}, {"_id": 0})
    return {"messages": (convo or {}).get("messages", []), "email": (convo or {}).get("email")}


@api_router.get("/admin/support/chats")
async def admin_list_support_chats(status: Optional[str] = None, admin: User = Depends(require_admin)) -> list:
    q = {"status": status} if status in ("open", "resolved") else {}
    docs = await db.support_chats.find(q, {"_id": 0}).sort("updated_at", -1).to_list(200)
    out = []
    for d in docs:
        msgs = d.get("messages", [])
        out.append({"session_id": d["session_id"], "email": d.get("email"), "name": d.get("name"),
                    "user_id": d.get("user_id"), "status": d.get("status", "open"),
                    "message_count": len(msgs),
                    "last_message": (msgs[-1]["text"][:140] if msgs else ""),
                    "last_role": (msgs[-1]["role"] if msgs else ""),
                    "created_at": d.get("created_at"), "updated_at": d.get("updated_at", d.get("created_at"))})
    return out


@api_router.get("/admin/support/chats/open-count")
async def admin_support_open_count(admin: User = Depends(require_admin)) -> dict:
    return {"count": await db.support_chats.count_documents({"status": "open"})}


class SupportReplyIn(BaseModel):
    text: str


@api_router.post("/admin/support/chats/{session_id}/reply")
async def admin_reply_support_chat(session_id: str, body: SupportReplyIn, admin: User = Depends(require_admin)) -> dict:
    text = body.text.strip()[:2000]
    if not text:
        raise HTTPException(status_code=400, detail="Reply text is required")
    doc = await db.support_chats.find_one({"session_id": session_id}, {"_id": 0, "email": 1})
    if doc is None:
        raise HTTPException(status_code=404, detail="Conversation not found")
    now = datetime.now(timezone.utc).isoformat()
    msg = {"role": "admin", "text": text, "at": now, "admin_name": admin.name or admin.email}
    await db.support_chats.update_one(
        {"session_id": session_id},
        {"$push": {"messages": msg}, "$set": {"updated_at": now, "status": "open"}})
    await log_admin_action(admin, "Replied to conversation", doc.get("email") or session_id, text[:80])
    return msg


@api_router.get("/admin/support/chats/{session_id}")
async def admin_get_support_chat(session_id: str, admin: User = Depends(require_admin)) -> dict:
    doc = await db.support_chats.find_one({"session_id": session_id}, {"_id": 0})
    if not doc:
        raise HTTPException(status_code=404, detail="Conversation not found")
    return doc


@api_router.put("/admin/support/chats/{session_id}/status")
async def admin_set_support_chat_status(session_id: str, body: SupportStatusIn, admin: User = Depends(require_admin)) -> dict:
    if body.status not in ("open", "resolved"):
        raise HTTPException(status_code=400, detail="Status must be 'open' or 'resolved'")
    doc = await db.support_chats.find_one({"session_id": session_id}, {"_id": 0})
    if not doc:
        raise HTTPException(status_code=404, detail="Conversation not found")
    await db.support_chats.update_one({"session_id": session_id},
                                      {"$set": {"status": body.status, "updated_at": datetime.now(timezone.utc).isoformat()}})
    await log_admin_action(admin, "Resolved conversation" if body.status == "resolved" else "Reopened conversation",
                           doc.get("email") or session_id)
    return {"session_id": session_id, "status": body.status}


@api_router.delete("/admin/support/chats/{session_id}")
async def admin_delete_support_chat(session_id: str, admin: User = Depends(require_admin)) -> dict:
    doc = await db.support_chats.find_one({"session_id": session_id}, {"_id": 0})
    if not doc:
        raise HTTPException(status_code=404, detail="Conversation not found")
    await db.support_chats.delete_one({"session_id": session_id})
    await log_admin_action(admin, "Deleted conversation", doc.get("email") or session_id)
    return {"deleted": True}


# ---------- Admin order notes (private, never shown to customers) ----------
class OrderNoteIn(BaseModel):
    text: str


@api_router.get("/admin/orders/notes-summary")
async def order_notes_summary(admin: User = Depends(require_admin)) -> dict:
    docs = await db.orders.find({"admin_notes.0": {"$exists": True}}, {"_id": 0, "id": 1, "admin_notes": 1}).to_list(2000)
    return {d["id"]: len(d.get("admin_notes", [])) for d in docs}


@api_router.get("/admin/orders/{order_id}/notes")
async def list_order_notes(order_id: str, admin: User = Depends(require_admin)) -> list:
    doc = await db.orders.find_one({"id": order_id}, {"_id": 0, "admin_notes": 1})
    if doc is None:
        raise HTTPException(status_code=404, detail="Order not found")
    return doc.get("admin_notes", [])


@api_router.post("/admin/orders/{order_id}/notes")
async def add_order_note(order_id: str, body: OrderNoteIn, admin: User = Depends(require_admin)) -> dict:
    text = body.text.strip()[:1000]
    if not text:
        raise HTTPException(status_code=400, detail="Note text is required")
    existing = await db.orders.find_one({"id": order_id}, {"_id": 0, "order_number": 1})
    if not existing:
        raise HTTPException(status_code=404, detail="Order not found")
    note = {"id": str(uuid.uuid4()), "text": text, "admin_email": admin.email,
            "admin_name": admin.name or admin.email, "created_at": datetime.now(timezone.utc).isoformat()}
    await db.orders.update_one({"id": order_id}, {"$push": {"admin_notes": note}})
    await log_admin_action(admin, "Added order note", existing.get("order_number", order_id), text[:80])
    return note


@api_router.delete("/admin/orders/{order_id}/notes/{note_id}")
async def delete_order_note(order_id: str, note_id: str, admin: User = Depends(require_admin)) -> dict:
    existing = await db.orders.find_one({"id": order_id}, {"_id": 0, "order_number": 1})
    if not existing:
        raise HTTPException(status_code=404, detail="Order not found")
    result = await db.orders.update_one({"id": order_id}, {"$pull": {"admin_notes": {"id": note_id}}})
    if result.modified_count == 0:
        raise HTTPException(status_code=404, detail="Note not found")
    await log_admin_action(admin, "Removed order note", existing.get("order_number", order_id))
    return {"deleted": True}


# ---------- Review reminders ----------
REVIEW_REMINDER_DELAY_DAYS = 7


async def _review_reminder_pass(base_url: str) -> int:
    """Send one-time review invites for orders completed (delivered) 7+ days ago."""
    cutoff = (datetime.now(timezone.utc) - timedelta(days=REVIEW_REMINDER_DELAY_DAYS)).isoformat()
    docs = await db.orders.find(
        {"status": "completed", "completed_at": {"$lte": cutoff}, "review_reminder_sent_at": None},
        {"_id": 0}).to_list(50)
    sent = 0
    for doc in docs:
        res = await db.orders.update_one(
            {"id": doc["id"], "review_reminder_sent_at": None},
            {"$set": {"review_reminder_sent_at": datetime.now(timezone.utc).isoformat()}})
        if res.modified_count:
            send_review_reminder_email(doc, base_url)
            sent += 1
    return sent


async def _review_reminder_loop() -> None:
    base_url = (os.environ.get("CORS_ORIGINS", "").split(",")[0] or "").strip().rstrip("/")
    while True:
        try:
            n = await _review_reminder_pass(base_url)
            if n:
                logger.info(f"Sent {n} review reminder(s)")
        except Exception as e:
            logger.error(f"Review reminder loop error: {e}")
        await asyncio.sleep(3600)


@app.on_event("startup")
async def seed_data() -> None:
    try:
        init_storage()
        logger.info("Storage initialized")
    except Exception as e:
        logger.error(f"Storage init failed: {e}")
    try:
        await db.users.create_index("email", unique=True)
        await db.login_attempts.create_index("identifier")
        await db.payment_transactions.create_index("session_id")
        await db.admin_logs.create_index([("created_at", -1)])
        await db.carts.create_index("user_id")
    except Exception as e:
        logger.error(f"Index creation failed: {e}")
    asyncio.create_task(_review_reminder_loop())
    if await db.products.count_documents({}) == 0:
        docs = []
        for i, (name, cat, dosage, price, desc) in enumerate(SEED_PRODUCTS):
            docs.append(Product(name=name, category=cat, dosage=dosage, price=price,
                                image_url=VIAL_IMAGES[i % len(VIAL_IMAGES)], description=desc,
                                stock_quantity=25, in_stock=True,
                                featured=(name, dosage) in BEST_SELLERS).model_dump())
        await db.products.insert_many(docs)
    if not await db.settings.find_one({"key": "store_settings"}):
        await db.settings.insert_one(dict(DEFAULT_SETTINGS))


app.include_router(api_router)

@app.middleware("http")
async def security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
    response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
    return response

app.add_middleware(
    CORSMiddleware,
    allow_credentials=True,
    allow_origins=[o.strip() for o in os.environ.get('CORS_ORIGINS', '').split(',') if o.strip()],
    allow_methods=["*"],
    allow_headers=["*"],
)

@app.on_event("shutdown")
async def shutdown_db_client() -> None:
    client.close()
