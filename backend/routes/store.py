import re
import uuid
import asyncio
import secrets
from datetime import datetime, timezone
from typing import Optional
from fastapi import APIRouter, HTTPException, Request, Response, Depends
from pymongo.errors import DuplicateKeyError

from core import db
from deps import get_current_user, require_admin, require_super_admin, log_admin_action, rewards_config, base_url_from
from emails import send_test_email
from models import (User, StoreSettings, SiteModeUpdate, DEFAULT_ETRANSFER_STEPS,
                    CouponCreate, Coupon, CouponValidateIn, BundleCreate, Bundle, BundleGenerateIn, TickerUpdate,
                    AffiliatePayoutIn, AffiliateAccountIn)
from seed import DEFAULT_SETTINGS
from bundle_ai import generate_stack_kit, start_bulk_kits, bulk_job_status, count_bundles_missing_image, retire_file_if_unused
from routes.catalog import pending_reservations, available_of

router = APIRouter()

# Shopper-facing goal slugs (mirrors frontend/src/lib/goals.js) — used for sitemap URLs
GOAL_SLUGS = ("weight-management", "repair-recovery", "performance-growth", "anti-aging-longevity",
              "focus-sleep-energy", "libido-vitality", "research-supplies")


STATIC_SITEMAP_PATHS = (("/shop", "daily", "0.9"), ("/bundles", "weekly", "0.7"), ("/research", "weekly", "0.6"),
                        ("/lab-results", "monthly", "0.6"), ("/calculator", "monthly", "0.5"),
                        ("/api/g/about", "weekly", "0.8"), ("/api/g/lab-results", "weekly", "0.6"))


def _url(base: str, path: str, freq: str, prio: str, lastmod: str = "") -> str:
    mod = f"<lastmod>{lastmod[:10]}</lastmod>" if lastmod else ""
    return f"<url><loc>{base}{path}</loc>{mod}<changefreq>{freq}</changefreq><priority>{prio}</priority></url>"


def _sitemap_static(base: str) -> list[str]:
    urls = [_url(base, "/", "daily", "1.0")]
    urls += [_url(base, path, freq, prio) for path, freq, prio in STATIC_SITEMAP_PATHS]
    urls += [_url(base, f"/shop/{slug}", "weekly", "0.8") for slug in GOAL_SLUGS]
    urls += [_url(base, "/api/g/bulletin", "weekly", "0.6"), _url(base, "/api/g/store-faq", "monthly", "0.4")]
    return urls


def _sitemap_catalog(base: str, products: list[dict]) -> list[str]:
    # SPA product pages plus their plain-HTML twins (readable by crawlers that do not execute JavaScript)
    urls = [_url(base, f"/product/{p['id']}", "weekly", "0.8") for p in products]
    urls += [_url(base, f"/api/g/product/{p['id']}", "weekly", "0.7") for p in products]
    return urls


def _sitemap_content(base: str, guides: list[dict], studies: list[dict]) -> list[str]:
    urls = [_url(base, f"/api/g/{g['slug']}", "monthly", "0.7", g.get("updated_at") or "") for g in guides]
    urls += [_url(base, f"/api/g/study/{s['id']}", "monthly", "0.5", s.get("published_at") or "") for s in studies]
    return urls


@router.get("/sitemap.xml")
async def sitemap(request: Request) -> Response:
    host = request.headers.get("x-forwarded-host") or request.headers.get("host", "")
    base = "https://eternalbiolabs.ca" if host.endswith("eternalbiolabs.ca") else f"https://{host}"
    products = await db.products.find({}, {"_id": 0, "id": 1}).to_list(500)
    guides = await db.guides.find({"status": "published"}, {"_id": 0, "slug": 1, "updated_at": 1}).to_list(300)
    studies = await db.bulletin_posts.find({"status": "published"}, {"_id": 0, "id": 1, "published_at": 1}).to_list(300)
    urls = _sitemap_static(base) + _sitemap_catalog(base, products) + _sitemap_content(base, guides, studies)
    xml = ('<?xml version="1.0" encoding="UTF-8"?>'
           '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">' + "".join(urls) + "</urlset>")
    return Response(content=xml, media_type="application/xml",
                    headers={"Cache-Control": "public, max-age=3600"})


@router.get("/site-mode")
async def get_site_mode() -> dict:
    doc = await db.settings.find_one({"key": "store_settings"}, {"_id": 0, "under_construction": 1})
    return {"under_construction": bool((doc or {}).get("under_construction", False))}

@router.put("/admin/site-mode")
async def set_site_mode(body: SiteModeUpdate, admin: User = Depends(require_admin)) -> dict:
    await db.settings.update_one({"key": "store_settings"},
                                 {"$set": {"under_construction": body.under_construction}}, upsert=True)
    await log_admin_action(admin, "Changed site mode", details="Under construction ON" if body.under_construction else "Store LIVE")
    return {"under_construction": body.under_construction}

