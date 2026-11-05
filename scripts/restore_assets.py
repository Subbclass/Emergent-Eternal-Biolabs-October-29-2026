"""Re-upload every locally held asset to the object store (idempotent; never rewrites product image_url).

Used after the Universal Key rotation stranded the old storage namespace: the generated vial renders + label PDFs
live in scripts/output, and anything harvested from a still-warm production cache lives in memory/recovered/.
Run: python scripts/restore_assets.py [--dry-run]
"""
import os
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path

import requests
from dotenv import load_dotenv
from pymongo import MongoClient

load_dotenv("/app/backend/.env")

STORAGE_URL = "https://integrations.emergentagent.com/objstore/api/v1/storage"
APP = "eternal-biolabs"
OUT = Path("/app/scripts/output")
RECOVERED = Path("/app/memory/recovered")
MIME = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp", ".pdf": "application/pdf"}
DRY = "--dry-run" in sys.argv

key = requests.post(f"{STORAGE_URL}/init", json={"emergent_key": os.environ.get("STORAGE_EMERGENT_KEY") or os.environ["EMERGENT_LLM_KEY"]}, timeout=30).json()["storage_key"]
HDR = {"X-Storage-Key": key}
db = MongoClient(os.environ["MONGO_URL"])[os.environ["DB_NAME"]]


def exists(path: str) -> bool:
    return requests.head(f"{STORAGE_URL}/objects/{path}", headers=HDR, timeout=30).status_code == 200


def upload(path: str, local: Path) -> str:
    data = local.read_bytes()
    ctype = MIME[local.suffix.lower()]
    if exists(path):
        return "kept"
    if DRY:
        return f"would upload {len(data) // 1024}KB"
    r = requests.put(f"{STORAGE_URL}/objects/{path}", headers={**HDR, "Content-Type": ctype}, data=data, timeout=120)
    r.raise_for_status()
    db.files.update_one(
        {"storage_path": path},
        {"$set": {"storage_path": path, "content_type": ctype, "size": len(data), "is_deleted": False},
         "$setOnInsert": {"id": str(uuid.uuid4()), "original_filename": local.name,
                          "created_at": datetime.now(timezone.utc).isoformat()}},
        upsert=True)
    return f"uploaded {len(data) // 1024}KB"


def sources() -> list[tuple[str, Path]]:
    out: list[tuple[str, Path]] = []
    out += [(f"{APP}/products/{p.name}", p) for p in sorted(OUT.glob("vials/*.png"))]
    out += [(f"{APP}/labels/{p.name}", p) for p in sorted(OUT.glob("labels_pdf/*.pdf"))]
    if RECOVERED.exists():
        out += [(f"{APP}/{p.parent.name}/{p.name}", p) for p in sorted(RECOVERED.glob("*/*")) if p.suffix.lower() in MIME]
    return out


if __name__ == "__main__":
    counts: dict[str, int] = {}
    for path, local in sources():
        result = upload(path, local)
        counts[result.split(" ")[0]] = counts.get(result.split(" ")[0], 0) + 1
        print(f"{result:>18}  {path}")
    print("summary:", counts)
