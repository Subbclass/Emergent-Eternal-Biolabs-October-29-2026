"""Iteration 47 — Product variants (same-name family grouping) + family reviews."""
import os
import uuid
from datetime import datetime, timezone
from typing import Iterator, List

import pymongo
import pytest
import requests

BASE_URL: str = os.environ.get("REACT_APP_BACKEND_URL", "").rstrip("/")
BUYER_TOKEN: str = os.environ.get("BUYER_TEST_TOKEN", "buyer_test_session_token_001")
BUYER_USER_ID: str = "test-buyer-001"

# MOTS-c family (3 sizes) — ordered 10mg, 20mg, 40mg
MOTS_10 = "9c0993a0-0d8d-4448-84d9-a4c624fe8666"
MOTS_20 = "62268e6d-cb2e-4d8f-8b3a-79a809b7b778"
MOTS_40 = "ad214fa0-9a62-468c-9130-ff9f24702962"
MOTS_FAMILY: List[str] = [MOTS_10, MOTS_20, MOTS_40]

BPC_157 = "dd1ebcfb-f850-4d5d-b09a-d6692a135acd"  # single-size
WATER_3 = "241cc0a2-16ee-4ddb-8d79-78df7d60e030"
WATER_10 = "bf1fb866-4c4a-4968-a7c0-4b8aa7df00f9"
WATER_30 = "ade9c3c8-d314-49ef-a6bf-7430ce19968a"


def _db() -> pymongo.database.Database:
    return pymongo.MongoClient(os.environ["MONGO_URL"])[os.environ["DB_NAME"]]


@pytest.fixture(scope="module")
def api() -> requests.Session:
    s = requests.Session()
    s.headers.update({"Content-Type": "application/json"})
    return s


@pytest.fixture(scope="module")
def buyer() -> requests.Session:
    s = requests.Session()
    s.headers.update({"Content-Type": "application/json",
                      "Authorization": f"Bearer {BUYER_TOKEN}"})
    return s


# ---------- /variants endpoint ----------
class TestVariantsEndpoint:
    def test_variants_from_small_id(self, api: requests.Session) -> None:
        r = api.get(f"{BASE_URL}/api/products/{MOTS_10}/variants")
        assert r.status_code == 200
        body = r.json()
        variants = body["variants"]
        assert len(variants) == 3
        dosages = [v["dosage"] for v in variants]
        assert dosages == ["10mg", "20mg", "40mg"]
        assert "rating_avg" in body
        assert isinstance(body["rating_count"], int)

    def test_variants_from_middle_id_same_result(self, api: requests.Session) -> None:
        r = api.get(f"{BASE_URL}/api/products/{MOTS_40}/variants")
        assert r.status_code == 200
        ids = [v["id"] for v in r.json()["variants"]]
        assert ids == MOTS_FAMILY

    def test_variants_single_size_product(self, api: requests.Session) -> None:
        r = api.get(f"{BASE_URL}/api/products/{BPC_157}/variants")
        assert r.status_code == 200
        v = r.json()["variants"]
        assert len(v) == 1
        assert v[0]["id"] == BPC_157

    def test_variants_bacteriostatic_water_ml_sort(self, api: requests.Session) -> None:
        r = api.get(f"{BASE_URL}/api/products/{WATER_10}/variants")
        assert r.status_code == 200
        dosages = [v["dosage"] for v in r.json()["variants"]]
        assert dosages == ["3mL", "10mL", "30mL"]

    def test_variants_unknown_id_404(self, api: requests.Session) -> None:
        r = api.get(f"{BASE_URL}/api/products/not-a-real-id/variants")
        assert r.status_code == 404

    def test_variants_parses_unusual_dosages(self, api: requests.Session) -> None:
        """HCG '5000IU' and 'CJC-1295 ... 5mg + 5mg' should not blow up _dosage_value."""
        docs = _db().products.find({"$or": [{"dosage": {"$regex": "IU"}},
                                            {"dosage": {"$regex": r"\+"}}]},
                                   {"_id": 0, "id": 1}).limit(3)
        tested = 0
        for d in docs:
            r = api.get(f"{BASE_URL}/api/products/{d['id']}/variants")
            assert r.status_code == 200
            tested += 1
        assert tested >= 1