# ---------- Ticker-Tape ----------
@router.get("/ticker")
async def get_ticker() -> dict:
    doc = await db.settings.find_one({"key": "ticker_tape"}, {"_id": 0}) or {}
    active = [m for m in doc.get("messages", []) if m.get("active") and (m.get("text") or "").strip()]
    return {"messages": [{"id": m["id"], "text": m["text"]} for m in active]}


@router.get("/admin/ticker")
async def get_admin_ticker(admin: User = Depends(require_admin)) -> dict:
    doc = await db.settings.find_one({"key": "ticker_tape"}, {"_id": 0}) or {}
    return {"messages": doc.get("messages", [])}


@router.put("/admin/ticker")
async def update_ticker(body: TickerUpdate, admin: User = Depends(require_admin)) -> dict:
    messages = []
    for m in body.messages:
        text = m.text.strip()
        if text:
            messages.append({"id": m.id or str(uuid.uuid4()), "text": text[:200], "active": bool(m.active)})
    if len(messages) > 20:
        raise HTTPException(status_code=400, detail="Maximum 20 ticker messages")
    await db.settings.update_one({"key": "ticker_tape"}, {"$set": {"messages": messages}}, upsert=True)
    await log_admin_action(admin, "Updated ticker-tape", f"{len(messages)} message(s), {sum(1 for m in messages if m['active'])} active")
    return {"messages": messages}


@router.get("/settings", response_model=StoreSettings)
async def get_settings() -> StoreSettings:
    doc = await db.settings.find_one({"key": "store_settings"}, {"_id": 0})
    if not doc:
        raise HTTPException(status_code=503, detail="Store settings not initialized")
    doc.pop("notification_emails", None)  # internal alert addresses stay admin-only
    return StoreSettings(**doc)

@router.get("/admin/settings", response_model=StoreSettings)
async def get_admin_settings(admin: User = Depends(require_admin)) -> StoreSettings:
    doc = await db.settings.find_one({"key": "store_settings"}, {"_id": 0})
    return StoreSettings(**doc)

NOTIFY_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def _clean_notification_emails(emails: list) -> list:
    cleaned, seen = [], set()
    for raw in emails:
        e = raw.strip().lower()
        if not e:
            continue
        if not NOTIFY_EMAIL_RE.match(e):
            raise HTTPException(status_code=400, detail=f"Invalid notification email: {e}")
        if e not in seen:
            seen.add(e)
            cleaned.append(e)
    return cleaned[:10]


def _clean_rate_table(tiers: list) -> list:
    """Drop invalid rows, one tier per min_qty (last wins), sorted ascending."""
    by_qty = {}
    for t in tiers:
        if t.min_qty < 1 or t.standard < 0 or t.express < 0:
            raise HTTPException(status_code=400, detail="Shipping tiers need a quantity of at least 1 and non-negative prices")
        by_qty[t.min_qty] = t
    return [by_qty[q] for q in sorted(by_qty)][:20]


def _normalize_settings(body: StoreSettings) -> StoreSettings:
    body.etransfer_steps = [s.strip() for s in body.etransfer_steps if s.strip()] or list(DEFAULT_ETRANSFER_STEPS)
    body.notification_emails = _clean_notification_emails(body.notification_emails)
    if body.shipping_mode not in ("automatic", "manual"):
        raise HTTPException(status_code=400, detail="Shipping mode must be 'automatic' or 'manual'")
    body.shipping_rate_table = _clean_rate_table(body.shipping_rate_table)
    if min(body.shipping_fee, body.express_shipping_fee, body.free_shipping_threshold) < 0:
        raise HTTPException(status_code=400, detail="Shipping prices cannot be negative")
    if not 0 <= body.etransfer_discount_percent <= 100:
        raise HTTPException(status_code=400, detail="e-Transfer discount must be between 0 and 100 percent")
    return body


ETRANSFER_FIELDS = ("etransfer_email", "etransfer_name", "instructions", "etransfer_steps")


def _assert_etransfer_unchanged(body: StoreSettings, current: dict) -> None:
    current_model = StoreSettings(**{k: v for k, v in current.items() if k != "key"})
    if any(getattr(body, f) != getattr(current_model, f) for f in ETRANSFER_FIELDS):
        raise HTTPException(status_code=403, detail="Only a super admin can change e-transfer settings.")


@router.put("/admin/settings", response_model=StoreSettings)
async def update_settings(body: StoreSettings, admin: User = Depends(require_admin)) -> StoreSettings:
    current = await db.settings.find_one({"key": "store_settings"}, {"_id": 0}) or DEFAULT_SETTINGS
    body = _normalize_settings(body)
    if not admin.is_super_admin:
        _assert_etransfer_unchanged(body, current)
    await db.settings.update_one({"key": "store_settings"}, {"$set": body.model_dump()}, upsert=True)
    changed = [k for k, v in body.model_dump().items() if current.get(k) != v]
    if changed:
        await log_admin_action(admin, "Updated store settings", details=", ".join(changed[:12]))
    return body


