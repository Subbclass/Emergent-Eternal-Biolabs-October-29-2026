import re
import time as _time
from datetime import datetime, timezone, timedelta
from urllib.parse import urlparse
from zoneinfo import ZoneInfo
from fastapi import APIRouter, HTTPException, Request, Depends

from core import db
from deps import require_admin, client_ip
from models import User, TrackIn

router = APIRouter()

STORE_TZ = ZoneInfo("America/Toronto")
BOT_RE = re.compile(r"bot|crawl|spider|slurp|curl|wget|python-requests|headless|lighthouse|pingdom|uptime", re.I)
PRODUCT_PATH_RE = re.compile(r"^/product/([\w-]+)")

_track_rate: dict = {}
TRACK_RATE_MAX = 60
TRACK_RATE_WINDOW = 300  # seconds

SOURCE_RULES = [
    ("google", "Google"), ("bing", "Bing"), ("duckduckgo", "DuckDuckGo"), ("yahoo", "Yahoo"),
    ("facebook", "Facebook"), ("instagram", "Instagram"), ("t.co", "X / Twitter"), ("twitter", "X / Twitter"),
    ("x.com", "X / Twitter"), ("reddit", "Reddit"), ("tiktok", "TikTok"), ("youtube", "YouTube"),
    ("linkedin", "LinkedIn"), ("telegram", "Telegram"), ("whatsapp", "WhatsApp"), ("discord", "Discord"),
]


def _classify_source(referrer: str) -> str | None:
    """Map an external referrer URL to a friendly source label (or its domain)."""
    ref = (referrer or "").strip()[:300]
    if not ref.startswith("http"):
        return None
    host = (urlparse(ref).hostname or "").lower()
    host = host[4:] if host.startswith("www.") else host
    if not host:
        return None
    for frag, label in SOURCE_RULES:
        if frag in host:
            return label
    return host


def _track_rate_ok(key: str) -> bool:
    now = _time.time()
    if len(_track_rate) > 10000:
        for k in [k for k, v in _track_rate.items() if not v or now - v[-1] > TRACK_RATE_WINDOW]:
            _track_rate.pop(k, None)
    stamps = [t for t in _track_rate.get(key, []) if now - t < TRACK_RATE_WINDOW]
    if len(stamps) >= TRACK_RATE_MAX:
        _track_rate[key] = stamps
        return False
    stamps.append(now)
    _track_rate[key] = stamps
    return True


@router.post("/track")
async def track_page_view(body: TrackIn, request: Request) -> dict:
    if BOT_RE.search(request.headers.get("user-agent", "")):
        return {"ok": True}
    visitor_id = body.visitor_id.strip()[:64]
    session_id = body.session_id.strip()[:64]
    path = body.path.strip()[:200]
    if not visitor_id or not session_id or not path.startswith("/"):
        raise HTTPException(status_code=400, detail="Invalid tracking payload")
    if path.startswith("/admin") or not _track_rate_ok(client_ip(request)):
        return {"ok": True}
    now = datetime.now(timezone.utc)
    local = now.astimezone(STORE_TZ)
    m = PRODUCT_PATH_RE.match(path)
    await db.page_views.insert_one({
        "visitor_id": visitor_id, "session_id": session_id, "path": path,
        "product_id": m.group(1) if m else None,
        "source": _classify_source(body.referrer),
        "at": now.isoformat(), "day": local.strftime("%Y-%m-%d"), "hour": local.hour})
    return {"ok": True}


async def _daily_series(match: dict, day_list: list) -> list:
    rows = await db.page_views.aggregate([
        {"$match": match},
        {"$group": {"_id": "$day", "views": {"$sum": 1}, "visitors": {"$addToSet": "$visitor_id"}}},
        {"$project": {"views": 1, "visitors": {"$size": "$visitors"}}}]).to_list(400)
    by_day = {r["_id"]: r for r in rows}
    return [{"day": d, "views": by_day.get(d, {}).get("views", 0),
             "visitors": by_day.get(d, {}).get("visitors", 0)} for d in day_list]


