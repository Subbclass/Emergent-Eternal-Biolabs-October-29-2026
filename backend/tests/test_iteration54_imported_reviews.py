"""Iteration 54 — imported customer feedback (sister-store harvest).
   Single test class on purpose: xdist loadscope keeps it on one worker so the two destructive
   delete/reseed cases cannot race the count assertions.
   * Startup seed inserts 6 product reviews + 19 store testimonials exactly once (import_key idempotency),
     every one 5★ / verified_purchase, no brand or source leaks in anything the public API returns.
   * Product rating_avg / rating_count reflect the imports; GET /testimonials is public; DELETE is super-admin only.
"""
from __future__ import annotations

import os
import re
import subprocess
import sys

import pymongo
import pytest
import requests
from dotenv import load_dotenv

load_dotenv("/app/backend/.env")
sys.path.insert(0, "/app/backend")

with open("/app/frontend/.env") as fh:
    _m = re.search(r"REACT_APP_BACKEND_URL=(\S+)", fh.read())
API = f"{_m.group(1).rstrip('/')}/api"
ADMIN_H = {"Authorization": f"Bearer {os.environ['TEST_ADMIN_SESSION_TOKEN']}"}
SUPER_H = {"Authorization": f"Bearer {os.environ['TEST_SUPERADMIN_SESSION_TOKEN']}"}
LEAKS = re.compile(r"red ?fox|redfox|instagram|@\w+", re.IGNORECASE)


@pytest.fixture(scope="module")
def db() -> pymongo.database.Database:
    return pymongo.MongoClient(os.environ["MONGO_URL"])[os.environ["DB_NAME"]]


def reseed() -> None:
    """Run the startup seeder in a fresh process (motor client is bound to the server's loop)."""
    subprocess.run([sys.executable, "-c", "import asyncio; from imported_reviews import seed_imported_reviews; asyncio.run(seed_imported_reviews())"],
                   cwd="/app/backend", check=True, timeout=60)


@pytest.fixture(scope="module")
def data() -> tuple[list[dict], list[dict]]:
    from imported_reviews import PRODUCT_REVIEWS, TESTIMONIALS
    return PRODUCT_REVIEWS, TESTIMONIALS