@router.post("/admin/email/test")
async def send_test_notification(request: Request, admin: User = Depends(require_admin)) -> dict:
    """Admin 'Send test email' button: a real synchronous send to the signed-in admin's own address."""
    if not admin.email:
        raise HTTPException(status_code=400, detail="Your admin account has no email address.")
    try:
        result = await asyncio.to_thread(send_test_email, admin.email, base_url_from(request))
    except RuntimeError as e:
        # 424 (not 502/504): Cloudflare swaps 5xx bodies for its own error page, hiding the Resend reason from the admin
        raise HTTPException(status_code=424, detail=f"Email could not be sent: {e}") from e
    else:
        await log_admin_action(admin, "Sent test email", admin.email)
        return result


# ---------- Coupons ----------
COUPON_CODE_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"
COUPON_CODE_RE = re.compile(r"^[A-Z0-9\-]{3,24}$")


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


def coupon_covers(c: dict, product_id: str) -> bool:
    """Per-coupon product toggles: excluded products and (optionally) bundles never earn this code's discount."""
    if product_id.startswith("bundle:"):
        return c.get("applies_to_bundles", True)
    return product_id not in set(c.get("excluded_product_ids") or [])


def coupon_eligible_total(c: dict, items: list) -> float:
    """Merchandise value of the cart lines this coupon applies to (pre-discount)."""
    return round(sum(it.price * it.quantity for it in items if coupon_covers(c, it.product_id)), 2)


def _coupon_terms(c: dict) -> dict:
    return {"code": c["code"], "discount_type": c["discount_type"], "discount_value": c["discount_value"],
            "stackable": bool(c.get("stackable")), "allow_points": c.get("allow_points", True),
            "excluded_product_ids": c.get("excluded_product_ids") or [], "applies_to_bundles": c.get("applies_to_bundles", True)}


async def claim_coupon_use(coupon: dict) -> None:
    query = {"id": coupon["id"]}
    if coupon.get("max_uses"):
        query["uses_count"] = {"$lt": coupon["max_uses"]}
    result = await db.coupons.update_one(query, {"$inc": {"uses_count": 1}})
    if result.modified_count == 0:
        raise HTTPException(status_code=400, detail="This coupon has been fully redeemed")


async def release_coupon_use(code: str) -> None:
    """Give a redemption slot back when the order that claimed it is cancelled or deleted (floored at 0)."""
    await db.coupons.update_one({"code": code, "uses_count": {"$gt": 0}}, {"$inc": {"uses_count": -1}})


async def reclaim_coupon_use(code: str) -> None:
    """Re-take the slot when a cancelled order is reinstated by an admin (no cap check — admin override)."""
    await db.coupons.update_one({"code": code}, {"$inc": {"uses_count": 1}})


async def check_coupon_user_limit(coupon: dict, user_id: str) -> None:
    """Reject reuse when the coupon is limited to one use per customer."""
    if not coupon.get("once_per_user"):
        return
    used = await db.orders.find_one({"user_id": user_id,
                                     "$or": [{"coupon_code": coupon["code"]},
                                             {"coupons_applied.code": coupon["code"]}],
                                     "status": {"$ne": "cancelled"}})
    if used:
        raise HTTPException(status_code=400, detail="You have already used this coupon")


@router.post("/coupons/validate")
async def validate_coupon(body: CouponValidateIn, user: User = Depends(get_current_user)) -> dict:
    c = await get_active_coupon(body.code)
    await check_coupon_user_limit(c, user.user_id)
    return {"valid": True, **_coupon_terms(c)}


def _validate_discount_terms(body: CouponCreate) -> None:
    if body.discount_type not in ("percent", "fixed"):
        raise HTTPException(status_code=400, detail="Discount type must be 'percent' or 'fixed'")
    if body.discount_value <= 0:
        raise HTTPException(status_code=400, detail="Discount value must be greater than 0")
    if body.discount_type == "percent" and body.discount_value > 100:
        raise HTTPException(status_code=400, detail="Percent discount cannot exceed 100")


def _validate_usage_terms(body: CouponCreate) -> None:
    if isinstance(body.max_uses, int) and body.max_uses <= 0:
        raise HTTPException(status_code=400, detail="Max uses must be at least 1")
    if body.expires_at and _parse_expiry(body.expires_at) < datetime.now(timezone.utc):
        raise HTTPException(status_code=400, detail="Expiry date must be in the future")


