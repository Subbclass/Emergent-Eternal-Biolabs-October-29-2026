"""CoA archive — every certificate ever added for a product is kept; the newest (by test date) is the active one
that products.lab_result_url / purity / lot / lab mirror for the product page, SEO and AEO feeds."""
import re
import uuid
from datetime import datetime, timezone
from typing import Optional

from core import db, logger

DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_DATE_FORMATS = ("%Y-%m-%d", "%b %d, %Y", "%B %d, %Y", "%d %b %Y", "%d %B %Y", "%m/%d/%Y", "%Y/%m/%d", "%b %Y", "%B %Y")
SORT = [("test_date", -1), ("created_at", -1)]
PUBLIC_FIELDS = {"_id": 0, "id": 1, "product_id": 1, "url": 1, "source": 1, "test_date": 1, "lot_number": 1, "lab": 1,
                 "purity": 1, "original_filename": 1, "created_at": 1}


def normalize_date(value: Optional[str]) -> str:
    """Admins type dates many ways; archive ordering needs YYYY-MM-DD. Unparseable/blank → today."""
    text = (value or "").strip()
    if DATE_RE.match(text):
        return text
    for fmt in _DATE_FORMATS:
        try:
            return datetime.strptime(text, fmt).strftime("%Y-%m-%d")
        except ValueError:
            continue
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def clean(value: Optional[str], limit: int = 120) -> Optional[str]:
    text = (value or "").strip()
    return text[:limit] or None


async def add_record(product_id: str, url: str, source: str, meta: dict, original_filename: Optional[str] = None) -> dict:
    """meta: test_date / lot_number / lab / purity (all optional)."""
    record = {"id": str(uuid.uuid4()), "product_id": product_id, "url": url, "source": source,
              "test_date": normalize_date(meta.get("test_date")), "lot_number": clean(meta.get("lot_number")),
              "lab": clean(meta.get("lab")), "purity": clean(meta.get("purity"), 40),
              "original_filename": clean(original_filename, 200), "created_at": datetime.now(timezone.utc).isoformat()}
    await db.coa_records.insert_one(record)
    record.pop("_id", None)
    await sync_product(product_id)
    return record


async def list_records(product_id: str) -> list:
    return await db.coa_records.find({"product_id": product_id}, PUBLIC_FIELDS).sort(SORT).to_list(200)


async def archives_by_product() -> dict:
    out: dict = {}
    async for rec in db.coa_records.find({}, PUBLIC_FIELDS).sort(SORT):
        out.setdefault(rec["product_id"], []).append(rec)
    return out


async def sync_product(product_id: str) -> Optional[dict]:
    """Mirror the newest record onto the product; None (and cleared fields) when the archive is empty."""
    newest = await db.coa_records.find_one({"product_id": product_id}, PUBLIC_FIELDS, sort=SORT)
    if newest:
        fields = {"lab_result_url": newest["url"], "coa_test_date": newest["test_date"]}
        for src, dst in (("lot_number", "lot_number"), ("lab", "coa_lab"), ("purity", "purity")):
            if newest.get(src):
                fields[dst] = newest[src]
        await db.products.update_one({"id": product_id}, {"$set": fields})
    else:
        await db.products.update_one({"id": product_id}, {"$set": {"lab_result_url": None}})
    return newest


async def update_record(record_id: str, changes: dict) -> Optional[dict]:
    fields = {}
    if "test_date" in changes:
        fields["test_date"] = normalize_date(changes["test_date"])
    for key, limit in (("lot_number", 120), ("lab", 120), ("purity", 40)):
        if key in changes:
            fields[key] = clean(changes[key], limit)
    if not fields:
        return await db.coa_records.find_one({"id": record_id}, PUBLIC_FIELDS)
    rec = await db.coa_records.find_one_and_update({"id": record_id}, {"$set": fields}, projection=PUBLIC_FIELDS, return_document=True)
    if rec:
        await sync_product(rec["product_id"])
    return rec


async def delete_record(record_id: str) -> Optional[dict]:
    rec = await db.coa_records.find_one_and_delete({"id": record_id}, projection=PUBLIC_FIELDS)
    if not rec:
        return None
    if rec["source"] == "upload" and rec["url"].startswith("/api/files/"):
        path = rec["url"][len("/api/files/"):].split("?")[0]
        if not await db.coa_records.count_documents({"url": {"$regex": f"^/api/files/{re.escape(path)}"}}, limit=1):
            await db.files.update_one({"storage_path": path}, {"$set": {"is_deleted": True}})
    await sync_product(rec["product_id"])
    return rec


async def delete_all_for_product(product_id: str) -> int:
    ids = [r["id"] async for r in db.coa_records.find({"product_id": product_id}, {"_id": 0, "id": 1})]
    for rid in ids:
        await delete_record(rid)
    await db.products.update_one({"id": product_id}, {"$set": {"lab_result_url": None}})
    return len(ids)


async def migrate_legacy_lab_results() -> None:
    """One record per product that still only has the old single lab_result_url (idempotent, runs at startup)."""
    cursor = db.products.find({"lab_result_url": {"$nin": [None, ""]}},
                              {"_id": 0, "id": 1, "lab_result_url": 1, "coa_test_date": 1, "lot_number": 1, "coa_lab": 1, "purity": 1})
    created = 0
    async for p in cursor:
        if await db.coa_records.count_documents({"product_id": p["id"]}, limit=1):
            continue
        url = p["lab_result_url"]
        await db.coa_records.insert_one({
            "id": str(uuid.uuid4()), "product_id": p["id"], "url": url,
            "source": "link" if url.startswith("http") else "upload",
            "test_date": normalize_date(p.get("coa_test_date")), "lot_number": clean(p.get("lot_number")),
            "lab": clean(p.get("coa_lab")), "purity": clean(p.get("purity"), 40), "original_filename": None,
            "created_at": datetime.now(timezone.utc).isoformat()})
        created += 1
    if created:
        logger.info(f"CoA archive: migrated {created} legacy lab result(s)")
