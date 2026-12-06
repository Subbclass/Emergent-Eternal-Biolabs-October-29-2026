import os
import re
import json
import uuid
import base64
import asyncio
import time as _time
from collections import defaultdict, deque
from datetime import datetime, timezone, timedelta
from typing import List, Optional
from fastapi import APIRouter, BackgroundTasks, HTTPException, Request, Depends, UploadFile, File
import httpx
import stripe
from pymongo.errors import DuplicateKeyError

from core import db, logger
from storage import MAX_UPLOAD_BYTES
from deps import get_current_user, require_admin, require_super_admin, log_admin_action, base_url_from, rewards_config, public_base_url, notification_recipients, client_ip, require_cron_secret
from models import (User, Order, OrderCreate, OrderItem, OrderItemIn, ShippingAddress,
                    StatusUpdate, TrackingUpdate, BulkDeleteOrders, PaymentCheckoutIn,
                    CartSyncIn, OrderNoteIn, CouponApplied)
from routes.store import (get_active_coupon, coupon_discount_for, coupon_eligible_total, claim_coupon_use, check_coupon_user_limit,
                          _bundle_view, release_coupon_use, reclaim_coupon_use)
from routes.catalog import notify_stock_alerts, pending_reservations, available_of
import mintage
from emails import (send_order_email, send_low_stock_email, send_review_reminder_email,
                    send_referral_reward_email, send_new_order_alert_email)

router = APIRouter()

stripe.api_key = os.environ.get("STRIPE_SECRET_KEY") or "sk_test_emergent"
STRIPE_WEBHOOK_SECRET = os.environ.get("STRIPE_WEBHOOK_SECRET", "")

# ---------- Anti-bot protection ----------
TURNSTILE_SECRET_KEY = os.environ.get("TURNSTILE_SECRET_KEY", "").strip()
if not TURNSTILE_SECRET_KEY:
    logger.warning("TURNSTILE_SECRET_KEY is blank — checkout CAPTCHA is DISABLED (orders rely on throttle only)")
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
        return True  # not configured yet -> skip (still protected by rate limit/min-time/cooldown)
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


class OrderRejected(HTTPException):
    """Anti-bot guard failure; `reason` is recorded to db.order_rejections for the admin log."""
    def __init__(self, reason: str, status_code: int, detail: str) -> None:
        super().__init__(status_code=status_code, detail=detail)
        self.reason = reason


REJECTION_REASONS = {
    "too_fast": f"Submitted in under {ORDER_MIN_SECONDS}s",
    "rate_limited": f"More than {ORDER_RATE_LIMIT} attempts in {ORDER_RATE_WINDOW}s",
    "cooldown": f"Another order placed under {ORDER_COOLDOWN_SECONDS}s earlier",
    "captcha_failed": "Cloudflare security check failed",
}


def _check_bot_signals(body: OrderCreate) -> None:
    if not body.items:
        raise HTTPException(status_code=400, detail="Cart is empty")
    if isinstance(body.elapsed_ms, int) and body.elapsed_ms < ORDER_MIN_SECONDS * 1000:
        raise OrderRejected("too_fast", 400, "Please take a moment to review your order and try again.")


def _check_order_throttle(user: User) -> None:
    if _rate_limited(user.user_id):
        raise OrderRejected("rate_limited", 429, "Too many attempts. Please wait a minute and try again.")
    last = _last_order_at.get(user.user_id)
    if last and _time.time() - last < ORDER_COOLDOWN_SECONDS:
        wait = int(ORDER_COOLDOWN_SECONDS - (_time.time() - last))
        raise OrderRejected("cooldown", 429, f"Please wait {wait}s before placing another order.")


REJECTION_LOG_CAP_PER_HOUR = 20   # per user; stops a single account flooding the admin log
REJECTION_LOG_TTL_DAYS = 90


async def _record_rejection(reason: str, body: OrderCreate, user: User, remote_ip: Optional[str]) -> None:
    now = datetime.now(timezone.utc)
    recent = await db.order_rejections.count_documents(
        {"user_id": user.user_id, "ts": {"$gte": now - timedelta(hours=1)}})
    if recent >= REJECTION_LOG_CAP_PER_HOUR:
        return
    await db.order_rejections.insert_one({
        "id": str(uuid.uuid4()), "reason": reason, "user_id": user.user_id,
        "email": user.email, "name": user.name or "", "ip": remote_ip or "",
        "elapsed_ms": body.elapsed_ms, "items": sum(max(1, i.quantity) for i in body.items),
        "had_token": bool(body.turnstile_token),
        "created_at": now.isoformat(), "ts": now,
    })


async def enforce_order_guards(body: OrderCreate, request: Request, user: User) -> None:
    """Anti-bot / abuse checks: rate limit, cooldown, min-time, Turnstile. Rejections are logged for admins."""
    remote_ip = client_ip(request)
    try:
        _check_order_throttle(user)  # first, so every attempt (incl. too_fast spam) counts toward the limit
        _check_bot_signals(body)
        if not await verify_turnstile(body.turnstile_token, remote_ip):
            raise OrderRejected("captcha_failed", 400, "Human verification didn't go through. Please refresh the page and try again.")
    except OrderRejected as e:
        await _record_rejection(e.reason, body, user, remote_ip)
        raise