def _validate_affiliate_terms(body: CouponCreate) -> None:
    if body.commission_type not in ("percent", "points_per_dollar"):
        raise HTTPException(status_code=400, detail="Commission type must be 'percent' or 'points_per_dollar'")
    if body.commission_value < 0:
        raise HTTPException(status_code=400, detail="Commission value cannot be negative")
    if body.commission_type == "percent" and body.commission_value > 100:
        raise HTTPException(status_code=400, detail="Commission percent cannot exceed 100")


async def _validate_product_scope(body: CouponCreate) -> None:
    ids = list(dict.fromkeys(body.excluded_product_ids))
    if not ids:
        return
    known = await db.products.count_documents({"id": {"$in": ids}})
    if known != len(ids):
        raise HTTPException(status_code=400, detail="One of the excluded products no longer exists")
    if known == await db.products.count_documents({}) and not body.applies_to_bundles:
        raise HTTPException(status_code=400, detail="This code would apply to nothing — leave at least one product or bundles switched on")


async def _validate_coupon_terms(body: CouponCreate) -> None:
    _validate_discount_terms(body)
    _validate_usage_terms(body)
    if body.is_affiliate:
        _validate_affiliate_terms(body)
    await _validate_product_scope(body)


@router.post("/admin/coupons", response_model=Coupon)
async def create_coupon(body: CouponCreate, admin: User = Depends(require_admin)) -> Coupon:
    await _validate_coupon_terms(body)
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
        max_uses=body.max_uses, once_per_user=body.once_per_user, stackable=body.stackable,
        allow_points=body.allow_points, excluded_product_ids=list(dict.fromkeys(body.excluded_product_ids)),
        applies_to_bundles=body.applies_to_bundles,
        is_affiliate=body.is_affiliate, affiliate_name=body.affiliate_name.strip(),
        commission_type=body.commission_type, commission_value=body.commission_value,
        expires_at=_parse_expiry(body.expires_at).isoformat() if body.expires_at else None,
        uses_count=0, created_at=datetime.now(timezone.utc).isoformat(), created_by=admin.email)
    await db.coupons.insert_one(coupon.model_dump())
    desc = f"{body.discount_value}% off" if body.discount_type == "percent" else f"${body.discount_value} off"
    await log_admin_action(admin, "Created coupon", code, desc)
    return coupon


@router.put("/admin/coupons/{coupon_id}", response_model=Coupon)
async def update_coupon(coupon_id: str, body: CouponCreate, admin: User = Depends(require_admin)) -> Coupon:
    existing = await db.coupons.find_one({"id": coupon_id}, {"_id": 0})
    if not existing:
        raise HTTPException(status_code=404, detail="Coupon not found")
    new_expiry = _parse_expiry(body.expires_at).isoformat() if body.expires_at else None
    unchanged_expiry = new_expiry == existing.get("expires_at")
    await _validate_coupon_terms(body.model_copy(update={"expires_at": None}) if unchanged_expiry else body)
    changes = {"discount_type": body.discount_type, "discount_value": body.discount_value,
               "max_uses": body.max_uses, "expires_at": new_expiry,
               "once_per_user": body.once_per_user, "stackable": body.stackable,
               "allow_points": body.allow_points, "excluded_product_ids": list(dict.fromkeys(body.excluded_product_ids)),
               "applies_to_bundles": body.applies_to_bundles,
               "is_affiliate": body.is_affiliate, "affiliate_name": body.affiliate_name.strip(),
               "commission_type": body.commission_type, "commission_value": body.commission_value}
    await db.coupons.update_one({"id": coupon_id}, {"$set": changes})
    desc = f"{body.discount_value}% off" if body.discount_type == "percent" else f"${body.discount_value} off"
    await log_admin_action(admin, "Updated coupon", existing["code"], desc)
    return Coupon(**{**existing, **changes})


@router.get("/admin/coupons/{coupon_id}/orders")
async def coupon_orders(coupon_id: str, admin: User = Depends(require_admin)) -> dict:
    coupon = await db.coupons.find_one({"id": coupon_id}, {"_id": 0})
    if not coupon:
        raise HTTPException(status_code=404, detail="Coupon not found")
    docs = await db.orders.find(
        {"$or": [{"coupon_code": coupon["code"]}, {"coupons_applied.code": coupon["code"]}]},
        {"_id": 0, "id": 1, "order_number": 1, "customer_name": 1, "email": 1,
         "status": 1, "total": 1, "coupon_discount": 1, "coupons_applied": 1, "created_at": 1},
    ).sort("created_at", -1).to_list(500)
    for d in docs:
        portions = [a.get("discount", 0) for a in d.get("coupons_applied", [])
                    if a.get("code") == coupon["code"]]
        if portions:
            d["coupon_discount"] = round(sum(portions), 2)
        d.pop("coupons_applied", None)
    return {"code": coupon["code"], "orders": docs}


COUPON_PAID_STATUSES = ["verified", "shipped", "completed"]


