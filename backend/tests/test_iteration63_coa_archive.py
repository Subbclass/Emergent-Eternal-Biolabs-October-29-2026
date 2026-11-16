"""Iteration 63 — CoA archive (every certificate kept, newest by test date is active) + bundle image delete."""
from __future__ import annotations

import io
import os
import re
import uuid
from collections.abc import Iterator

import pymongo
import pytest
import requests
from dotenv import load_dotenv

load_dotenv("/app/backend/.env")

with open("/app/frontend/.env") as fh:
    _m = re.search(r"REACT_APP_BACKEND_URL=(\S+)", fh.read())
BASE = _m.group(1).rstrip("/")
API = f"{BASE}/api"
ADMIN_H = {"Authorization": "Bearer general_test_session_token_001"}
BUYER_H = {"Authorization": "Bearer buyer_test_session_token_001"}
PNG = bytes.fromhex("89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c4890000000d49444154789c636000020000050001"
                    "0d0a2db40000000049454e44ae426082")


@pytest.fixture(scope="module")
def db() -> pymongo.database.Database:
    return pymongo.MongoClient(os.environ["MONGO_URL"])[os.environ["DB_NAME"]]


@pytest.fixture(scope="module")
def product(db: pymongo.database.Database) -> Iterator[dict]:
    """A throwaway product so the shared catalog's archives are untouched."""
    pid = f"test-coa-{uuid.uuid4().hex[:8]}"
    db.products.insert_one({"id": pid, "name": "CoA Test Peptide", "dosage": "5mg", "category": "Repair & Recovery", "price": 50.0,
                            "image_url": "/api/files/eternal-biolabs/products/bpc-157-10mg.png", "description": "t", "in_stock": True,
                            "stock_quantity": 5, "featured": False, "lab_result_url": None, "created_at": "2026-01-01T00:00:00+00:00"})
    yield {"id": pid}
    db.coa_records.delete_many({"product_id": pid})
    db.products.delete_one({"id": pid})


def _upload(pid: str, name: str, **meta: str) -> requests.Response:
    return requests.post(f"{API}/admin/products/{pid}/lab-result", headers=ADMIN_H, timeout=30,
                         files={"file": (name, io.BytesIO(PNG), "image/png")}, data=meta)


def _detail(pid: str) -> dict:
    r = requests.get(f"{API}/lab-results/{pid}", timeout=15)
    assert r.status_code == 200, r.text
    return r.json()


