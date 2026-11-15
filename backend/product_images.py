"""Product photo refresh (deterministic white-marble renders, scripts/build_product_images_v3.py).
At startup every product listed in the manifest is pointed at the render for the manifest's version once
(`image_version` on the product); the previously shown URL is kept in `image_url_prev`."""
import json
import re
import uuid
from datetime import datetime, timezone
from pathlib import Path

from core import db, logger

MANIFEST = Path(__file__).with_name("product_images_v2.json")


def _rx(text: str) -> str:
    return re.escape(text.strip())


async def migrate_product_images_v2() -> None:
    if not MANIFEST.exists():
        return
    manifest = json.loads(MANIFEST.read_text())
    version, entries = manifest["version"], manifest["entries"]
    now = datetime.now(timezone.utc).isoformat()
    applied = 0
    for e in entries:
        prod = await db.products.find_one(
            {"name": {"$regex": f"^{_rx(e['name'])}$", "$options": "i"},
             "dosage": {"$regex": f"^{_rx(e.get('dosage', ''))}$", "$options": "i"},
             "image_version": {"$ne": version}},
            {"_id": 0, "id": 1, "image_url": 1})
        if not prod:
            continue
        await db.files.update_one(
            {"storage_path": e["path"]},
            {"$set": {"content_type": e["content_type"], "size": e["size"], "is_deleted": False, "updated_at": now},
             "$setOnInsert": {"id": str(uuid.uuid4()), "original_filename": f"{e['slug']}.jpg", "created_at": now}},
            upsert=True)
        await db.products.update_one({"id": prod["id"]}, {"$set": {"image_url": f"/api/files/{e['path']}", "image_version": version,
                                                                  "image_url_prev": prod.get("image_url")}})
        applied += 1
    if applied:
        logger.info(f"Product images v{version}: switched {applied} product(s) to the new renders")