async def _paid_revenue_for_code(code: str) -> float:
    rows = await db.orders.aggregate([
        {"$match": {"$or": [{"coupons_applied.code": code}, {"coupon_code": code}],
                    "status": {"$in": COUPON_PAID_STATUSES}}},
        {"$group": {"_id": None, "revenue": {"$sum": "$total"}}},
    ]).to_list(1)
    return round(rows[0]["revenue"], 2) if rows else 0.0


async def _affiliate_payout_totals() -> dict:
    totals = {}
    async for row in db.affiliate_payouts.aggregate([
        {"$group": {"_id": "$coupon_id", "settled": {"$sum": "$amount"}, "count": {"$sum": 1}}}
    ]):
        totals[row["_id"]] = row
    return totals


def _commission_fields(c: dict, revenue: float, pt: dict) -> dict:
    """Lifetime / settled / outstanding commission in the coupon's unit (CAD or points)."""
    rate = float(c.get("commission_value") or 0)
    settled = pt.get("settled", 0)
    if c.get("commission_type") == "points_per_dollar":
        earned = int(round(revenue * rate))
        return {"commission_unit": "points", "commission_earned": earned, "commission_points": earned,
                "commission_settled": int(round(settled)),
                "commission_outstanding": max(0, earned - int(round(settled))), "payout_count": pt.get("count", 0)}
    earned = round(revenue * rate / 100, 2)
    return {"commission_unit": "CAD", "commission_earned": earned, "commission_settled": round(settled, 2),
            "commission_outstanding": max(0.0, round(earned - settled, 2)), "payout_count": pt.get("count", 0)}


def _fmt_commission(amount: float, unit: str) -> str:
    return f"{int(amount):,} pts" if unit == "points" else f"${amount:,.2f}"


async def _affiliate_coupon_or_400(coupon_id: str) -> dict:
    coupon = await db.coupons.find_one({"id": coupon_id}, {"_id": 0})
    if not coupon:
        raise HTTPException(status_code=404, detail="Coupon not found")
    if not coupon.get("is_affiliate"):
        raise HTTPException(status_code=400, detail="Not an affiliate code")
    return coupon


@router.get("/admin/coupons/{coupon_id}/payouts")
async def affiliate_payout_log(coupon_id: str, admin: User = Depends(require_admin)) -> dict:
    coupon = await db.coupons.find_one({"id": coupon_id}, {"_id": 0})
    if not coupon:
        raise HTTPException(status_code=404, detail="Coupon not found")
    docs = await db.affiliate_payouts.find({"coupon_id": coupon_id}, {"_id": 0}).sort("created_at", -1).to_list(200)
    return {"code": coupon["code"], "payouts": docs}


@router.put("/admin/coupons/{coupon_id}/affiliate-account", response_model=Coupon)
async def link_affiliate_account(coupon_id: str, body: AffiliateAccountIn, admin: User = Depends(require_admin)) -> Coupon:
    """Attach (or detach, with user_id null) an existing customer account to an affiliate code."""
    coupon = await _affiliate_coupon_or_400(coupon_id)
    changes = {"affiliate_user_id": None, "affiliate_user_email": "", "affiliate_user_name": ""}
    if body.user_id:
        u = await db.users.find_one({"user_id": body.user_id}, {"_id": 0, "user_id": 1, "email": 1, "name": 1})
        if not u:
            raise HTTPException(status_code=404, detail="Customer account not found")
        changes = {"affiliate_user_id": u["user_id"], "affiliate_user_email": u.get("email", ""),
                   "affiliate_user_name": u.get("name", "")}
        if not coupon.get("affiliate_name"):
            changes["affiliate_name"] = u.get("name") or u.get("email", "")
    await db.coupons.update_one({"id": coupon_id}, {"$set": changes})
    await log_admin_action(admin, "Linked affiliate account" if body.user_id else "Unlinked affiliate account",
                           coupon["code"], changes.get("affiliate_user_email", ""))
    return Coupon(**{**coupon, **changes})


def _payout_amount(body: AffiliatePayoutIn, outstanding: float, unit: str) -> float:
    if not isinstance(body.amount, (int, float)):
        return outstanding
    amount = int(round(body.amount)) if unit == "points" else round(float(body.amount), 2)
    if amount <= 0:
        raise HTTPException(status_code=400, detail="Payout amount must be greater than 0")
    if amount > outstanding + 1e-9:
        raise HTTPException(status_code=400, detail=f"Only {_fmt_commission(outstanding, unit)} is outstanding")
    return amount


async def _credit_payout_points(coupon: dict, amount: float, unit: str) -> int:
    """Validate + compute the reward points for a payout (crediting happens after the payout row is secured)."""
    if not coupon.get("affiliate_user_id"):
        raise HTTPException(status_code=400, detail="Link a customer account to this affiliate before paying out in reward points")
    if unit == "points":
        points = int(round(amount))
    else:
        _, _, redeem_rate = await rewards_config()
        points = int(round(amount * redeem_rate))
    if points <= 0:
        raise HTTPException(status_code=400, detail="Amount is too small to convert into reward points")
    return points