@router.get("/admin/order-rejections")
async def list_order_rejections(limit: int = 50, admin: User = Depends(require_admin)) -> dict:
    now = datetime.now(timezone.utc)
    since_7d = (now - timedelta(days=7)).isoformat()
    since_30d = (now - timedelta(days=30)).isoformat()
    by_reason = dict.fromkeys(REJECTION_REASONS, 0)
    customers_7d = set()
    async for r in db.order_rejections.find({"created_at": {"$gte": since_7d}}, {"_id": 0, "reason": 1, "user_id": 1}):
        by_reason[r["reason"]] = by_reason.get(r["reason"], 0) + 1
        customers_7d.add(r["user_id"])
    total_30d = await db.order_rejections.count_documents({"created_at": {"$gte": since_30d}})
    recent = await db.order_rejections.find({}, {"_id": 0}).sort("created_at", -1).to_list(max(1, min(limit, 200)))
    return {
        "summary": {"total_7d": sum(by_reason.values()), "total_30d": total_30d,
                    "unique_customers_7d": len(customers_7d), "by_reason_7d": by_reason},
        "reasons": REJECTION_REASONS,
        "recent": recent,
    }


def tier_percent(tiers: list, qty: int) -> float:
    applicable = [t for t in tiers if qty >= t["min_qty"]]
    if not applicable:
        return 0.0
    return float(max(applicable, key=lambda t: t["min_qty"])["percent"])


def _label(doc: dict) -> str:
    return f"{doc['name']} {doc.get('dosage') or ''}".strip()


def _require_available(label: str, wanted: int, available: int) -> None:
    """Hard stock cap: never accept more units than are in stock minus what unpaid orders already hold."""
    if available <= 0:
        raise HTTPException(status_code=400, detail=f"{label} is sold out — please remove it from your cart")
    if wanted > available:
        raise HTTPException(status_code=400, detail=f"Only {available} of {label} available — please reduce the quantity to {available}")


def _require_bundle_available(bdoc: dict, view: dict, wanted: int) -> None:
    if not view["available"]:
        raise HTTPException(status_code=400, detail=f"{bdoc['name']} is currently unavailable — one of its vials is sold out")
    if wanted > view["available_quantity"]:
        raise HTTPException(status_code=400, detail=f"Only {view['available_quantity']} of the {bdoc['name']} can be ordered right now — please reduce the quantity")


async def build_order_items(items_in: List[OrderItemIn]) -> tuple[List[OrderItem], float, float]:
    """Per-product volume discounts: product's own tiers, falling back to the global default tiers.
    Quantities are capped at what is actually available (stock minus units held by unpaid orders)."""
    sdoc = await db.settings.find_one({"key": "store_settings"}, {"_id": 0, "volume_discounts": 1}) or {}
    default_tiers = sdoc.get("volume_discounts") or []
    held = await pending_reservations()
    items, subtotal, discount_total = [], 0.0, 0.0
    for it in items_in:
        qty = max(1, it.quantity)
        if it.product_id.startswith("bundle:"):
            bdoc = await db.bundles.find_one({"id": it.product_id[7:], "is_active": True}, {"_id": 0})
            if not bdoc:
                raise HTTPException(status_code=400, detail="One of the bundles in your cart is no longer available")
            view = await _bundle_view(bdoc, held)
            _require_bundle_available(bdoc, view, qty)
            items.append(OrderItem(product_id=it.product_id, name=bdoc["name"], dosage="Bundle",
                                   price=view["bundle_price"], quantity=qty, discount_percent=0.0))
            subtotal += view["bundle_price"] * qty
            continue
        doc = await db.products.find_one({"id": it.product_id}, {"_id": 0})
        if not doc:
            raise HTTPException(status_code=400, detail=f"Product {it.product_id} not found")
        _require_available(_label(doc), qty, available_of(doc, held) if doc.get("in_stock") else 0)
        tiers = doc.get("volume_tiers") or default_tiers
        pct = tier_percent(tiers, qty)
        line_total = doc["price"] * qty
        discount_total += round(line_total * pct / 100, 2)
        items.append(OrderItem(product_id=doc["id"], name=doc["name"], dosage=doc.get("dosage", ""),
                               price=doc["price"], quantity=qty, discount_percent=pct))
        subtotal += line_total
    return items, round(subtotal, 2), round(discount_total, 2)


SHIPPING_METHODS = ("standard", "express")
SHIPPING_MODES = ("automatic", "manual")


def shipping_fee_for(sdoc: dict, method: str, merch_total: float, units: int) -> float:
    """Manual: the configured price, always charged. Automatic: rate table by unit count
    (flat fees when no tier matches), Standard free at/over the free-shipping threshold."""
    flat = float(sdoc.get("express_shipping_fee", 30.0)) if method == "express" else float(sdoc.get("shipping_fee", 20.0))
    if sdoc.get("shipping_mode", "automatic") == "manual":
        return flat
    tiers = [t for t in (sdoc.get("shipping_rate_table") or []) if units >= int(t.get("min_qty", 1))]
    fee = float(max(tiers, key=lambda t: t["min_qty"])[method]) if tiers else flat
    if method == "standard" and merch_total >= float(sdoc.get("free_shipping_threshold", 300.0)):
        return 0.0
    return fee


async def count_units(items: List[OrderItem]) -> int:
    """Physical units in the parcel — bundles count each component vial."""
    units = 0
    for it in items:
        if it.product_id.startswith("bundle:"):
            bdoc = await db.bundles.find_one({"id": it.product_id[7:]}, {"_id": 0, "components": 1}) or {}
            per_bundle = sum(int(c.get("quantity", 1)) for c in bdoc.get("components", []))
            units += it.quantity * max(1, per_bundle)
        else:
            units += it.quantity
    return units


async def shipping_for(merch_total: float, method: str = "standard", units: int = 1) -> float:
    sdoc = await db.settings.find_one({"key": "store_settings"}, {"_id": 0}) or {}
    if method == "express" and not sdoc.get("express_shipping_enabled", True):
        raise HTTPException(status_code=400, detail="Express shipping is not available right now — please choose Standard")
    return shipping_fee_for(sdoc, method, merch_total, units)


