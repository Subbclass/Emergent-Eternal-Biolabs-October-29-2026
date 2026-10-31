import re
import uuid
import asyncio
from datetime import datetime, timezone, timedelta
from typing import Optional
from fastapi import APIRouter, HTTPException, Depends, UploadFile, File, Form

from core import db, logger
from storage import put_object, APP_NAME, MAX_UPLOAD_BYTES
from deps import require_admin, require_super_admin, require_general_admin, role_level, log_admin_action, rewards_config
from models import User, AdminToggle, SuperToggle, BlockToggle, PointsAdjustIn

router = APIRouter()


# ---------- Users (admin) ----------
@router.get("/admin/users")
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


@router.put("/admin/users/{user_id}/admin")
async def toggle_user_admin(user_id: str, body: AdminToggle, su: User = Depends(require_super_admin)) -> dict:
    target = await _get_target_user(user_id, su, "change permissions for")
    update = {"is_admin": body.is_admin}
    if not body.is_admin:
        update["is_super_admin"] = False
    await db.users.update_one({"user_id": user_id}, {"$set": update})
    await log_admin_action(su, "Granted admin role" if body.is_admin else "Revoked admin role", target.get("email", user_id))
    return {"user_id": user_id, "is_admin": body.is_admin}


@router.put("/admin/users/{user_id}/super")
async def toggle_user_super(user_id: str, body: SuperToggle, ga: User = Depends(require_general_admin)) -> dict:
    target = await _get_target_user(user_id, ga, "change permissions for")
    update = {"is_super_admin": body.is_super_admin}
    if body.is_super_admin:
        update["is_admin"] = True
    await db.users.update_one({"user_id": user_id}, {"$set": update})
    await log_admin_action(ga, "Granted super admin role" if body.is_super_admin else "Revoked super admin role", target.get("email", user_id))
    return {"user_id": user_id, "is_super_admin": body.is_super_admin}


@router.put("/admin/users/{user_id}/block")
async def toggle_user_block(user_id: str, body: BlockToggle, actor: User = Depends(require_admin)) -> dict:
    target = await _get_target_user(user_id, actor, "block" if body.is_blocked else "unblock")
    await db.users.update_one({"user_id": user_id}, {"$set": {"is_blocked": body.is_blocked}})
    if body.is_blocked:
        await db.user_sessions.delete_many({"user_id": user_id})
    await log_admin_action(actor, "Blocked user" if body.is_blocked else "Unblocked user", target.get("email", user_id))
    return {"user_id": user_id, "is_blocked": body.is_blocked}


@router.put("/admin/users/{user_id}/points")
async def adjust_user_points(user_id: str, body: PointsAdjustIn, admin: User = Depends(require_super_admin)) -> dict:
    target = await _get_target_user(user_id, admin, "adjust points for")
    amount = int(body.amount)
    if amount == 0:
        raise HTTPException(status_code=400, detail="Enter a non-zero amount")
    if abs(amount) > 1_000_000:
        raise HTTPException(status_code=400, detail="Amount too large")
    current = int(target.get("points") or 0)
    new_points = max(0, current + amount)
    await db.users.update_one({"user_id": user_id}, {"$set": {"points": new_points}})
    reason = body.reason.strip()
    details = f"{abs(amount)} pts ({current} → {new_points})" + (f" — {reason}" if reason else "")
    await log_admin_action(admin, "Granted reward points" if amount > 0 else "Deducted reward points",
                           target.get("email", user_id), details)
    return {"user_id": user_id, "points": new_points, "adjusted_by": new_points - current}


@router.delete("/admin/users/{user_id}")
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


PAYMENT_METHOD_LABELS = {"etransfer": "e-Transfer", "card": "Debit Card", "credit": "Credit Card", "crypto": "Crypto"}
# Legacy Stripe orders carry payment_method "card" + a stripe_session_id → reported as credit card.
_PAYMENT_KEY = {"$cond": [{"$and": [{"$eq": ["$payment_method", "card"]}, {"$gt": ["$stripe_session_id", None]}]},
                          "credit", {"$ifNull": ["$payment_method", "etransfer"]}]}


async def _payment_method_stats(since_iso: str) -> list:
    """Paid orders split by payment method — all-time plus the last 30 days."""
    in_window = {"$gte": ["$created_at", since_iso]}
    rows = await db.orders.aggregate([
        {"$match": {"status": {"$in": PAID_STATUSES}}},
        {"$group": {"_id": _PAYMENT_KEY, "orders": {"$sum": 1}, "revenue": {"$sum": "$total"},
                    "orders_30d": {"$sum": {"$cond": [in_window, 1, 0]}},
                    "revenue_30d": {"$sum": {"$cond": [in_window, "$total", 0]}}}},
        {"$sort": {"orders": -1, "_id": 1}},
    ]).to_list(10)
    total = sum(r["orders"] for r in rows) or 1
    return [{"method": r["_id"], "label": PAYMENT_METHOD_LABELS.get(r["_id"], r["_id"]),
             "orders": r["orders"], "revenue": round(r["revenue"], 2),
             "orders_30d": r["orders_30d"], "revenue_30d": round(r["revenue_30d"], 2),
             "share": round(r["orders"] / total * 100, 1)} for r in rows]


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


@router.get("/admin/stats")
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
        "payment_methods": await _payment_method_stats(d30),
        "demand_signals": await _demand_signals(),
    }


# ---------- Label PDFs (admin) ----------
LABEL_PREFIX = f"{APP_NAME}/labels/"

@router.get("/admin/labels")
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


@router.post("/admin/labels/upload")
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
        raise HTTPException(status_code=502, detail="Upload failed") from e
    replaced = bool(await db.files.find_one({"storage_path": path}))
    now = datetime.now(timezone.utc).isoformat()
    await db.files.update_one(
        {"storage_path": path},
        {"$set": {"original_filename": filename, "content_type": "application/pdf",
                  "size": result.get("size", len(data)), "is_deleted": False, "updated_at": now},
         "$setOnInsert": {"id": str(uuid.uuid4()), "created_at": now}},
        upsert=True)
    return {"name": filename, "url_path": f"/api/files/{path}", "replaced": replaced}
