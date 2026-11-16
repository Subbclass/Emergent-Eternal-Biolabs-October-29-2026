"""Re-shoot every live bundle hero in the white studio: AI stack kit composed from the v4 product renders.
Writes backend/bundle_images.json {"version": 1, "entries": [...]} for product_images.migrate_bundle_images(), which
points each bundle (matched by name) at its new hero at startup/deploy. Resumable: bundles already in the manifest are skipped.
Run: python scripts/build_bundle_images.py [--source=https://eternalbiolabs.ca] [--only=Healing] [--force]"""
import asyncio
import json
import re
import sys
import time
from pathlib import Path

import requests

sys.path.insert(0, "/app/backend")
from bundle_ai import _generate_image, _with_retry  # noqa: E402
from core import db  # noqa: E402

MANIFEST = Path("/app/backend/bundle_images.json")
PRODUCT_MANIFEST = Path("/app/backend/product_images_v2.json")
VERSION = 1
ARGS = {a.split("=", 1)[0]: (a.split("=", 1)[1] if "=" in a else True) for a in sys.argv[1:]}
SOURCE = ARGS.get("--source", "https://eternalbiolabs.ca")


def _key(name: str, dosage: str) -> str:
    return re.sub(r"\s+", "", f"{name}|{dosage}".lower())


def v4_lookup() -> dict:
    return {_key(e["name"], e["dosage"]): f"/api/files/{e['path']}" for e in json.loads(PRODUCT_MANIFEST.read_text())["entries"]}


def load_manifest() -> dict:
    if MANIFEST.exists() and not ARGS.get("--force"):
        return json.loads(MANIFEST.read_text())
    return {"version": VERSION, "entries": []}


async def shoot(bundle: dict, refs: dict) -> dict:
    products = []
    for c in bundle["components_detail"]:
        url = refs.get(_key(c["name"], c["dosage"]))
        if not url:
            raise LookupError(f"no v4 render for {c['name']} {c['dosage']}")
        products.append({**c, "image_url": url})
    url = await _with_retry(lambda: _generate_image(bundle["name"], products), "image")
    path = url[len("/api/files/"):]
    rec = await db.files.find_one({"storage_path": path}, {"_id": 0, "size": 1, "content_type": 1})
    return {"name": bundle["name"], "path": path, "size": rec["size"], "content_type": rec["content_type"],
            "components": [f"{c['name']} {c['dosage']}" for c in bundle["components_detail"]],
            "previous_image_url": bundle.get("image_url")}


async def main() -> None:
    refs = v4_lookup()
    manifest = load_manifest()
    done = {e["name"] for e in manifest["entries"]}
    bundles = requests.get(f"{SOURCE}/api/bundles", timeout=30).json()
    only = ARGS.get("--only")
    for b in bundles:
        if b["name"] in done or (only and only.lower() not in b["name"].lower()):
            continue
        t = time.time()
        try:
            entry = await shoot(b, refs)
        except Exception as e:  # noqa: BLE001 — report and keep going; rerun picks up the stragglers
            print(f"FAIL {b['name']}: {e}", flush=True)
            continue
        manifest["entries"].append(entry)
        MANIFEST.write_text(json.dumps(manifest, indent=1))
        print(f"ok {b['name']} -> {entry['path']} ({entry['size'] // 1024}KB, {time.time() - t:.0f}s)", flush=True)
    print("done", len(manifest["entries"]), "/", len(bundles), flush=True)


if __name__ == "__main__":
    asyncio.run(main())