async def card_fee_for(pre_fee_total: float) -> float:
    sdoc = await db.settings.find_one({"key": "store_settings"}, {"_id": 0}) or {}
    pct = float(sdoc.get("card_fee_percent", 2.9))
    fixed = float(sdoc.get("card_fee_fixed", 0.30))
    return round(pre_fee_total * pct / 100 + fixed, 2)


async def etransfer_discount_for(method: str, base: float) -> float:
    """Stackable e-Transfer incentive: a % off the post-coupon merchandise total (0 unless enabled)."""
    if method != "etransfer" or base <= 0:
        return 0.0
    sdoc = await db.settings.find_one({"key": "store_settings"},
                                      {"_id": 0, "etransfer_discount_enabled": 1, "etransfer_discount_percent": 1}) or {}
    if not sdoc.get("etransfer_discount_enabled"):
        return 0.0
    pct = float(sdoc.get("etransfer_discount_percent", 5.0))
    return round(min(base * pct / 100, base), 2) if pct > 0 else 0.0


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


def _normalize_coupon_codes(body: OrderCreate) -> list[str]:
    """Merge, trim, uppercase and dedupe submitted coupon codes (max 5)."""
    codes = list(body.coupon_codes or [])
    if body.coupon_code and body.coupon_code.strip():
        codes.append(body.coupon_code)
    unique: list[str] = []
    for raw in codes:
        code = (raw or "").strip().upper()
        if code and code not in unique:
            unique.append(code)
    if len(unique) > 5:
        raise HTTPException(status_code=400, detail="A maximum of 5 coupons can be used per order")
    return unique


async def _fetch_valid_coupons(codes: list[str], user_id: str) -> list[dict]:
    """Load each code as an active coupon and enforce per-user usage limits."""
    coupons = []
    for code in codes:
        c = await get_active_coupon(code)
        await check_coupon_user_limit(c, user_id)
        coupons.append(c)
    return coupons


def _require_single_primary(coupons: list[dict]) -> None:
    """At most one non-stackable coupon is allowed per order."""
    non_stack = [c for c in coupons if not c.get("stackable")]
    if len(non_stack) > 1:
        raise HTTPException(
            status_code=400,
            detail=f"{non_stack[1]['code']} can't be combined with {non_stack[0]['code']} — only one non-stackable coupon per order")


def _require_cart_coverage(coupons: list[dict], items: list) -> None:
    """Every code must apply to at least one line in the cart (per-coupon product toggles)."""
    for c in coupons:
        if coupon_eligible_total(c, items) <= 0:
            raise HTTPException(status_code=400, detail=f"{c['code']} doesn't apply to any item in your cart")


def _require_points_allowed(coupons: list[dict], redeem_points: bool) -> None:
    blocker = next((c for c in coupons if redeem_points and not c.get("allow_points", True)), None)
    if blocker:
        raise HTTPException(status_code=400, detail=f"{blocker['code']} can't be combined with reward points — remove the code or keep your points for next time")


async def _resolve_coupons(body: OrderCreate, user: User, items: list) -> list[dict]:
    """Validate every submitted coupon code. At most one non-stackable coupon allowed."""
    coupons = await _fetch_valid_coupons(_normalize_coupon_codes(body), user.user_id)
    _require_single_primary(coupons)
    _require_cart_coverage(coupons, items)
    _require_points_allowed(coupons, body.redeem_points)
    return coupons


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


async def _validate_payment_method(method: str) -> None:
    if method not in ("etransfer", *mintage.METHODS):
        raise HTTPException(status_code=400, detail="Invalid payment method")
    if method in mintage.METHODS:
        sdoc = await db.settings.find_one({"key": "store_settings"}, {"_id": 0}) or {}
        if not sdoc.get("card_payments_enabled", False):
            raise HTTPException(status_code=400, detail="Card payments are currently unavailable. Please pay by Interac e-Transfer.")


def _primary_vs_volume(items: List[OrderItem], subtotal: float, volume_discount: float,
                       coupons: list[dict]) -> tuple[Optional[dict], float, float]:
    """Bigger-wins rule: the one non-stackable coupon competes with the bulk/volume discount.
    Returns (primary_coupon_or_None, primary_discount, volume_discount_applied)."""
    primary = next((c for c in coupons if not c.get("stackable")), None)
    primary_discount = coupon_discount_for(primary, min(subtotal, coupon_eligible_total(primary, items))) if primary else 0.0
    if primary and primary_discount > volume_discount:
        for it in items:
            it.discount_percent = 0.0
        return primary, primary_discount, 0.0
    return None, 0.0, volume_discount


def _stack_coupons(primary: Optional[dict], primary_discount: float,
                   coupons: list[dict], merch_total: float, items: list) -> list[dict]:
    """Build the applied-coupon list: primary first, then each stackable on the remaining total
    (never more than the value of the lines that coupon covers)."""
    applied = [{"coupon": primary, "discount": primary_discount}] if primary else []
    running = round(merch_total - primary_discount, 2)
    for c in (c for c in coupons if c.get("stackable")):
        d = min(coupon_discount_for(c, min(running, coupon_eligible_total(c, items))), running)
        if d > 0:
            applied.append({"coupon": c, "discount": d})
            running = round(running - d, 2)
    return applied


async def _coupon_stage(body: OrderCreate, user: User, items: list, subtotal: float, volume_discount: float) -> tuple[list[dict], float, float]:
    """Returns (stacked coupons applied, primary/volume discount, total coupon discount)."""
    coupons = await _resolve_coupons(body, user, items)
    primary, primary_discount, discount_amount = _primary_vs_volume(items, subtotal, volume_discount, coupons)
    applied = _stack_coupons(primary, primary_discount, coupons, round(subtotal - discount_amount, 2), items)
    return applied, discount_amount, round(sum(a["discount"] for a in applied), 2)