class TestImportedFeedback:
    def test_counts_and_keys_unique(self, data: tuple[list[dict], list[dict]]) -> None:
        reviews, testimonials = data
        assert len(reviews) == 6 and len(testimonials) == 19
        keys = [r["key"] for r in reviews] + [t["key"] for t in testimonials]
        assert len(keys) == len(set(keys))

    def test_no_brand_or_handle_leaks(self, data: tuple[list[dict], list[dict]]) -> None:
        reviews, testimonials = data
        for text in [r["comment"] for r in reviews] + [t["quote"] for t in testimonials]:
            assert not re.search(r"red ?fox|@\w+|you guys", text, re.IGNORECASE), text

    def test_no_personal_use_language(self, data: tuple[list[dict], list[dict]]) -> None:
        reviews, testimonials = data
        banned = re.compile(r"\b(I take|taking|I took|dosing|dosed myself|my (shoulder|hair|skin|sleep)|sex drive|results I can feel)\b", re.IGNORECASE)
        for text in [r["comment"] for r in reviews] + [t["quote"] for t in testimonials]:
            assert not banned.search(text), text

    def test_every_review_targets_a_product_we_carry(self, db: pymongo.database.Database, data: tuple[list[dict], list[dict]]) -> None:
        for r in data[0]:
            name, dosage = r["product"]
            assert db.products.find_one({"name": name, "dosage": dosage}), f"{name} {dosage} not in catalog"

    # ---- seeded reviews ----
    def test_all_six_reviews_present_once(self, db: pymongo.database.Database, data: tuple[list[dict], list[dict]]) -> None:
        for r in data[0]:
            assert db.reviews.count_documents({"import_key": r["key"]}) == 1, r["key"]
        assert db.reviews.count_documents({"source": "imported"}) == 6

    def test_seed_is_idempotent(self, db: pymongo.database.Database) -> None:
        before = (db.reviews.count_documents({"source": "imported"}), db.testimonials.count_documents({"source": "imported"}))
        reseed()
        after = (db.reviews.count_documents({"source": "imported"}), db.testimonials.count_documents({"source": "imported"}))
        assert before == after == (6, 19)

    def test_imported_review_shape(self, db: pymongo.database.Database) -> None:
        for doc in db.reviews.find({"source": "imported"}):
            assert doc["rating"] == 5
            assert doc["verified_purchase"]
            assert doc["user_id"].startswith("user_")
            assert doc["location"] and doc["comment"]
            assert doc["created_at"] < "2099" and len(doc["created_at"]) > 19

    def test_pt141_rating_recomputed_from_two_reviews(self, db: pymongo.database.Database) -> None:
        pt = db.products.find_one({"name": "PT-141 (Bremelanotide)", "dosage": "10mg"})
        assert pt["rating_count"] >= 2
        assert pt["rating_avg"] == 5.0

    def test_pt141_public_reviews_show_initials_verified_and_no_source(self, db: pymongo.database.Database) -> None:
        pt = db.products.find_one({"name": "PT-141 (Bremelanotide)", "dosage": "10mg"})
        r = requests.get(f"{API}/products/{pt['id']}/reviews", timeout=15)
        assert r.status_code == 200
        imported = [x for x in r.json() if x["user_name"] in ("D.", "R.")]
        assert {x["user_name"] for x in imported} == {"D.", "R."}  # initials only, never the stored first name
        for x in imported:
            assert x["verified_purchase"]
            assert x["location"]
            assert "source" not in x
            assert "import_key" not in x

    def test_reviewer_names_are_initials_only(self, db: pymongo.database.Database) -> None:
        from routes.catalog import _initials
        assert _initials("John Smith") == "J.S."
        assert _initials("Dan") == "D."
        assert _initials("mary anne o'neil") == "M.O."
        assert _initials("Jean-Luc Picard") == "J.P."
        assert _initials("  ") == "Verified Buyer"
        pid = db.reviews.find_one({"import_key": "pt141-dan"})["product_id"]
        body = requests.get(f"{API}/products/{pid}/reviews", timeout=15).text
        assert "Dan" not in body and "Ray" not in body
        assert db.reviews.find_one({"import_key": "pt141-dan"})["user_name"] == "Dan"  # DB keeps the real name

    def test_public_products_endpoint_shows_counts(self) -> None:
        r = requests.get(f"{API}/products", timeout=15)
        assert r.status_code == 200
        by_name = {}
        for p in r.json():
            by_name.setdefault(p["name"], 0)
            by_name[p["name"]] += p.get("rating_count", 0)
        for name in ("AOD", "Tirzepatide", "Melanotan II", "Selank", "PT-141 (Bremelanotide)"):
            assert by_name.get(name, 0) >= 1, name

    def test_review_api_never_leaks_source(self, db: pymongo.database.Database) -> None:
        pid = db.reviews.find_one({"source": "imported"})["product_id"]
        body = requests.get(f"{API}/products/{pid}/reviews", timeout=15).text
        assert not re.search(r"red ?fox|import|\"source\"", body, re.IGNORECASE)

    # ---- testimonials ----
    def test_public_list_shape(self) -> None:
        r = requests.get(f"{API}/testimonials", timeout=15)
        assert r.status_code == 200
        items = r.json()
        assert len(items) >= 19
        for t in items:
            assert set(t) == {"id", "name", "location", "rating", "quote", "created_at"}
            assert t["rating"] == 5
            assert t["quote"] and t["name"]

    def test_public_list_has_no_brand_or_handle_leaks(self) -> None:
        for t in requests.get(f"{API}/testimonials", timeout=15).json():
            assert not LEAKS.search(t["quote"]), t["quote"]
            assert not LEAKS.search(t["name"]), t["name"]

    def test_public_list_is_newest_first_and_dates_are_spread(self) -> None:
        dates = [t["created_at"] for t in requests.get(f"{API}/testimonials", timeout=15).json()]
        assert dates == sorted(dates, reverse=True)
        assert len({d[:10] for d in dates}) >= 15, "dates should be spread out, not clustered"

    def test_delete_requires_super_admin(self, db: pymongo.database.Database) -> None:
        tid = db.testimonials.find_one({"source": "imported"})["id"]
        assert requests.delete(f"{API}/admin/testimonials/{tid}", timeout=15).status_code == 401
        assert requests.delete(f"{API}/admin/testimonials/{tid}", headers=ADMIN_H, timeout=15).status_code == 403
        assert db.testimonials.find_one({"id": tid}), "forbidden delete must leave the testimonial in place"

    def test_super_admin_delete_sticks_across_reseed(self, db: pymongo.database.Database) -> None:
        doc = db.testimonials.find_one({"import_key": "jayden-h"})
        r = requests.delete(f"{API}/admin/testimonials/{doc['id']}", headers=SUPER_H, timeout=15)
        assert r.status_code == 200 and r.json() == {"deleted": 1}
        assert not db.testimonials.find_one({"import_key": "jayden-h"})
        assert requests.delete(f"{API}/admin/testimonials/{doc['id']}", headers=SUPER_H, timeout=15).status_code == 404
        assert db.import_tombstones.find_one({"key": "jayden-h"})
        try:
            reseed()  # a redeploy must NOT resurrect an admin-removed entry
            assert db.testimonials.count_documents({"import_key": "jayden-h"}) == 0
        finally:
            db.import_tombstones.delete_one({"key": "jayden-h"})
            reseed()
            assert db.testimonials.count_documents({"import_key": "jayden-h"}) == 1

    def test_deleting_imported_review_sticks_across_reseed(self, db: pymongo.database.Database) -> None:
        doc = db.reviews.find_one({"import_key": "pt141-ray"})
        pid = doc["product_id"]
        r = requests.delete(f"{API}/products/{pid}/reviews/{doc['id']}", headers=SUPER_H, timeout=15)
        assert r.status_code == 200
        try:
            reseed()
            assert db.reviews.count_documents({"import_key": "pt141-ray"}) == 0
            assert db.products.find_one({"id": pid})["rating_count"] == 1
        finally:
            db.import_tombstones.delete_one({"key": "pt141-ray"})
            reseed()
            assert db.reviews.count_documents({"import_key": "pt141-ray"}) == 1
            assert db.products.find_one({"id": pid})["rating_count"] == 2