class TestArchive:
    def test_no_results_yet_is_404(self, product: dict) -> None:
        assert requests.get(f"{API}/lab-results/{product['id']}", timeout=15).status_code == 404

    def test_upload_requires_admin(self, product: dict) -> None:
        r = requests.post(f"{API}/admin/products/{product['id']}/lab-result", headers=BUYER_H, timeout=30,
                          files={"file": ("a.png", io.BytesIO(PNG), "image/png")})
        assert r.status_code == 403

    def test_first_upload_becomes_active_and_syncs_product(self, product: dict, db: pymongo.database.Database) -> None:
        r = _upload(product["id"], "coa-june.png", test_date="2026-06-01", lot_number="L-JUN", lab="Janoshik", purity="99.1%")
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["record"]["test_date"] == "2026-06-01" and body["record"]["source"] == "upload"
        assert "/lab-results/" in body["lab_result_url"] and body["lab_result_url"].endswith(".png")
        prod = db.products.find_one({"id": product["id"]}, {"_id": 0})
        assert prod["lab_result_url"] == body["lab_result_url"]
        assert prod["lot_number"] == "L-JUN" and prod["coa_lab"] == "Janoshik" and prod["purity"] == "99.1%" and prod["coa_test_date"] == "2026-06-01"
        assert requests.get(BASE + body["lab_result_url"], timeout=30).status_code == 200

    def test_newer_upload_is_newest_and_older_stays_archived(self, product: dict, db: pymongo.database.Database) -> None:
        r = _upload(product["id"], "coa-sept.png", test_date="2026-09-15", lot_number="L-SEP", purity="99.6%")
        assert r.status_code == 200, r.text
        d = _detail(product["id"])
        assert [a["test_date"] for a in d["archive"]] == ["2026-09-15", "2026-06-01"]
        assert d["archive"][0]["newest"] and not d["archive"][1]["newest"]
        assert d["lab_result_url"] == d["archive"][0]["url"]
        assert d["archive"][0]["url"] != d["archive"][1]["url"], "uploads must never overwrite each other"
        assert db.products.find_one({"id": product["id"]})["lot_number"] == "L-SEP"

    def test_older_dated_link_is_archived_but_not_active(self, product: dict) -> None:
        r = requests.put(f"{API}/admin/products/{product['id']}/lab-result-link", headers=ADMIN_H, timeout=15,
                         json={"url": "https://janoshik.com/tests/12345", "test_date": "2026-03-10", "lab": "Janoshik"})
        assert r.status_code == 200, r.text
        d = _detail(product["id"])
        assert [a["test_date"] for a in d["archive"]] == ["2026-09-15", "2026-06-01", "2026-03-10"]
        assert d["archive"][2]["source"] == "link" and d["lab_result_url"].endswith(".png")

    def test_listing_includes_archive_and_free_text_dates_normalise(self, product: dict) -> None:
        rows = {r["id"]: r for r in requests.get(f"{API}/lab-results", timeout=15).json()}
        assert len(rows[product["id"]]["archive"]) == 3
        r = requests.put(f"{API}/admin/products/{product['id']}/lab-result-link", headers=ADMIN_H, timeout=15,
                         json={"url": "https://janoshik.com/tests/999", "test_date": "Oct 2, 2025"})
        assert r.status_code == 200 and r.json()["record"]["test_date"] == "2025-10-02"

    def test_edit_date_reorders_archive(self, product: dict, db: pymongo.database.Database) -> None:
        d = _detail(product["id"])
        oldest = d["archive"][-1]
        r = requests.patch(f"{API}/admin/coa/{oldest['id']}", headers=ADMIN_H, json={"test_date": "2026-12-01", "purity": "99.9%"}, timeout=15)
        assert r.status_code == 200, r.text
        d2 = _detail(product["id"])
        assert d2["archive"][0]["id"] == oldest["id"] and d2["archive"][0]["newest"]
        assert d2["lab_result_url"] == "https://janoshik.com/tests/999"
        assert db.products.find_one({"id": product["id"]})["purity"] == "99.9%"
        assert requests.patch(f"{API}/admin/coa/{oldest['id']}", headers=BUYER_H, json={"purity": "1%"}, timeout=15).status_code == 403

    def test_delete_newest_promotes_next(self, product: dict, db: pymongo.database.Database) -> None:
        d = _detail(product["id"])
        newest = d["archive"][0]
        r = requests.delete(f"{API}/admin/coa/{newest['id']}", headers=ADMIN_H, timeout=15)
        assert r.status_code == 200 and len(r.json()["archive"]) == 3
        d2 = _detail(product["id"])
        assert d2["archive"][0]["test_date"] == "2026-09-15" and d2["archive"][0]["newest"]
        assert db.products.find_one({"id": product["id"]})["lab_result_url"] == d2["archive"][0]["url"]
        assert requests.delete(f"{API}/admin/coa/{newest['id']}", headers=ADMIN_H, timeout=15).status_code == 404

    def test_delete_uploaded_record_retires_file(self, product: dict, db: pymongo.database.Database) -> None:
        d = _detail(product["id"])
        june = next(a for a in d["archive"] if a["test_date"] == "2026-06-01")
        path = june["url"][len("/api/files/"):]
        assert requests.delete(f"{API}/admin/coa/{june['id']}", headers=ADMIN_H, timeout=15).status_code == 200
        assert db.files.find_one({"storage_path": path})["is_deleted"] == True  # noqa: E712 — stored flag must be the boolean
        assert requests.get(BASE + june["url"], timeout=30).status_code == 404

    def test_remove_all_clears_product(self, product: dict, db: pymongo.database.Database) -> None:
        r = requests.delete(f"{API}/admin/products/{product['id']}/lab-result", headers=ADMIN_H, timeout=15)
        assert r.status_code == 200 and r.json()["count"] == 2
        assert db.products.find_one({"id": product["id"]})["lab_result_url"] == None  # noqa: E711 — cleared field must be null
        assert db.coa_records.count_documents({"product_id": product["id"]}) == 0
        assert requests.get(f"{API}/lab-results/{product['id']}", timeout=15).status_code == 404


class TestBundleImageDelete:
    @pytest.fixture
    def bundle(self, db: pymongo.database.Database) -> Iterator[dict]:
        pid = requests.get(f"{API}/products", timeout=15).json()[0]["id"]
        r = requests.post(f"{API}/admin/bundles", headers=ADMIN_H, timeout=15,
                          json={"name": "Img Delete Test", "description": "", "image_url": "/api/files/eternal-biolabs/bundles/test-only.png",
                                "pricing_mode": "percent", "percent_off": 5, "bundle_price": 0, "is_active": False,
                                "components": [{"product_id": pid, "quantity": 1}]})
        assert r.status_code == 200, r.text
        bid = r.json()["id"]
        db.files.insert_one({"id": str(uuid.uuid4()), "storage_path": "eternal-biolabs/bundles/test-only.png", "is_deleted": False, "content_type": "image/png", "size": 1})
        yield {"id": bid}
        db.bundles.delete_one({"id": bid})
        db.files.delete_one({"storage_path": "eternal-biolabs/bundles/test-only.png"})

    def test_delete_image_clears_url_and_retires_unreferenced_file(self, bundle: dict, db: pymongo.database.Database) -> None:
        assert requests.delete(f"{API}/admin/bundles/{bundle['id']}/image", headers=BUYER_H, timeout=15).status_code == 403
        r = requests.delete(f"{API}/admin/bundles/{bundle['id']}/image", headers=ADMIN_H, timeout=15)
        assert r.status_code == 200 and r.json()["image_url"] == None  # noqa: E711
        assert db.bundles.find_one({"id": bundle["id"]})["image_url"] == None  # noqa: E711
        assert db.files.find_one({"storage_path": "eternal-biolabs/bundles/test-only.png"})["is_deleted"] == True  # noqa: E712
        assert requests.delete(f"{API}/admin/bundles/does-not-exist/image", headers=ADMIN_H, timeout=15).status_code == 404