async def _shipping_and_fees(body: OrderCreate, items: list, merch_total: float, net_after_rewards: float) -> dict:
    shipping = await shipping_for(merch_total, body.shipping_method, await count_units(items))
    protection_base = round(net_after_rewards + shipping, 2)
    package_protection = round(protection_base * 0.02, 2) if body.package_protection else 0.0
    pre_fee_total = round(protection_base + package_protection, 2)
    card_fee = await card_fee_for(pre_fee_total) if body.payment_method == "card" else 0.0
    return {"shipping": shipping, "package_protection": package_protection, "card_fee": card_fee,
            "total": round(pre_fee_total + card_fee, 2)}


async def _price_order(body: OrderCreate, user: User) -> dict:
    """Compute line items and every money component (discounts, coupons, rewards, shipping, fees)."""
    items, subtotal, volume_discount = await build_order_items(body.items)
    applied, discount_amount, coupon_discount = await _coupon_stage(body, user, items, subtotal, volume_discount)
    merch_total = round(subtotal - discount_amount, 2)
    after_coupon = round(merch_total - coupon_discount, 2)
    etransfer_discount = await etransfer_discount_for(body.payment_method, after_coupon)
    after_etransfer = round(after_coupon - etransfer_discount, 2)
    rewards_discount, points_used = await _resolve_rewards(user, body.redeem_points, after_etransfer)
    fees = await _shipping_and_fees(body, items, merch_total, round(after_etransfer - rewards_discount, 2))
    return {"items": items, "subtotal": subtotal, "discount_amount": discount_amount,
            "coupons": applied, "coupon_discount": coupon_discount, "etransfer_discount": etransfer_discount,
            "rewards_discount": rewards_discount, "points_used": points_used, **fees}


async def _validate_order_request(body: OrderCreate) -> ShippingAddress:
    if not body.research_ack:
        raise HTTPException(status_code=400, detail="Please confirm the research-use acknowledgment to place your order")
    await _validate_payment_method(body.payment_method)
    if body.shipping_method not in SHIPPING_METHODS:
        raise HTTPException(status_code=400, detail="Invalid shipping method")
    return validate_shipping_address(body.shipping_address)


def _build_order(body: OrderCreate, user: User, p: dict, shipping_address: ShippingAddress) -> Order:
    return Order(
        id=str(uuid.uuid4()),
        order_number=f"SP-{uuid.uuid4().hex[:6].upper()}",
        user_id=user.user_id, email=user.email, customer_name=user.name,
        items=p["items"], subtotal=p["subtotal"],
        discount_percent=0.0, discount_amount=p["discount_amount"],
        rewards_discount=p["rewards_discount"], rewards_points_used=p["points_used"],
        coupon_code=p["coupons"][0]["coupon"]["code"] if p["coupons"] else None,
        coupon_discount=p["coupon_discount"],
        coupons_applied=[CouponApplied(code=a["coupon"]["code"], discount=a["discount"]) for a in p["coupons"]],
        etransfer_discount=p["etransfer_discount"],
        package_protection=p["package_protection"], research_ack=True,
        shipping_fee=p["shipping"],
        shipping_method=body.shipping_method,
        payment_method=body.payment_method, card_fee=p["card_fee"],
        total=p["total"],
        status="awaiting_payment" if body.payment_method in mintage.METHODS else "pending",
        shipping_address=shipping_address,
        created_at=datetime.now(timezone.utc).isoformat()
    )


async def _reserve_points(user_id: str, points_used: int) -> None:
    """Atomic, balance-guarded deduction — two simultaneous checkouts can never spend the same points twice."""
    if not points_used:
        return
    res = await db.users.update_one({"user_id": user_id, "points": {"$gte": points_used}},
                                    {"$inc": {"points": -points_used}})
    if res.matched_count == 0:
        raise HTTPException(status_code=400, detail="Not enough reward points — please refresh and try again.")


async def _reserve_once_per_user(coupon: dict, user_id: str, order_id: str) -> None:
    """Unique (coupon_id, user_id) claim so a once-per-customer coupon can't be raced onto two orders."""
    if not coupon.get("once_per_user"):
        return
    try:
        await db.coupon_user_claims.insert_one({"coupon_id": coupon["id"], "code": coupon["code"], "user_id": user_id,
                                                "order_id": order_id, "created_at": datetime.now(timezone.utc).isoformat()})
    except DuplicateKeyError as e:
        raise HTTPException(status_code=400, detail="You have already used this coupon") from e


async def _rollback_reservations(order: Order, p: dict, user: User, claimed: list[dict]) -> None:
    if p["points_used"]:
        await db.users.update_one({"user_id": user.user_id}, {"$inc": {"points": p["points_used"]}})
    for c in claimed:
        await release_coupon_use(c["code"])
    await db.coupon_user_claims.delete_many({"order_id": order.id})


async def _persist_order(order: Order, p: dict, user: User) -> None:
    await _reserve_points(user.user_id, p["points_used"])
    claimed: list[dict] = []
    try:
        for a in p["coupons"]:
            await _reserve_once_per_user(a["coupon"], user.user_id, order.id)
            await claim_coupon_use(a["coupon"])
            claimed.append(a["coupon"])
        await db.orders.insert_one(order.model_dump())
    except Exception:
        await _rollback_reservations(order, p, user, claimed)
        raise
    _last_order_at[user.user_id] = _time.time()


async def _send_order_placed_emails(order: Order, request: Request) -> None:
    base_url = base_url_from(request)
    if order.payment_method == "etransfer":
        sdoc = await db.settings.find_one({"key": "store_settings"}, {"_id": 0}) or {}
        send_order_email("placed", order.model_dump(), sdoc, base_url)
    recipients = await notification_recipients()
    if recipients:
        send_new_order_alert_email(order.model_dump(), recipients, base_url)


