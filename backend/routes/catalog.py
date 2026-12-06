import uuid
import re
import asyncio
from datetime import datetime, timezone
from typing import List, Optional
from fastapi import APIRouter, HTTPException, Request, Response, Depends, UploadFile, File, Form

import coa
from core import db, logger, EMAIL_RE
from storage import put_object, cached_get_object, MIME_TYPES, APP_NAME, MAX_UPLOAD_BYTES
from studio_render import studio_render_url
from deps import get_current_user, get_optional_user, require_admin, require_super_admin, log_admin_action, base_url_from
from models import (User, Product, ProductCreate, StockAdjust, StudioRenderIn, Review, ReviewCreate, StockAlertCreate, LabResultLinkIn,
                    CoaRecordUpdate, Testimonial)
from emails import send_stock_alert_email

router = APIRouter()

LAB_RESULT_EXTS = {"pdf", "png", "jpg", "jpeg", "webp"}


RESERVING_STATUSES = ("pending", "awaiting_payment")  # placed but not yet paid/verified: stock is held, not decremented


async def pending_reservations() -> dict:
    """product_id -> units held by unpaid orders (bundle lines expanded into their component products)."""
    held: dict = {}
    bundle_cache: dict = {}
    async for o in db.orders.find({"status": {"$in": list(RESERVING_STATUSES)}}, {"_id": 0, "items": 1}):
        for it in o.get("items") or []:
            pid, qty = it.get("product_id", ""), max(1, int(it.get("quantity", 1)))
            if pid.startswith("bundle:"):
                if pid not in bundle_cache:
                    bundle_cache[pid] = await db.bundles.find_one({"id": pid[7:]}, {"_id": 0, "components": 1}) or {}
                for c in bundle_cache[pid].get("components") or []:
                    held[c["product_id"]] = held.get(c["product_id"], 0) + qty * max(1, int(c.get("quantity", 1)))
            else:
                held[pid] = held.get(pid, 0) + qty
    return held


def available_of(doc: dict, held: dict) -> int:
    return max(0, int(doc.get("stock_quantity", 0) or 0) - held.get(doc["id"], 0))


def _with_availability(doc: dict, held: dict) -> dict:
    return {**doc, "available_quantity": available_of(doc, held)}


@router.get("/products", response_model=List[Product])
async def list_products(category: Optional[str] = None, featured: Optional[bool] = None) -> list[Product]:
    query = {}
    if category:
        query["category"] = category
    if isinstance(featured, bool):
        query["featured"] = featured
    docs = await db.products.find(query, {"_id": 0}).sort("created_at", 1).to_list(200)
    held = await pending_reservations()
    return [Product(**_with_availability(d, held)) for d in docs]

@router.get("/products/{product_id}", response_model=Product)
async def get_product(product_id: str) -> Product:
    doc = await db.products.find_one({"id": product_id}, {"_id": 0})
    if not doc:
        raise HTTPException(status_code=404, detail="Product not found")
    return Product(**_with_availability(doc, await pending_reservations()))


# ---------- Variants (same name, different vial size) ----------
def _dosage_value(dosage: str) -> float:
    m = re.search(r"\d+(?:\.\d+)?", dosage or "")
    return float(m.group()) if m else float("inf")


async def _family(product_id: str) -> list[dict]:
    """All products sharing this product's name (itself included), smallest vial first."""
    doc = await db.products.find_one({"id": product_id}, {"_id": 0, "name": 1})
    if not doc:
        raise HTTPException(status_code=404, detail="Product not found")
    siblings = await db.products.find({"name": doc["name"]}, {"_id": 0}).to_list(50)
    return sorted(siblings, key=lambda p: (_dosage_value(p.get("dosage", "")), p.get("price", 0)))


@router.get("/products/{product_id}/variants")
async def product_variants(product_id: str) -> dict:
    family = await _family(product_id)
    count = sum(p.get("rating_count", 0) for p in family)
    avg = round(sum(p.get("rating_avg", 0) * p.get("rating_count", 0) for p in family) / count, 1) if count else 0.0
    return {"variants": [Product(**p).model_dump() for p in family], "rating_avg": avg, "rating_count": count}


# ---------- Stock alerts (notify me when back in stock) ----------
@router.post("/stock-alerts")
async def create_stock_alert(body: StockAlertCreate, user: Optional[User] = Depends(get_optional_user)) -> dict:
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
REVIEW_POINTS = 20