async def _record_payout(payout: dict) -> None:
    """Insert guarded by the unique (coupon_id, seq) index: two concurrent settlements of the same balance → 409."""
    try:
        await db.affiliate_payouts.insert_one(payout)
    except DuplicateKeyError as e:
        raise HTTPException(status_code=409, detail="This balance was just settled by another request — refresh and try again") from e
    payout.pop("_id", None)


@router.post("/admin/coupons/{coupon_id}/payouts")
async def settle_affiliate_payout(coupon_id: str, body: AffiliatePayoutIn,
                                  admin: User = Depends(require_admin)) -> dict:
    """Mark commission as settled — in dollars (recorded only) or reward points (credited to the linked account)."""
    coupon = await _affiliate_coupon_or_400(coupon_id)
    if body.method not in ("cash", "points"):
        raise HTTPException(status_code=400, detail="Payout method must be 'cash' or 'points'")
    revenue = await _paid_revenue_for_code(coupon["code"])
    pt = (await _affiliate_payout_totals()).get(coupon_id, {})
    fields = _commission_fields(coupon, revenue, pt)
    unit, outstanding = fields["commission_unit"], fields["commission_outstanding"]
    if outstanding <= 0:
        raise HTTPException(status_code=400, detail="Nothing outstanding to settle for this affiliate")
    amount = _payout_amount(body, outstanding, unit)
    points = await _credit_payout_points(coupon, amount, unit) if body.method == "points" else 0
    payout = {"id": str(uuid.uuid4()), "coupon_id": coupon_id, "seq": pt.get("count", 0), "code": coupon["code"],
              "affiliate_name": coupon.get("affiliate_name", ""), "user_id": coupon.get("affiliate_user_id"),
              "commission_type": coupon.get("commission_type", "percent"),
              "amount": amount, "unit": unit, "method": body.method, "points_credited": 0, "points_due": points,
              "note": body.note.strip()[:300], "revenue_at_payout": revenue,
              "created_at": datetime.now(timezone.utc).isoformat(), "paid_by": admin.email}
    await _record_payout(payout)
    if points:  # credit only once the payout row is secured, then mark it credited
        await db.users.update_one({"user_id": coupon["affiliate_user_id"]}, {"$inc": {"points": points}})
        await db.affiliate_payouts.update_one({"id": payout["id"]}, {"$set": {"points_credited": points}})
        payout["points_credited"] = points
    desc = _fmt_commission(amount, unit) + (f" → {points:,} reward points credited" if points else " (paid in dollars)")
    await log_admin_action(admin, "Settled affiliate payout", coupon["code"], desc)
    remaining = max(0, outstanding - amount) if unit == "points" else max(0.0, round(outstanding - amount, 2))
    return {"payout": payout, "commission_outstanding": remaining, "points_credited": points}


@router.get("/affiliates/my")
async def my_affiliate_earnings(user: User = Depends(get_current_user)) -> dict:
    """Earnings dashboard for a customer whose account is linked to one or more affiliate codes."""
    coupons = await db.coupons.find({"affiliate_user_id": user.user_id, "is_affiliate": True}, {"_id": 0}).to_list(50)
    if not coupons:
        return {"affiliates": []}
    stats, payout_totals = await _coupon_order_stats(), await _affiliate_payout_totals()
    _, _, redeem_rate = await rewards_config()
    out = []
    for c in coupons:
        s = stats.get(c["code"], {})
        revenue = round(s.get("revenue", 0.0), 2)
        payouts = await db.affiliate_payouts.find(
            {"coupon_id": c["id"]}, {"_id": 0, "id": 1, "amount": 1, "unit": 1, "method": 1, "points_credited": 1,
                                     "note": 1, "created_at": 1}).sort("created_at", -1).to_list(100)
        out.append({"code": c["code"], "affiliate_name": c.get("affiliate_name", ""),
                    "discount_type": c["discount_type"], "discount_value": c["discount_value"],
                    "commission_type": c.get("commission_type", "percent"), "commission_value": c.get("commission_value", 0),
                    "paid_orders": s.get("paid_orders", 0), "revenue": revenue,
                    **_commission_fields(c, revenue, payout_totals.get(c["id"], {})), "payouts": payouts})
    return {"affiliates": out, "redeem_rate": redeem_rate}