# ---------- Family reviews listing ----------
class TestFamilyReviewsList:
    @pytest.fixture
    def seeded_review(self) -> Iterator[dict]:
        db = _db()
        rid = str(uuid.uuid4())
        uid = f"TEST-fam-{uuid.uuid4().hex[:8]}"
        doc = {"id": rid, "product_id": MOTS_20, "user_id": uid,
               "user_name": "TEST-FamReviewer", "rating": 5,
               "comment": "TEST family review", "verified_purchase": True,
               "created_at": datetime.now(timezone.utc).isoformat()}
        db.reviews.insert_one(doc)
        yield doc
        db.reviews.delete_one({"id": rid})

    def test_review_on_20mg_visible_from_10mg(self, api: requests.Session, seeded_review: dict) -> None:
        r = api.get(f"{BASE_URL}/api/products/{MOTS_10}/reviews")
        assert r.status_code == 200
        assert any(rv["id"] == seeded_review["id"] for rv in r.json())

    def test_review_on_20mg_visible_from_40mg(self, api: requests.Session, seeded_review: dict) -> None:
        r = api.get(f"{BASE_URL}/api/products/{MOTS_40}/reviews")
        assert r.status_code == 200
        assert any(rv["id"] == seeded_review["id"] for rv in r.json())


# ---------- Family review posting via sibling id (eligibility, replace, points-once) ----------
def _seed_completed_order(product_id: str) -> str:
    """Seed a completed buyer order for the given product id."""
    oid = f"TEST-order-{uuid.uuid4().hex[:8]}"
    _db().orders.insert_one({
        "id": oid, "order_number": f"TEST-{uuid.uuid4().hex[:6]}",
        "user_id": BUYER_USER_ID, "email": "buyer.tester@example.com",
        "customer_name": "Buyer Tester",
        "items": [{"product_id": product_id, "name": "MOTS-c", "dosage": "10mg",
                   "price": 50.0, "quantity": 1, "discount_percent": 0.0}],
        "subtotal": 50.0, "total": 50.0, "status": "completed",
        "created_at": datetime.now(timezone.utc).isoformat(),
    })
    return oid


def _family_review_count() -> int:
    return _db().reviews.count_documents({"product_id": {"$in": MOTS_FAMILY}, "user_id": BUYER_USER_ID})


def _buyer_points() -> int:
    doc = _db().users.find_one({"user_id": BUYER_USER_ID}, {"_id": 0, "points": 1}) or {}
    return int(doc.get("points", 0))


def _post_review(buyer: requests.Session, product_id: str, rating: int) -> dict:
    r = buyer.post(f"{BASE_URL}/api/products/{product_id}/reviews", json={"rating": rating, "comment": "TEST review"})
    assert r.status_code == 200, r.text
    return r.json()


def _eligibility(buyer: requests.Session, product_id: str) -> dict:
    r = buyer.get(f"{BASE_URL}/api/products/{product_id}/reviews/eligibility")
    assert r.status_code == 200, r.text
    return r.json()


class TestFamilyReviewFlow:
    @pytest.fixture
    def clean_slate(self) -> Iterator[None]:
        db = _db()
        self._purge(db)
        yield
        self._purge(db)
        db.orders.delete_many({"user_id": BUYER_USER_ID, "id": {"$regex": "^TEST-order-"}})
        db.products.update_many({"id": {"$in": MOTS_FAMILY}}, {"$set": {"rating_avg": 0.0, "rating_count": 0}})

    @staticmethod
    def _purge(db: pymongo.database.Database) -> None:
        db.reviews.delete_many({"product_id": {"$in": MOTS_FAMILY}, "user_id": BUYER_USER_ID})
        db.review_points_awarded.delete_many({"product_id": {"$in": MOTS_FAMILY}, "user_id": BUYER_USER_ID})

    def test_sibling_eligibility(self, buyer: requests.Session, clean_slate: None) -> None:
        _seed_completed_order(MOTS_10)
        body = _eligibility(buyer, MOTS_40)
        assert body["eligible"]
        assert not body["points_awarded"]

    def test_post_via_sibling_then_replace_awards_points_once(self, buyer: requests.Session, clean_slate: None) -> None:
        _seed_completed_order(MOTS_10)
        pts_before = _buyer_points()
        assert _post_review(buyer, MOTS_40, 5)["points_awarded"] == 20
        assert _family_review_count() == 1
        assert _post_review(buyer, MOTS_10, 4)["points_awarded"] == 0
        assert _family_review_count() == 1
        assert _buyer_points() - pts_before == 20
        assert _eligibility(buyer, MOTS_20)["points_awarded"]
        _db().users.update_one({"user_id": BUYER_USER_ID}, {"$inc": {"points": -20}})