async def recompute_rating(product_id: str) -> None:
    reviews = await db.reviews.find({"product_id": product_id}, {"_id": 0, "rating": 1}).to_list(1000)
    count = len(reviews)
    avg = round(sum(r["rating"] for r in reviews) / count, 1) if count else 0.0
    await db.products.update_one({"id": product_id}, {"$set": {"rating_avg": avg, "rating_count": count}})

def _initials(name: str) -> str:
    """Public display name for reviewers: 'John Smith' → 'J.S.', 'Dan' → 'D.' (full name stays in the DB only)."""
    parts = [p for p in re.split(r"[\s\-]+", (name or "").strip()) if p and p[0].isalpha()]
    if not parts:
        return "Verified Buyer"
    picks = [parts[0]] if len(parts) == 1 else [parts[0], parts[-1]]
    return "".join(f"{p[0].upper()}." for p in picks)


def _public_review(doc: dict) -> Review:
    return Review(**{**doc, "user_name": _initials(doc.get("user_name", ""))})


@router.get("/products/{product_id}/reviews", response_model=List[Review])
async def list_reviews(product_id: str) -> list[Review]:
    ids = [p["id"] for p in await _family(product_id)]
    docs = await db.reviews.find({"product_id": {"$in": ids}}, {"_id": 0}).sort("created_at", -1).to_list(500)
    return [_public_review(d) for d in docs]

async def _has_completed_purchase(user_id: str, product_ids: list[str]) -> bool:
    return bool(await db.orders.find_one({
        "user_id": user_id,
        "items.product_id": {"$in": product_ids},
        "status": "completed",
    }))


@router.get("/products/{product_id}/reviews/eligibility")
async def review_eligibility(product_id: str, user: User = Depends(get_current_user)) -> dict:
    ids = [p["id"] for p in await _family(product_id)]
    eligible = await _has_completed_purchase(user.user_id, ids)
    awarded = bool(await db.review_points_awarded.find_one(
        {"user_id": user.user_id, "product_id": {"$in": ids}}))
    return {"eligible": eligible, "points_awarded": awarded, "points_value": REVIEW_POINTS}


@router.post("/products/{product_id}/reviews")
async def create_review(product_id: str, body: ReviewCreate, user: User = Depends(get_current_user)) -> dict:
    if body.rating < 1 or body.rating > 5:
        raise HTTPException(status_code=400, detail="Rating must be between 1 and 5")
    ids = [p["id"] for p in await _family(product_id)]
    if not await _has_completed_purchase(user.user_id, ids):
        raise HTTPException(status_code=403,
                            detail="You can only review products from a completed order.")
    review = Review(
        id=str(uuid.uuid4()), product_id=product_id, user_id=user.user_id,
        user_name=user.name, rating=body.rating, comment=body.comment.strip()[:1000],
        verified_purchase=True, created_at=datetime.now(timezone.utc).isoformat(),
    )
    # One review per user per product family (all vial sizes): replace existing
    await db.reviews.delete_many({"product_id": {"$in": ids}, "user_id": user.user_id})
    await db.reviews.insert_one(review.model_dump())
    for pid in ids:
        await recompute_rating(pid)
    # Award review points once per user per product family
    points_awarded = 0
    already = await db.review_points_awarded.find_one(
        {"user_id": user.user_id, "product_id": {"$in": ids}})
    if not already:
        await db.review_points_awarded.insert_one({
            "user_id": user.user_id, "product_id": product_id,
            "points": REVIEW_POINTS, "awarded_at": datetime.now(timezone.utc).isoformat()})
        await db.users.update_one({"user_id": user.user_id}, {"$inc": {"points": REVIEW_POINTS}})
        points_awarded = REVIEW_POINTS
    return {**_public_review(review.model_dump()).model_dump(), "points_awarded": points_awarded}

async def _tombstone_import(doc: dict | None) -> None:
    """Remember that an admin removed a curated import so the startup seed never re-adds it."""
    if doc and doc.get("import_key"):
        await db.import_tombstones.update_one({"key": doc["import_key"]}, {"$set": {"key": doc["import_key"]}}, upsert=True)