async def _coupon_order_stats() -> dict:
    stats = {}
    async for row in db.orders.aggregate([
        {"$match": {"$or": [{"coupons_applied.0": {"$exists": True}},
                            {"coupon_code": {"$nin": [None, ""]}}]}},
        {"$addFields": {"_coupons": {"$cond": [
            {"$gt": [{"$size": {"$ifNull": ["$coupons_applied", []]}}, 0]},
            "$coupons_applied",
            [{"code": "$coupon_code", "discount": {"$ifNull": ["$coupon_discount", 0]}}]]}}},
        {"$unwind": "$_coupons"},
        {"$group": {"_id": "$_coupons.code",
                    "orders": {"$sum": 1},
                    "discount_given": {"$sum": {"$ifNull": ["$_coupons.discount", 0]}},
                    "paid_orders": {"$sum": {"$cond": [{"$in": ["$status", COUPON_PAID_STATUSES]}, 1, 0]}},
                    "revenue": {"$sum": {"$cond": [{"$in": ["$status", COUPON_PAID_STATUSES]}, "$total", 0]}}}},
    ]):
        stats[row["_id"]] = row
    return stats


@router.get("/admin/coupons")
async def list_coupons(admin: User = Depends(require_admin)) -> dict:
    docs = await db.coupons.find({}, {"_id": 0}).sort("created_at", -1).to_list(1000)
    stats = await _coupon_order_stats()
    payout_totals = await _affiliate_payout_totals()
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
        entry = {**c, "status": st, "orders": s.get("orders", 0),
                 "paid_orders": s.get("paid_orders", 0),
                 "discount_given": discount_given, "revenue": revenue}
        if c.get("is_affiliate"):
            entry.update(_commission_fields(c, revenue, payout_totals.get(c["id"], {})))
        coupons.append(entry)
    return {"coupons": coupons,
            "summary": {"total": len(docs), **counts,
                        "total_redemptions": total_redemptions,
                        "total_discount_given": round(total_discount, 2),
                        "coupon_revenue": round(total_revenue, 2)}}


@router.delete("/admin/coupons/{coupon_id}")
async def delete_coupon(coupon_id: str, admin: User = Depends(require_admin)) -> dict:
    existing = await db.coupons.find_one({"id": coupon_id}, {"_id": 0})
    if not existing:
        raise HTTPException(status_code=404, detail="Coupon not found")
    await db.coupons.delete_one({"id": coupon_id})
    await log_admin_action(admin, "Deleted coupon", existing.get("code", coupon_id))
    return {"deleted": True}


# ---------- Admin activity log ----------
@router.get("/admin/logs")
async def list_admin_logs(limit: int = 100, skip: int = 0, su: User = Depends(require_super_admin)) -> dict:
    limit = max(1, min(limit, 200))
    total = await db.admin_logs.count_documents({})
    docs = await db.admin_logs.find({}, {"_id": 0}).sort("created_at", -1).skip(max(0, skip)).to_list(limit)
    return {"logs": docs, "total": total}


# ---------- Bundles ----------
def _validate_bundle(body: BundleCreate) -> None:
    if not body.name.strip():
        raise HTTPException(status_code=400, detail="Bundle name is required")
    if len(body.components) < 1:
        raise HTTPException(status_code=400, detail="A bundle needs at least 1 product")
    if body.pricing_mode not in ("fixed", "percent"):
        raise HTTPException(status_code=400, detail="Pricing mode must be 'fixed' or 'percent'")
    if body.pricing_mode == "fixed" and body.fixed_price <= 0:
        raise HTTPException(status_code=400, detail="Fixed price must be greater than 0")
    if body.pricing_mode == "percent" and not (0 < body.percent_off < 100):
        raise HTTPException(status_code=400, detail="Percent off must be between 0 and 100")