@router.post("/orders", response_model=Order)
async def create_order(body: OrderCreate, request: Request, user: User = Depends(get_current_user)) -> Order:
    await enforce_order_guards(body, request, user)
    shipping_address = await _validate_order_request(body)
    p = await _price_order(body, user)
    order = _build_order(body, user, p, shipping_address)
    await _persist_order(order, p, user)
    await _send_order_placed_emails(order, request)
    return order

@router.get("/orders/my", response_model=List[Order])
async def my_orders(user: User = Depends(get_current_user)) -> List[Order]:
    docs = await db.orders.find({"user_id": user.user_id}, {"_id": 0}).sort("created_at", -1).to_list(200)
    return [Order(**d) for d in docs]

@router.get("/orders/{order_id}", response_model=Order)
async def get_order(order_id: str, user: User = Depends(get_current_user)) -> Order:
    doc = await db.orders.find_one({"id": order_id}, {"_id": 0})
    if not doc:
        raise HTTPException(status_code=404, detail="Order not found")
    if doc["user_id"] != user.user_id and not user.is_admin:
        raise HTTPException(status_code=403, detail="Access denied")
    return Order(**doc)

@router.get("/admin/orders", response_model=List[Order])
async def admin_orders(status: Optional[str] = None, q: Optional[str] = None, sort: str = "date_desc",
                       admin: User = Depends(require_admin)) -> list[Order]:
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
    base_url = public_base_url()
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


REFERRAL_POINTS = 100


async def _award_referral(user_id: str) -> bool:
    """One-time: on the referred user's first verified order, both parties get points."""
    claimed = await db.users.find_one_and_update(
        {"user_id": user_id, "referred_by": {"$nin": [None, ""]}, "referral_awarded": {"$ne": True}},
        {"$set": {"referral_awarded": True}, "$inc": {"points": REFERRAL_POINTS}},
        projection={"_id": 0, "referred_by": 1, "name": 1})
    if not claimed:
        return False
    await db.users.update_one({"email": claimed["referred_by"]},
                              {"$inc": {"points": REFERRAL_POINTS}})
    base_url = public_base_url()
    send_referral_reward_email(claimed["referred_by"], claimed.get("name") or "Your friend", base_url)
    return True


async def _revoke_referral(existing: dict, update: dict) -> None:
    """Undo the referral bonus when the order that triggered it is reversed (balances floored at 0)."""
    if not existing.get("referral_awarded"):
        return
    deduct = {"$max": [0, {"$subtract": [{"$ifNull": ["$points", 0]}, REFERRAL_POINTS]}]}
    referred = await db.users.find_one_and_update(
        {"user_id": existing["user_id"], "referral_awarded": True},
        [{"$set": {"referral_awarded": False, "points": deduct}}],
        projection={"_id": 0, "referred_by": 1})
    if referred and referred.get("referred_by"):
        await db.users.update_one({"email": referred["referred_by"]}, [{"$set": {"points": deduct}}])
    update["referral_awarded"] = False


@router.get("/referrals/my")
async def my_referral_stats(user: User = Depends(get_current_user)) -> dict:
    completed = await db.users.count_documents({"referred_by": user.email, "referral_awarded": True})
    pending = await db.users.count_documents(
        {"referred_by": user.email, "referral_awarded": {"$ne": True}})
    return {"completed": completed, "pending": pending,
            "points_earned": completed * REFERRAL_POINTS}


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
    if await _award_referral(existing["user_id"]):
        update["referral_awarded"] = True


def _applied_coupon_codes(existing: dict) -> list[str]:
    codes = [a["code"] for a in (existing.get("coupons_applied") or []) if a.get("code")]
    if not codes and existing.get("coupon_code"):
        codes = [existing["coupon_code"]]
    return codes


async def _apply_cancellation(existing: dict, update: dict, prev: str) -> None:
    """Restore stock, claw back earned + referral points, refund redeemed points and release coupon slots."""
    if prev in ("verified", "shipped", "completed"):
        await adjust_inventory(existing.get("items", []), +1)
        if existing.get("points_earned"):
            await db.users.update_one({"user_id": existing["user_id"]},
                                      {"$inc": {"points": -int(existing["points_earned"])}})
            update["points_earned"] = 0
        await _revoke_referral(existing, update)
    if existing.get("rewards_points_used"):
        await db.users.update_one({"user_id": existing["user_id"]},
                                  {"$inc": {"points": int(existing["rewards_points_used"])}})
    for code in _applied_coupon_codes(existing):
        await release_coupon_use(code)
    await db.coupon_user_claims.delete_many({"order_id": existing["id"]})  # once-per-customer coupon usable again


async def _reclaim_once_per_user(existing: dict) -> None:
    """Reinstating a cancelled order re-takes its once-per-customer coupon claims (ignore if already held)."""
    for code in _applied_coupon_codes(existing):
        coupon = await db.coupons.find_one({"code": code, "once_per_user": True}, {"_id": 0, "id": 1})
        if not coupon:
            continue
        try:
            await db.coupon_user_claims.insert_one({"coupon_id": coupon["id"], "code": code, "user_id": existing["user_id"],
                                                    "order_id": existing["id"], "created_at": datetime.now(timezone.utc).isoformat()})
        except DuplicateKeyError:
            pass


VALID_ORDER_STATUSES = ("pending", "awaiting_payment", "verified", "shipped", "completed", "cancelled")
PAID_STATUSES = ("verified", "shipped", "completed")
_STATUS_RANK = {"pending": 0, "awaiting_payment": 0, "verified": 1, "shipped": 2, "completed": 3}


async def _apply_unverification(existing: dict, update: dict) -> None:
    """Reverse verification side-effects when a paid order is stepped back to pending."""
    await adjust_inventory(existing.get("items", []), +1)
    if existing.get("points_earned"):
        await db.users.update_one({"user_id": existing["user_id"]},
                                  {"$inc": {"points": -int(existing["points_earned"])}})
        update["points_earned"] = 0
    await _revoke_referral(existing, update)
    update["verified_at"] = None