@router.delete("/products/{product_id}/reviews/{review_id}")
async def delete_review(product_id: str, review_id: str, su: User = Depends(require_super_admin)) -> dict:
    ids = [p["id"] for p in await _family(product_id)]
    doc = await db.reviews.find_one_and_delete({"id": review_id, "product_id": {"$in": ids}})
    if not doc:
        raise HTTPException(status_code=404, detail="Review not found")
    await _tombstone_import(doc)
    for pid in ids:
        await recompute_rating(pid)
    return {"deleted": 1}


# ---------- Testimonials (store-level customer feedback) ----------
@router.get("/testimonials", response_model=list[Testimonial])
async def list_testimonials() -> list[Testimonial]:
    docs = await db.testimonials.find({}, {"_id": 0}).sort("created_at", -1).to_list(200)
    return [Testimonial(**d) for d in docs]


@router.delete("/admin/testimonials/{testimonial_id}")
async def delete_testimonial(testimonial_id: str, su: User = Depends(require_super_admin)) -> dict:
    doc = await db.testimonials.find_one_and_delete({"id": testimonial_id})
    if not doc:
        raise HTTPException(status_code=404, detail="Testimonial not found")
    await _tombstone_import(doc)
    await log_admin_action(su, "Deleted testimonial", f"{doc.get('name', '')} — {doc.get('quote', '')[:60]}")
    return {"deleted": 1}


# ---------- Admin products ----------
async def _studio_render_or_502(name: str, dosage: str) -> str:
    if not name.strip():
        raise HTTPException(status_code=400, detail="A product name is required to render its label")
    try:
        return await studio_render_url(name, dosage)
    except Exception as e:  # noqa: BLE001 — object store / PIL failures surface as one admin-facing error
        logger.error(f"Studio render failed for '{name} {dosage}': {e}")
        raise HTTPException(status_code=503, detail="Could not generate the studio render — try again or upload a photo") from e


@router.post("/admin/products/studio-render")
async def render_product_image(body: StudioRenderIn, admin: User = Depends(require_admin)) -> dict:
    """White-studio product photo (same master scene as every other product) for a name + dosage."""
    return {"image_url": await _studio_render_or_502(body.name, body.dosage)}


COA_FIELDS = ("lab_result_url", "coa_file_url", "purity", "lot_number", "coa_test_date", "coa_lab")


async def _product_data(body: ProductCreate) -> dict:
    data = body.model_dump(exclude=set(COA_FIELDS))  # CoA lives in Admin → Lab Results (coa.py), not on the product form
    data["in_stock"] = data.get("stock_quantity", 0) > 0
    if not data["image_url"].strip():
        data["image_url"] = await _studio_render_or_502(data["name"], data.get("dosage", ""))
        data["image_version"] = 4
    return data


@router.post("/admin/products", response_model=Product)
async def create_product(body: ProductCreate, admin: User = Depends(require_admin)) -> Product:
    data = await _product_data(body)
    product = Product(**data)
    await db.products.insert_one({**product.model_dump(), **{k: data[k] for k in ("image_version",) if k in data}})
    await log_admin_action(admin, "Created product", f"{product.name} {product.dosage}".strip())
    return product

@router.put("/admin/products/{product_id}", response_model=Product)
async def update_product(product_id: str, body: ProductCreate, request: Request, admin: User = Depends(require_admin)) -> Product:
    prev = await db.products.find_one({"id": product_id}, {"_id": 0, "in_stock": 1})
    if not prev:
        raise HTTPException(status_code=404, detail="Product not found")
    data = await _product_data(body)
    await db.products.update_one({"id": product_id}, {"$set": data})
    doc = await db.products.find_one({"id": product_id}, {"_id": 0})
    if data["in_stock"] and not prev.get("in_stock"):
        await notify_stock_alerts(product_id, base_url_from(request))
    await log_admin_action(admin, "Updated product", f"{data.get('name', '')} {data.get('dosage', '')}".strip())
    return Product(**doc)

@router.put("/admin/products/{product_id}/stock", response_model=Product)
async def adjust_stock(product_id: str, body: StockAdjust, request: Request, admin: User = Depends(require_admin)) -> Product:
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
        await notify_stock_alerts(product_id, base_url_from(request))
    await log_admin_action(admin, "Adjusted stock", f"{doc.get('name', '')} {doc.get('dosage', '')}".strip(),
                           f"{current} → {new_qty} units")
    return Product(**doc)

