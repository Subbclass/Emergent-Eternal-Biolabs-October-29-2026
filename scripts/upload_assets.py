"""Upload generated vial images + label PDFs to object storage and update product image_url."""
import os, uuid, requests
from datetime import datetime, timezone
from pymongo import MongoClient
from dotenv import load_dotenv

load_dotenv('/app/backend/.env')

STORAGE_URL = "https://integrations.emergentagent.com/objstore/api/v1/storage"
APP_NAME = "eternal-biolabs"
OUT = '/app/scripts/output'

key = requests.post(f"{STORAGE_URL}/init", json={"emergent_key": os.environ.get("STORAGE_EMERGENT_KEY") or os.environ["EMERGENT_LLM_KEY"]}, timeout=30).json()["storage_key"]
client = MongoClient(os.environ['MONGO_URL'])
db = client[os.environ['DB_NAME']]


def put(path, data, ctype):
    r = requests.put(f"{STORAGE_URL}/objects/{path}", headers={"X-Storage-Key": key, "Content-Type": ctype}, data=data, timeout=120)
    r.raise_for_status()
    return r.json()["path"]


def register(stored_path, filename, ctype, size):
    db.files.update_one(
        {"storage_path": stored_path},
        {"$set": {"storage_path": stored_path, "original_filename": filename,
                  "content_type": ctype, "size": size, "is_deleted": False,
                  "created_at": datetime.now(timezone.utc).isoformat()},
         "$setOnInsert": {"id": str(uuid.uuid4())}},
        upsert=True)


rows = [l.strip().split('\t') for l in open(f'{OUT}/manifest.txt') if l.strip()]
for pid, slug, vial in rows:
    img = open(f'{OUT}/vials/{slug}.png', 'rb').read()
    p1 = put(f"{APP_NAME}/products/{slug}.png", img, "image/png")
    register(p1, f"{slug}.png", "image/png", len(img))

    pdf = open(f'{OUT}/labels_pdf/{slug}.pdf', 'rb').read()
    p2 = put(f"{APP_NAME}/labels/{slug}.pdf", pdf, "application/pdf")
    register(p2, f"{slug}.pdf", "application/pdf", len(pdf))

    res = db.products.update_one({"id": pid}, {"$set": {"image_url": f"/api/files/{p1}"}})
    print(f"{slug}: img={p1} matched={res.matched_count}")

allpdf = open(f'{OUT}/labels_pdf/ALL_LABELS.pdf', 'rb').read()
pa = put(f"{APP_NAME}/labels/ALL_LABELS.pdf", allpdf, "application/pdf")
register(pa, "ALL_LABELS.pdf", "application/pdf", len(allpdf))
print(f"ALL_LABELS: /api/files/{pa} ({len(allpdf)//1024}KB)")
print("Done")