async def _apply_status_transition(existing: dict, update: dict, new_status: str, prev: str) -> None:
    if prev == "cancelled" and new_status != "cancelled":
        for code in _applied_coupon_codes(existing):
            await reclaim_coupon_use(code)
        await _reclaim_once_per_user(existing)
    if new_status in PAID_STATUSES and prev not in PAID_STATUSES:
        await _apply_verification(existing, update)
    elif new_status in ("pending", "awaiting_payment") and prev in PAID_STATUSES:
        await _apply_unverification(existing, update)
    elif new_status == "cancelled" and prev != "cancelled":
        await _apply_cancellation(existing, update, prev)


async def _send_status_email(doc: dict, new_status: str, prev: str, base_url: str) -> None:
    if new_status not in ("verified", "shipped"):
        return
    if _STATUS_RANK.get(new_status, 0) <= _STATUS_RANK.get(prev, 0):
        return  # backward moves are admin corrections — never re-email the customer
    sdoc = await db.settings.find_one({"key": "store_settings"}, {"_id": 0}) or {}
    send_order_email(new_status, doc, sdoc, base_url)


@router.put("/admin/orders/{order_id}/status", response_model=Order)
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
    await _send_status_email(doc, body.status, prev, base_url_from(request))
    if body.status != prev:
        await log_admin_action(admin, "Updated order status", existing.get("order_number", order_id), f"{prev} → {body.status}")
    return Order(**doc)

@router.put("/admin/orders/{order_id}/tracking", response_model=Order)
async def update_order_tracking(order_id: str, body: TrackingUpdate, admin: User = Depends(require_admin)) -> Order:
    result = await db.orders.update_one({"id": order_id}, {"$set": {"tracking_number": body.tracking_number.strip()}})
    if result.matched_count == 0:
        raise HTTPException(status_code=404, detail="Order not found")
    doc = await db.orders.find_one({"id": order_id}, {"_id": 0})
    await log_admin_action(admin, "Updated tracking", doc.get("order_number", order_id), body.tracking_number.strip())
    return Order(**doc)


async def _reverse_and_delete_order(existing: dict) -> None:
    """Reverse side-effects (stock + loyalty points) then remove the order."""
    if existing.get("status") != "cancelled":
        await _apply_cancellation(existing, {}, existing.get("status"))
    await db.orders.delete_one({"id": existing["id"]})


@router.delete("/admin/orders/{order_id}")
async def delete_order(order_id: str, su: User = Depends(require_super_admin)) -> dict:
    existing = await db.orders.find_one({"id": order_id}, {"_id": 0})
    if not existing:
        raise HTTPException(status_code=404, detail="Order not found")
    await _reverse_and_delete_order(existing)
    await log_admin_action(su, "Deleted order", existing.get("order_number", order_id))
    return {"deleted": 1}


@router.post("/admin/orders/bulk-delete")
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


# ---------- Card + crypto payments (Mintage Pay) ----------
def _payment_urls(order: dict, origin: str, invoice_id: str = "") -> tuple[str, str]:
    """Where the buyer lands after paying (shows the order's status) and after cancelling."""
    back = f"{origin}/order/{order['id']}"
    return (f"{back}?session_id={invoice_id}" if invoice_id else back), f"{back}?canceled=1"


async def _save_mintage_tx(order: dict, invoice: dict, method: str) -> None:
    now = datetime.now(timezone.utc).isoformat()
    await db.payment_transactions.update_one(
        {"session_id": invoice["id"]},
        {"$set": {"provider": "mintage", "method": method, "order_id": order["id"], "user_id": order["user_id"],
                  "amount": order["total"], "currency": "cad", "updated_at": now},
         "$setOnInsert": {"status": "initiated", "payment_status": "pending", "created_at": now}},
        upsert=True)
    await db.orders.update_one({"id": order["id"]}, {"$set": {"mintage_invoice_id": invoice["id"]}})


async def _open_mintage_invoice(order: dict, origin: str) -> dict:
    """Reuse the order's open invoice; otherwise make a new one (the first, or after the last one expired)."""
    attempts = await db.payment_transactions.count_documents({"order_id": order["id"], "provider": "mintage"})
    last = await db.payment_transactions.find_one({"order_id": order["id"], "provider": "mintage"}, {"_id": 0},
                                                  sort=[("created_at", -1)])
    if last:
        invoice = await mintage.get_invoice(last["session_id"])
        if mintage.is_paid(invoice):
            return invoice
        if invoice.get("status") in mintage.OPEN_STATUSES:
            return invoice
    key = order["id"] if attempts == 0 else f"{order['id']}:{attempts + 1}"
    return_url, cancel_url = _payment_urls(order, origin)
    invoice = await mintage.create_invoice(order, key, return_url, cancel_url)
    await _save_mintage_tx(order, invoice, order["payment_method"])
    return invoice


@router.post("/payments/checkout")
async def create_payment_checkout(body: PaymentCheckoutIn, request: Request, user: User = Depends(get_current_user)) -> dict:
    sdoc_check = await db.settings.find_one({"key": "store_settings"}, {"_id": 0}) or {}
    if not sdoc_check.get("card_payments_enabled", False):
        raise HTTPException(status_code=400, detail="Card payments are currently unavailable. Please pay by Interac e-Transfer.")
    order = await db.orders.find_one({"id": body.order_id}, {"_id": 0})
    if not order:
        raise HTTPException(status_code=404, detail="Order not found")
    if order["user_id"] != user.user_id:
        raise HTTPException(status_code=403, detail="Access denied")
    if order.get("status") != "awaiting_payment" or order.get("payment_method") not in mintage.METHODS:
        raise HTTPException(status_code=400, detail="This order is not awaiting payment.")
    origin = body.origin_url.rstrip("/")
    if not origin.startswith(("https://", "http://")):
        raise HTTPException(status_code=400, detail="Invalid origin")
    invoice = await _start_mintage_invoice(order, origin)
    if mintage.is_paid(invoice):
        await _settle_mintage_invoice(invoice, base_url_from(request))
        raise HTTPException(status_code=400, detail="This order is already paid.")
    return_url, _ = _payment_urls(order, origin, invoice["id"])
    return {"checkout_url": mintage.rail_url(invoice["checkout_url"], order["payment_method"]),
            "session_id": invoice["id"], "return_path": return_url[len(origin):]}