@router.delete("/admin/products/{product_id}")
async def delete_product(product_id: str, admin: User = Depends(require_admin)) -> dict:
    doc = await db.products.find_one({"id": product_id}, {"_id": 0, "name": 1, "dosage": 1})
    result = await db.products.delete_one({"id": product_id})
    if result.deleted_count == 0:
        raise HTTPException(status_code=404, detail="Product not found")
    await db.stock_alerts.delete_many({"product_id": product_id})
    await log_admin_action(admin, "Deleted product", f"{(doc or {}).get('name', product_id)} {(doc or {}).get('dosage', '')}".strip())
    return {"message": "Deleted"}


# ---------- Lab results (CoA archive) ----------
LAB_RESULT_PROJECTION = {"_id": 0, "id": 1, "name": 1, "dosage": 1, "category": 1, "image_url": 1,
                         "lab_result_url": 1, "purity": 1, "lot_number": 1, "coa_test_date": 1, "coa_lab": 1}


def _with_archive(product: dict, archive: list) -> dict:
    newest = archive[0] if archive else None
    return {**product, "lab_result_url": newest["url"] if newest else product.get("lab_result_url"),
            "archive": [{**r, "newest": i == 0} for i, r in enumerate(archive)]}


@router.get("/lab-results")
async def list_lab_results() -> list:
    archives = await coa.archives_by_product()
    products = await db.products.find(
        {"$or": [{"lab_result_url": {"$nin": [None, ""]}}, {"id": {"$in": list(archives)}}]}, LAB_RESULT_PROJECTION
    ).sort("name", 1).to_list(500)
    return [_with_archive(p, archives.get(p["id"], [])) for p in products]


@router.get("/lab-results/{product_id}")
async def get_lab_result(product_id: str) -> dict:
    product = await db.products.find_one({"id": product_id}, LAB_RESULT_PROJECTION)
    if not product:
        raise HTTPException(status_code=404, detail="Product not found")
    archive = await coa.list_records(product_id)
    if not archive and not product.get("lab_result_url"):
        raise HTTPException(status_code=404, detail="No lab results for this product yet")
    return _with_archive(product, archive)


async def _product_label(product_id: str) -> str:
    prod = await db.products.find_one({"id": product_id}, {"_id": 0, "name": 1, "dosage": 1})
    if not prod:
        raise HTTPException(status_code=404, detail="Product not found")
    return f"{prod.get('name', product_id)} {prod.get('dosage', '')}".strip()


@router.post("/admin/products/{product_id}/lab-result")
async def upload_lab_result(product_id: str, file: UploadFile = File(...), test_date: Optional[str] = Form(None),
                            lot_number: Optional[str] = Form(None), lab: Optional[str] = Form(None),
                            purity: Optional[str] = Form(None), admin: User = Depends(require_admin)) -> dict:
    """Adds a NEW certificate to the product's archive (never overwrites); it becomes the active one if newest by test date."""
    label = await _product_label(product_id)
    ext = file.filename.split(".")[-1].lower() if "." in (file.filename or "") else ""
    if ext not in LAB_RESULT_EXTS:
        raise HTTPException(status_code=400, detail="Lab results must be PDF or image files (pdf, png, jpg, webp)")
    data = await file.read()
    if len(data) > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail="File too large (max 10MB)")
    path = f"{APP_NAME}/lab-results/{product_id}/{uuid.uuid4().hex}.{ext}"
    content_type = MIME_TYPES.get(ext, "application/octet-stream")
    try:
        result = await asyncio.to_thread(put_object, path, data, content_type)
    except Exception as e:
        logger.error(f"Lab result upload failed: {e}")
        raise HTTPException(status_code=502, detail="Upload failed") from e
    now = datetime.now(timezone.utc).isoformat()
    await db.files.insert_one({"id": str(uuid.uuid4()), "storage_path": path, "original_filename": file.filename,
                               "content_type": content_type, "size": result.get("size", len(data)),
                               "is_deleted": False, "created_at": now, "updated_at": now})
    record = await coa.add_record(product_id, f"/api/files/{path}", "upload",
                                  {"test_date": test_date, "lot_number": lot_number, "lab": lab, "purity": purity},
                                  original_filename=file.filename)
    await log_admin_action(admin, "Uploaded lab result", label, f"test date {record['test_date']}")
    return {"lab_result_url": record["url"], "record": record, "archive": await coa.list_records(product_id)}