async def _session_stats(match: dict, views: int) -> tuple[dict, list]:
    sessions = await db.page_views.aggregate([
        {"$match": match},
        {"$sort": {"at": 1}},
        {"$group": {"_id": "$session_id", "views": {"$sum": 1},
                    "first": {"$min": "$at"}, "last": {"$max": "$at"},
                    "sources": {"$push": "$source"}}}]).to_list(50000)
    total = len(sessions)
    bounces = sum(1 for s in sessions if s["views"] == 1)
    durations = [(datetime.fromisoformat(s["last"]) - datetime.fromisoformat(s["first"])).total_seconds()
                 for s in sessions if s["views"] > 1]
    source_counts: dict = {}
    for s in sessions:
        label = next((x for x in s["sources"] if x), "Direct")
        source_counts[label] = source_counts.get(label, 0) + 1
    sources = [{"source": k, "sessions": v, "pct": round(v / total * 100, 1) if total else 0.0}
               for k, v in sorted(source_counts.items(), key=lambda kv: -kv[1])][:10]
    stats = {"sessions": total,
             "bounce_rate": round(bounces / total * 100, 1) if total else 0.0,
             "avg_session_seconds": round(sum(durations) / len(durations)) if durations else 0,
             "avg_pages_per_session": round(views / total, 1) if total else 0.0}
    return stats, sources


async def _hourly_series(match: dict) -> list:
    rows = await db.page_views.aggregate([
        {"$match": match},
        {"$group": {"_id": "$hour", "views": {"$sum": 1}}}]).to_list(30)
    by_hour = {r["_id"]: r["views"] for r in rows if isinstance(r["_id"], int)}
    return [{"hour": h, "views": by_hour.get(h, 0)} for h in range(24)]


async def _top_pages(match: dict) -> list:
    rows = await db.page_views.aggregate([
        {"$match": match},
        {"$group": {"_id": "$path", "views": {"$sum": 1}, "visitors": {"$addToSet": "$visitor_id"}}},
        {"$project": {"views": 1, "visitors": {"$size": "$visitors"}}},
        {"$sort": {"views": -1}}, {"$limit": 10}]).to_list(10)
    return [{"path": r["_id"], "views": r["views"], "visitors": r["visitors"]} for r in rows]


async def _top_products(match: dict, since_iso: str) -> list:
    rows = await db.page_views.aggregate([
        {"$match": {**match, "product_id": {"$ne": None}}},
        {"$group": {"_id": "$product_id", "views": {"$sum": 1}}},
        {"$sort": {"views": -1}}, {"$limit": 8}]).to_list(8)
    ids = [r["_id"] for r in rows]
    prods = await db.products.find({"id": {"$in": ids}}, {"_id": 0, "id": 1, "name": 1, "dosage": 1}).to_list(20)
    names = {p["id"]: p for p in prods}
    sold_rows = await db.orders.aggregate([
        {"$match": {"created_at": {"$gte": since_iso}, "status": {"$ne": "cancelled"}}},
        {"$unwind": "$items"},
        {"$group": {"_id": "$items.product_id", "units": {"$sum": "$items.quantity"}}}]).to_list(500)
    sold = {r["_id"]: r["units"] for r in sold_rows}
    return [{"product_id": pid, "name": names.get(pid, {}).get("name", "(removed product)"),
             "dosage": names.get(pid, {}).get("dosage", ""),
             "views": r["views"], "units_sold": int(sold.get(pid, 0))}
            for r in rows for pid in [r["_id"]]]


@router.get("/admin/analytics")
async def admin_analytics(days: int = 30, admin: User = Depends(require_admin)) -> dict:
    days = max(1, min(days, 365))
    today_local = datetime.now(timezone.utc).astimezone(STORE_TZ).date()
    day_list = [(today_local - timedelta(days=i)).isoformat() for i in range(days - 1, -1, -1)]
    match = {"day": {"$gte": day_list[0]}}
    since_local = datetime(today_local.year, today_local.month, today_local.day, tzinfo=STORE_TZ) - timedelta(days=days - 1)
    since_iso = since_local.astimezone(timezone.utc).isoformat()

    daily = await _daily_series(match, day_list)
    views = sum(d["views"] for d in daily)
    visitors = len(await db.page_views.distinct("visitor_id", match))
    session_stats, sources = await _session_stats(match, views)
    orders = await db.orders.count_documents({"created_at": {"$gte": since_iso}, "status": {"$ne": "cancelled"}})
    # None = tracking data too thin to compare against orders (e.g. tracking just launched).
    conversion_rate = round(orders / visitors * 100, 1) if visitors and orders <= visitors else None

    return {"days": days,
            "totals": {"visitors": visitors, "views": views, "orders": orders,
                       "conversion_rate": conversion_rate, **session_stats},
            "daily": daily,
            "hourly": await _hourly_series(match),
            "sources": sources,
            "top_pages": await _top_pages(match),
            "top_products": await _top_products(match, since_iso)}