async def _start_mintage_invoice(order: dict, origin: str) -> dict:
    """Open (or reuse) the Mintage invoice for this order, mapping provider failures to a 502 for the shopper."""
    try:
        return await _open_mintage_invoice(order, origin)
    except mintage.MintageError as e:
        logger.error(f"Mintage invoice failed for {order['order_number']}: {e}")
        raise HTTPException(status_code=502, detail="Could not start the payment. Please try again.") from e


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


async def _settle_mintage_invoice(invoice: dict, base_url: str) -> None:
    """Apply an invoice re-read from Mintage: paid -> order verified (once); expired/cancelled -> attempt closed."""
    now = datetime.now(timezone.utc).isoformat()
    if mintage.is_paid(invoice):
        if await _mark_paid(invoice["id"], {"paid_late": bool(invoice.get("paid_late"))}):
            await _fulfill_card_order(invoice["id"], base_url)
    elif invoice.get("status") in ("expired", "cancelled"):
        await db.payment_transactions.update_one(
            {"session_id": invoice["id"], "payment_status": {"$ne": "paid"}},
            {"$set": {"status": invoice["status"], "payment_status": "expired", "updated_at": now}})
    elif invoice.get("held_for_review"):
        logger.warning(f"Mintage invoice {invoice['id']} is held for review — do not ship")


async def _poll_stripe_session(session_id: str, base_url: str) -> None:
    """Legacy Stripe sessions: ask Stripe, flip + fulfil once if paid."""
    s = await asyncio.to_thread(stripe.checkout.Session.retrieve, session_id)
    if s.payment_status != "paid" and s.status != "complete":
        return
    if await _mark_paid(session_id, {"stripe_payment_intent_id": s.payment_intent}):
        await _fulfill_card_order(session_id, base_url)


async def _refresh_unpaid_transaction(tx: dict, base_url: str) -> dict:
    """Re-check an unpaid transaction with its provider; polling failures are logged, never surfaced."""
    session_id = tx["session_id"]
    try:
        if tx.get("provider") == "mintage":
            await _settle_mintage_invoice(await mintage.get_invoice(session_id), base_url)
        else:
            await _poll_stripe_session(session_id, base_url)
    except Exception as e:
        logger.warning(f"Payment status poll failed for {session_id}: {e}")
        return tx
    return await db.payment_transactions.find_one({"session_id": session_id}, {"_id": 0}) or tx


@router.get("/payments/status/{session_id}")
async def payment_status(session_id: str, request: Request) -> dict:
    tx = await db.payment_transactions.find_one({"session_id": session_id}, {"_id": 0})
    if not tx:
        raise HTTPException(status_code=404, detail="Transaction not found")
    if tx.get("payment_status") != "paid":
        tx = await _refresh_unpaid_transaction(tx, base_url_from(request))
    return {"session_id": tx["session_id"], "status": tx["status"],
            "payment_status": tx["payment_status"], "order_id": tx.get("order_id")}


@router.post("/mintage/webhook")
async def mintage_webhook(request: Request) -> dict:
    """Signed Mintage events. The body only says which invoice changed; its state is always re-read from Mintage."""
    payload = await request.body()
    if not mintage.verify_signature(request.headers.get("mintagepay-signature", ""), payload):
        raise HTTPException(status_code=400, detail="Invalid signature")
    try:
        event = json.loads(payload or b"{}")
    except ValueError as e:
        raise HTTPException(status_code=400, detail="Invalid JSON") from e
    invoice_id = (((event.get("data") or {}).get("invoice")) or {}).get("id")
    if not str(event.get("type", "")).startswith("invoice.") or not invoice_id:
        return {"status": "ignored"}   # webhook.test and other events: acknowledge, never retry
    if not await db.payment_transactions.find_one({"session_id": invoice_id, "provider": "mintage"}, {"_id": 1}):
        return {"status": "ignored"}   # not one of this store's checkout invoices (e.g. made in the dashboard)
    try:
        invoice = await mintage.get_invoice(invoice_id)
    except mintage.MintageError as e:
        logger.error(f"Mintage webhook re-read failed for {invoice_id}: {e}")
        raise HTTPException(status_code=502, detail="Retry later") from e
    await _settle_mintage_invoice(invoice, base_url_from(request))
    return {"status": "ok"}


@router.post("/stripe/webhook")
async def stripe_webhook(request: Request) -> dict:
    payload = await request.body()
    sig = request.headers.get("stripe-signature", "")
    try:
        event = await asyncio.to_thread(stripe.Webhook.construct_event, payload, sig, STRIPE_WEBHOOK_SECRET)
    except Exception as e:
        raise HTTPException(status_code=400, detail="Invalid signature") from e
    obj, event_type = event["data"]["object"], event["type"]
    session_id = obj.get("id")
    now = datetime.now(timezone.utc).isoformat()
    if event_type == "checkout.session.completed" and obj.get("payment_status") == "paid":
        if await _mark_paid(session_id, {"stripe_payment_intent_id": obj.get("payment_intent")}):
            await _fulfill_card_order(session_id, base_url_from(request))
    elif event_type == "checkout.session.async_payment_succeeded":
        if await _mark_paid(session_id):
            await _fulfill_card_order(session_id, base_url_from(request))
    elif event_type == "checkout.session.async_payment_failed":
        await db.payment_transactions.update_one({"session_id": session_id},
            {"$set": {"status": "failed", "payment_status": "failed", "updated_at": now}})
    elif event_type == "checkout.session.expired":
        await db.payment_transactions.update_one(
            {"session_id": session_id, "payment_status": {"$ne": "paid"}},
            {"$set": {"status": "expired", "payment_status": "expired", "updated_at": now}})
    return {"status": "ok"}