@router.put("/admin/products/{product_id}/lab-result-link")
async def set_lab_result_link(product_id: str, body: LabResultLinkIn, admin: User = Depends(require_admin)) -> dict:
    """Adds an external third-party certificate URL to the product's archive."""
    url = body.url.strip()
    if not url.startswith(("http://", "https://")):
        raise HTTPException(status_code=400, detail="Enter a valid link starting with http:// or https://")
    label = await _product_label(product_id)
    record = await coa.add_record(product_id, url[:800], "link", body.model_dump(exclude={"url"}))
    await log_admin_action(admin, "Linked lab result", label, url[:120])
    return {"lab_result_url": record["url"], "record": record, "archive": await coa.list_records(product_id)}


@router.patch("/admin/coa/{record_id}")
async def update_coa_record(record_id: str, body: CoaRecordUpdate, admin: User = Depends(require_admin)) -> dict:
    rec = await coa.update_record(record_id, body.model_dump(exclude_unset=True))
    if not rec:
        raise HTTPException(status_code=404, detail="Certificate not found")
    await log_admin_action(admin, "Edited lab result", await _product_label(rec["product_id"]), f"test date {rec['test_date']}")
    return rec


@router.delete("/admin/coa/{record_id}")
async def delete_coa_record(record_id: str, admin: User = Depends(require_admin)) -> dict:
    rec = await coa.delete_record(record_id)
    if not rec:
        raise HTTPException(status_code=404, detail="Certificate not found")
    await log_admin_action(admin, "Deleted archived lab result", await _product_label(rec["product_id"]), f"test date {rec['test_date']}")
    return {"removed": True, "archive": await coa.list_records(rec["product_id"])}


@router.delete("/admin/products/{product_id}/lab-result")
async def remove_lab_result(product_id: str, admin: User = Depends(require_admin)) -> dict:
    """Clears the whole archive for a product."""
    label = await _product_label(product_id)
    removed = await coa.delete_all_for_product(product_id)
    await log_admin_action(admin, "Removed lab results", label, f"{removed} certificate(s)")
    return {"removed": True, "count": removed}


# ---------- File upload / serving ----------
@router.post("/admin/upload")
async def upload_file(file: UploadFile = File(...), admin: User = Depends(require_admin)) -> dict:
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
        raise HTTPException(status_code=502, detail="Upload failed") from e
    stored_path = result["path"]
    await db.files.insert_one({
        "id": str(uuid.uuid4()), "storage_path": stored_path,
        "original_filename": file.filename, "content_type": content_type,
        "size": result.get("size"), "is_deleted": False,
        "created_at": datetime.now(timezone.utc).isoformat()
    })
    return {"path": stored_path, "url_path": f"/api/files/{stored_path}"}

@router.get("/files/{path:path}")
async def serve_file(path: str, request: Request, download: int = 0) -> Response:
    record = await db.files.find_one({"storage_path": path, "is_deleted": False}, {"_id": 0})
    if not record:
        raise HTTPException(status_code=404, detail="File not found")
    data, content_type, etag = b"", "application/octet-stream", ""
    try:
        data, content_type, etag = await asyncio.to_thread(cached_get_object, path)
    except Exception as e:
        status = getattr(getattr(e, "response", None), "status_code", None)
        if status == 404:
            raise HTTPException(status_code=404, detail="File not found") from e
        logger.warning(f"Object store read failed for {path}: {e}")
        raise HTTPException(status_code=502, detail="File temporarily unavailable") from e
    media_type = record.get("content_type") or content_type or "application/octet-stream"
    quoted = f'"{etag}"'
    headers = {"Cache-Control": "public, max-age=86400, stale-while-revalidate=604800", "ETag": quoted}
    if request.headers.get("If-None-Match") == quoted:
        return Response(status_code=304, headers=headers)
    if download:
        raw = record.get("original_filename") or path.split("/")[-1]
        filename = re.sub(r"[^A-Za-z0-9._ -]", "_", raw)[:120] or "download"
        headers["Content-Disposition"] = f'attachment; filename="{filename}"'
    return Response(content=data, media_type=media_type, headers=headers)