async def _bundle_view(doc: dict, held: Optional[dict] = None) -> dict:
    """Enrich a bundle with live component details, computed pricing and how many times it can still be ordered."""
    held = held if held is not None else await pending_reservations()
    comps, total, available, can_order = [], 0.0, True, 10**6
    for c in doc.get("components", []):
        p = await db.products.find_one({"id": c["product_id"]},
                                       {"_id": 0, "id": 1, "name": 1, "dosage": 1, "image_url": 1,
                                        "price": 1, "in_stock": 1, "stock_quantity": 1})
        if not p:
            available = False
            can_order = 0
            continue
        qty = max(1, int(c.get("quantity", 1)))
        comps.append({**p, "quantity": qty})
        total += p["price"] * qty
        can_order = min(can_order, available_of(p, held) // qty)
        if not p.get("in_stock") or available_of(p, held) < qty:
            available = False
    total = round(total, 2)
    if doc.get("pricing_mode") == "percent":
        price = round(total * (1 - float(doc.get("percent_off", 0)) / 100), 2)
    else:
        price = round(float(doc.get("fixed_price", 0)), 2)
    savings = round(max(0.0, total - price), 2)
    return {**doc, "components_detail": comps, "components_total": total,
            "bundle_price": price, "savings": savings, "available": available,
            "available_quantity": 0 if not available else can_order}


@router.get("/bundles")
async def list_bundles() -> list:
    docs = await db.bundles.find({"is_active": True}, {"_id": 0}).sort("created_at", -1).to_list(100)
    held = await pending_reservations()
    return [await _bundle_view(d, held) for d in docs]


@router.get("/admin/bundles")
async def admin_list_bundles(admin: User = Depends(require_admin)) -> list:
    docs = await db.bundles.find({}, {"_id": 0}).sort("created_at", -1).to_list(200)
    held = await pending_reservations()
    return [await _bundle_view(d, held) for d in docs]


async def _kit_or_http(name: str, components: list) -> dict:
    try:
        return await generate_stack_kit(name, components)
    except LookupError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    except ValueError as e:
        raise HTTPException(status_code=502, detail=f"AI Stack Kit failed: {e}") from e


@router.post("/admin/bundles/generate")
async def generate_bundle_kit(body: BundleGenerateIn, admin: User = Depends(require_admin)) -> dict:
    if not body.name.strip() or not body.components:
        raise HTTPException(status_code=400, detail="A bundle name and at least 1 product are required")
    kit = await _kit_or_http(body.name.strip(), [c.model_dump() for c in body.components])
    parts = [k for k in ("image_url", "description") if kit[k]]
    await log_admin_action(admin, "Generated AI stack kit", body.name.strip(), details=", ".join(parts))
    return kit


@router.get("/admin/bundles/generate-missing")
async def bulk_generate_status(_: User = Depends(require_admin)) -> dict:
    return {**bulk_job_status(), "missing": await count_bundles_missing_image()}


async def _start_bulk_or_409(all_bundles: bool) -> dict:
    try:
        return await start_bulk_kits(all_bundles=all_bundles)
    except RuntimeError as e:
        raise HTTPException(status_code=409, detail=str(e)) from e


@router.post("/admin/bundles/generate-missing")
async def bulk_generate_missing(all: bool = False, admin: User = Depends(require_admin)) -> dict:
    """all=true re-shoots every bundle (replacing existing heroes); default only fills bundles without an image."""
    status = await _start_bulk_or_409(all)
    if status["total"]:
        what = "bundle(s) re-shot in the white studio" if all else "bundle(s) without an image"
        await log_admin_action(admin, "Started bulk AI stack kits", f"{status['total']} {what}")
    return {**status, "missing": status["total"]}


@router.post("/admin/bundles")
async def create_bundle(body: BundleCreate, admin: User = Depends(require_admin)) -> dict:
    _validate_bundle(body)
    for c in body.components:
        if not await db.products.find_one({"id": c.product_id}, {"_id": 0, "id": 1}):
            raise HTTPException(status_code=400, detail=f"Product {c.product_id} not found")
    bundle = Bundle(**body.model_dump(), id=str(uuid.uuid4()), created_at=datetime.now(timezone.utc).isoformat())
    await db.bundles.insert_one(bundle.model_dump())
    await log_admin_action(admin, "Created bundle", body.name.strip())
    return await _bundle_view(bundle.model_dump())


@router.put("/admin/bundles/{bundle_id}")
async def update_bundle(bundle_id: str, body: BundleCreate, admin: User = Depends(require_admin)) -> dict:
    _validate_bundle(body)
    if not await db.bundles.find_one({"id": bundle_id}, {"_id": 0, "id": 1}):
        raise HTTPException(status_code=404, detail="Bundle not found")
    await db.bundles.update_one({"id": bundle_id}, {"$set": body.model_dump()})
    doc = await db.bundles.find_one({"id": bundle_id}, {"_id": 0})
    await log_admin_action(admin, "Updated bundle", body.name.strip())
    return await _bundle_view(doc)


@router.delete("/admin/bundles/{bundle_id}/image")
async def delete_bundle_image(bundle_id: str, admin: User = Depends(require_admin)) -> dict:
    """Clear a bundle's hero image; the stored file is retired too when nothing else references it."""
    existing = await db.bundles.find_one({"id": bundle_id}, {"_id": 0, "name": 1, "image_url": 1})
    if not existing:
        raise HTTPException(status_code=404, detail="Bundle not found")
    url = existing.get("image_url") or ""
    await db.bundles.update_one({"id": bundle_id}, {"$set": {"image_url": None}})
    await retire_file_if_unused(url)
    await log_admin_action(admin, "Removed bundle image", existing.get("name", bundle_id))
    return {"removed": True, "image_url": None}


@router.delete("/admin/bundles/{bundle_id}")
async def delete_bundle(bundle_id: str, admin: User = Depends(require_admin)) -> dict:
    existing = await db.bundles.find_one({"id": bundle_id}, {"_id": 0})
    if not existing:
        raise HTTPException(status_code=404, detail="Bundle not found")
    await db.bundles.delete_one({"id": bundle_id})
    await log_admin_action(admin, "Deleted bundle", existing.get("name", bundle_id))
    return {"deleted": True}