# ---------- Saved carts ----------
@router.get("/cart")
async def get_saved_cart(user: User = Depends(get_current_user)) -> dict:
    doc = await db.carts.find_one({"user_id": user.user_id}, {"_id": 0})
    return {"items": (doc or {}).get("items", [])}


@router.put("/cart")
async def save_cart(body: CartSyncIn, user: User = Depends(get_current_user)) -> dict:
    items = [i for i in body.items if isinstance(i, dict) and i.get("product_id")][:100]
    await db.carts.update_one(
        {"user_id": user.user_id},
        {"$set": {"items": items, "updated_at": datetime.now(timezone.utc).isoformat()}},
        upsert=True)
    return {"saved": len(items)}


# ---------- Tracking number extraction (AI photo scan) ----------
TRACKING_IMG_EXTS = {"jpg", "jpeg", "png", "webp"}


async def _read_label_photo(file: UploadFile) -> bytes:
    ext = file.filename.split(".")[-1].lower() if "." in (file.filename or "") else ""
    ctype = (file.content_type or "").lower()
    if ext not in TRACKING_IMG_EXTS and not ctype.startswith("image/"):
        raise HTTPException(status_code=400, detail="Please upload a photo (JPG, PNG or WEBP)")
    data = await file.read()
    if len(data) > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail="Photo too large (max 10MB)")
    return data


async def _ocr_tracking_number(data: bytes) -> str:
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
        raise HTTPException(status_code=502, detail="Could not read the photo — try again or type the number manually.") from e
    text = str(resp or "").strip().strip('"').strip()
    text = " ".join(text.split())
    if not text or text.upper() == "NONE" or len(text) > 60:
        raise HTTPException(status_code=422, detail="No tracking number found in the photo — try a clearer shot.")
    return text


@router.post("/admin/orders/extract-tracking")
async def extract_tracking_number(file: UploadFile = File(...), admin: User = Depends(require_admin)) -> dict:
    data = await _read_label_photo(file)
    return {"tracking_number": await _ocr_tracking_number(data)}


# ---------- Admin order notes (private, never shown to customers) ----------
@router.get("/admin/orders/notes-summary")
async def order_notes_summary(admin: User = Depends(require_admin)) -> dict:
    docs = await db.orders.find({"admin_notes.0": {"$exists": True}}, {"_id": 0, "id": 1, "admin_notes": 1}).to_list(2000)
    return {d["id"]: len(d.get("admin_notes", [])) for d in docs}


@router.get("/admin/orders/{order_id}/notes")
async def list_order_notes(order_id: str, admin: User = Depends(require_admin)) -> list:
    doc = await db.orders.find_one({"id": order_id}, {"_id": 0, "id": 1, "admin_notes": 1})
    if not doc:
        raise HTTPException(status_code=404, detail="Order not found")
    return doc.get("admin_notes", [])


@router.post("/admin/orders/{order_id}/notes")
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


@router.delete("/admin/orders/{order_id}/notes/{note_id}")
async def delete_order_note(order_id: str, note_id: str, admin: User = Depends(require_admin)) -> dict:
    existing = await db.orders.find_one({"id": order_id}, {"_id": 0, "order_number": 1})
    if not existing:
        raise HTTPException(status_code=404, detail="Order not found")
    result = await db.orders.update_one({"id": order_id}, {"$pull": {"admin_notes": {"id": note_id}}})
    if result.modified_count == 0:
        raise HTTPException(status_code=404, detail="Note not found")
    await log_admin_action(admin, "Removed order note", existing.get("order_number", order_id))
    return {"deleted": True}


# ---------- Review requests (platform cron: .emergent/crons.yml → POST /api/cron/review-requests) ----------
REVIEW_REMINDER_DELAY_DAYS = 10


async def _review_reminder_pass(base_url: str) -> int:
    """Send one-time review invites for orders completed (delivered) 10+ days ago."""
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
            send_review_reminder_email(doc, base_url, REVIEW_REMINDER_DELAY_DAYS)
            sent += 1
    if sent:
        logger.info(f"Sent {sent} review request(s)")
    return sent


async def _cron_run_id(request: Request) -> str:
    raw = await request.body()
    body: dict = {}
    if raw.strip():
        try:
            body = json.loads(raw)
        except ValueError as e:
            raise HTTPException(status_code=400, detail="Invalid JSON body") from e
        if not isinstance(body, dict):
            raise HTTPException(status_code=400, detail="Invalid webhook envelope")
    return request.headers.get("X-Webhook-Id") or str(body.get("run_id") or "")


@router.post("/cron/review-requests", status_code=202)
async def cron_review_requests(request: Request, background: BackgroundTasks) -> dict:
    # Cron endpoints must ack 2xx immediately; enqueue/background the actual work.
    require_cron_secret(request)
    run_id = await _cron_run_id(request)
    if run_id:
        try:
            await db.cron_runs.insert_one({"run_id": run_id, "schedule": "review-requests", "ts": datetime.now(timezone.utc)})
        except DuplicateKeyError:
            return {"status": "duplicate", "run_id": run_id}
    background.add_task(_review_reminder_pass, public_base_url())
    return {"status": "accepted", "run_id": run_id}
