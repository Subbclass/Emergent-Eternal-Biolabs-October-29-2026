"""Media refresh manifests. Product photos: deterministic white-studio renders (scripts/build_product_images_v3.py);
bundle heroes: AI stack kits shot in the same white studio (scripts/build_bundle_images.py). At startup every record listed
in a manifest is pointed at the manifest version's file once (`image_version`); the previously shown URL is kept in
`image_url_prev`."""
import json
import re
import uuid
from datetime import datetime, timezone
from pathlib import Path

from core import db, logger

PRODUCT_MANIFEST = Path(__file__).with_name("product_images_v2.json")
BUNDLE_MANIFEST = Path(__file__).with_name("bundle_images.json")


def _rx(text: str) -> str:
    return f"^{re.escape(text.strip())}$"


async def _register_file(e: dict, now: str) -> None:
    await db.files.update_one(
        {"storage_path": e["path"]},
        {"$set": {"content_type": e["content_type"], "size": e["size"], "is_deleted": False, "updated_at": now},
         "$setOnInsert": {"id": str(uuid.uuid4()), "original_filename": e["path"].rsplit("/", 1)[-1], "created_at": now}},
        upsert=True)


async def _apply_manifest(manifest_path: Path, collection, match, label: str) -> None:
    if not manifest_path.exists():
        return
    manifest = json.loads(manifest_path.read_text())
    version, entries = manifest["version"], manifest["entries"]
    now = datetime.now(timezone.utc).isoformat()
    applied = 0
    for e in entries:
        doc = await collection.find_one({**match(e), "image_version": {"$ne": version}}, {"_id": 0, "id": 1, "image_url": 1})
        if not doc:
            continue
        await _register_file(e, now)
        await collection.update_one({"id": doc["id"]}, {"$set": {"image_url": f"/api/files/{e['path']}", "image_version": version,
                                                                 "image_url_prev": doc.get("image_url")}})
        applied += 1
    if applied:
        logger.info(f"{label} v{version}: switched {applied} record(s) to the new renders")


async def migrate_product_images_v2() -> None:
    await _apply_manifest(PRODUCT_MANIFEST, db.products, lambda e: {
        "name": {"$regex": _rx(e["name"]), "$options": "i"},
        "dosage": {"$regex": _rx(e.get("dosage", "")), "$options": "i"}}, "Product images")


async def migrate_bundle_images() -> None:
    await _apply_manifest(BUNDLE_MANIFEST, db.bundles, lambda e: {
        "name": {"$regex": _rx(e["name"]), "$options": "i"}}, "Bundle images")
