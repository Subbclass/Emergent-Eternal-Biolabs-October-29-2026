"""Iteration 5 backend tests — Reviews, COA fields, Volume Discounts, Product persistence."""
import os
import uuid
from datetime import datetime, timezone

import pymongo
import pytest
import requests

BASE_URL = os.environ.get('REACT_APP_BACKEND_URL', 'https://checkout-fix-50.preview.emergentagent.com').rstrip('/')
ADMIN_TOKEN = os.environ.get('ADMIN_TEST_TOKEN', 'admin_test_session_token_001')
BUYER_TOKEN = os.environ.get('BUYER_TEST_TOKEN', 'buyer_test_session_token_001')
BUYER_USER_ID = "test-buyer-001"
LAB_PRODUCT_ID = "8eb1ae6b-9519-4c1a-bc23-40ce14b2b10b"


def _db() -> pymongo.database.Database:
    return pymongo.MongoClient(os.environ["MONGO_URL"])[os.environ["DB_NAME"]]

DEFAULT_TIERS = [
    {"min_qty": 3, "percent": 5.0},
    {"min_qty": 5, "percent": 8.0},
    {"min_qty": 10, "percent": 12.0},
    {"min_qty": 15, "percent": 15.0},
]


@pytest.fixture(scope="module")
def api() -> requests.Session:
    s = requests.Session()
    s.headers.update({"Content-Type": "application/json"})
    return s


@pytest.fixture(scope="module")
def admin() -> requests.Session:
    s = requests.Session()
    s.headers.update({"Content-Type": "application/json", "Authorization": f"Bearer {ADMIN_TOKEN}"})
    return s


@pytest.fixture(scope="module")
def buyer() -> requests.Session:
    s = requests.Session()
    s.headers.update({"Content-Type": "application/json", "Authorization": f"Bearer {BUYER_TOKEN}"})
    return s


# ---------- Product COA fields present ----------
class TestProductCOAFields:
    def test_list_products_has_new_fields(self, api: requests.Session) -> None:
        r = api.get(f"{BASE_URL}/api/products")
        assert r.status_code == 200
        data = r.json()
        assert len(data) >= 1
        # All new fields present in each product
        required = {"purity", "lot_number", "coa_test_date", "coa_lab", "coa_file_url",
                    "long_description", "references", "rating_avg", "rating_count"}
        missing = required - set(data[0].keys())
        assert not missing, f"missing fields on product listing: {missing}"

    def test_lab_product_has_coa(self, api: requests.Session) -> None:
        r = api.get(f"{BASE_URL}/api/products/{LAB_PRODUCT_ID}")
        assert r.status_code == 200
        d = r.json()
        # Sample product should have populated COA fields per problem statement
        assert d.get("purity"), f"purity missing on lab product: {d.get('purity')!r}"
        assert d.get("lot_number"), f"lot_number missing: {d.get('lot_number')!r}"
        assert d.get("long_description"), "long_description should be populated"
        assert isinstance(d.get("references"), list)
        assert "rating_avg" in d and "rating_count" in d


# ---------- Reviews ----------
class TestReviews:
    def test_list_reviews_public(self, api: requests.Session) -> None:
        r = api.get(f"{BASE_URL}/api/products/{LAB_PRODUCT_ID}/reviews")
        assert r.status_code == 200
        assert isinstance(r.json(), list)

    def test_create_review_unauth(self, api: requests.Session) -> None:
        r = api.post(f"{BASE_URL}/api/products/{LAB_PRODUCT_ID}/reviews",
                     json={"rating": 5, "comment": "great"})
        assert r.status_code == 401

    def test_create_review_bad_rating_low(self, buyer: requests.Session) -> None:
        r = buyer.post(f"{BASE_URL}/api/products/{LAB_PRODUCT_ID}/reviews",
                       json={"rating": 0, "comment": "x"})
        assert r.status_code == 400

    def test_create_review_bad_rating_high(self, buyer: requests.Session) -> None:
        r = buyer.post(f"{BASE_URL}/api/products/{LAB_PRODUCT_ID}/reviews",
                       json={"rating": 6, "comment": "x"})
        assert r.status_code == 400

    @staticmethod
    def _pick_non_lab_product(api: requests.Session) -> dict:
        products = api.get(f"{BASE_URL}/api/products").json()
        return next(p for p in products if p["id"] != LAB_PRODUCT_ID)


def _seed_completed_order(product_id: str) -> str:
    oid = f"TEST_iter5_{uuid.uuid4().hex[:8]}"
    _db().orders.insert_one({
        "id": oid, "order_number": f"SP-T5{uuid.uuid4().hex[:4].upper()}",
        "user_id": BUYER_USER_ID, "email": "buyer.tester@example.com",
        "customer_name": "Buyer Tester",
        "items": [{"product_id": product_id, "name": "Test", "dosage": "", "price": 10.0,
                   "quantity": 1, "discount_percent": 0.0}],
        "subtotal": 10.0, "total": 10.0, "status": "completed",
        "created_at": datetime.now(timezone.utc).isoformat(),
    })
    return oid


def _pick_unpurchased_product(api: requests.Session) -> dict:
    """A product the buyer has never purchased in a completed order."""
    products = api.get(f"{BASE_URL}/api/products").json()
    db = _db()
    for p in products:
        if p["id"] == LAB_PRODUCT_ID:
            continue
        if not db.orders.find_one({"user_id": BUYER_USER_ID, "items.product_id": p["id"],
                                   "status": "completed"}):
            return p
    pytest.skip("buyer has completed orders for every product")


class TestReviewGating:
    """Reviews require a COMPLETED order containing the product."""

    def test_review_without_completed_order_403(self, buyer: requests.Session, api: requests.Session) -> None:
        target = _pick_unpurchased_product(api)
        r = buyer.post(f"{BASE_URL}/api/products/{target['id']}/reviews",
                       json={"rating": 5, "comment": "TEST_should be blocked"})
        assert r.status_code == 403
        assert "completed order" in r.json().get("detail", "").lower()

    def test_eligibility_requires_auth(self, api: requests.Session) -> None:
        r = api.get(f"{BASE_URL}/api/products/{LAB_PRODUCT_ID}/reviews/eligibility")
        assert r.status_code == 401

    def test_eligibility_false_then_true_after_completed_order(self, buyer: requests.Session, api: requests.Session) -> None:
        target = _pick_unpurchased_product(api)
        r1 = buyer.get(f"{BASE_URL}/api/products/{target['id']}/reviews/eligibility")
        assert r1.status_code == 200
        assert not r1.json()["eligible"]
        oid = _seed_completed_order(target["id"])
        try:
            r2 = buyer.get(f"{BASE_URL}/api/products/{target['id']}/reviews/eligibility")
            assert r2.json()["eligible"]
            assert r2.json()["points_value"] == 20
        finally:
            _db().orders.delete_one({"id": oid})


class TestReviewCreateAndReplace:
    """A buyer's first review is created (earning 20 pts once), a second replaces it (no extra pts)."""

    @pytest.fixture(scope="class")
    @staticmethod
    def review_state(buyer: requests.Session, api: requests.Session) -> dict:
        """Seed a completed order, create then replace a review; capture responses; clean up."""
        target = _pick_unpurchased_product(api)
        pid = target["id"]
        db = _db()
        db.reviews.delete_many({"product_id": pid, "user_id": BUYER_USER_ID})
        db.review_points_awarded.delete_many({"product_id": pid, "user_id": BUYER_USER_ID})
        points_before = int((db.users.find_one({"user_id": BUYER_USER_ID}) or {}).get("points") or 0)
        oid = _seed_completed_order(pid)
        first = buyer.post(f"{BASE_URL}/api/products/{pid}/reviews",
                           json={"rating": 5, "comment": "TEST_first review"})
        points_after_first = int((db.users.find_one({"user_id": BUYER_USER_ID}) or {}).get("points") or 0)
        second = buyer.post(f"{BASE_URL}/api/products/{pid}/reviews",
                            json={"rating": 4, "comment": "TEST_updated review"})
        points_after_second = int((db.users.find_one({"user_id": BUYER_USER_ID}) or {}).get("points") or 0)
        after = api.get(f"{BASE_URL}/api/products/{pid}/reviews").json()
        prod = api.get(f"{BASE_URL}/api/products/{pid}").json()
        # Cleanup: remove seeded order/review/marker and restore points
        db.orders.delete_one({"id": oid})
        db.reviews.delete_many({"product_id": pid, "user_id": BUYER_USER_ID})
        db.review_points_awarded.delete_many({"product_id": pid, "user_id": BUYER_USER_ID})
        db.users.update_one({"user_id": BUYER_USER_ID}, {"$set": {"points": points_before}})
        remaining = list(db.reviews.find({"product_id": pid}, {"rating": 1}))
        avg = round(sum(r["rating"] for r in remaining) / len(remaining), 1) if remaining else 0.0
        db.products.update_one({"id": pid}, {"$set": {"rating_avg": avg, "rating_count": len(remaining)}})
        return {"first": first, "second": second, "after": after, "prod": prod,
                "points_before": points_before, "points_after_first": points_after_first,
                "points_after_second": points_after_second}

    def test_first_review_created(self, review_state: dict) -> None:
        r = review_state["first"]
        assert r.status_code == 200, r.text
        rev = r.json()
        assert rev["rating"] == 5
        assert rev["comment"] == "TEST_first review"
        assert rev["user_id"]  # populated

    def test_verified_purchase_flag(self, review_state: dict) -> None:
        assert review_state["first"].json()["verified_purchase"], \
            "verified_purchase must be True — reviews now require a completed order"

    def test_first_review_awards_20_points(self, review_state: dict) -> None:
        assert review_state["first"].json()["points_awarded"] == 20
        assert review_state["points_after_first"] == review_state["points_before"] + 20

    def test_second_review_awards_no_points(self, review_state: dict) -> None:
        assert review_state["second"].json()["points_awarded"] == 0
        assert review_state["points_after_second"] == review_state["points_after_first"]

    def test_second_review_replaces_first(self, review_state: dict) -> None:
        r2 = review_state["second"]
        assert r2.status_code == 200
        assert r2.json()["rating"] == 4
        user_id = review_state["first"].json()["user_id"]
        buyer_reviews = [rv for rv in review_state["after"] if rv["user_id"] == user_id]
        assert len(buyer_reviews) == 1, "duplicate reviews by same user detected"

    def test_product_rating_updated(self, review_state: dict) -> None:
        prod, after = review_state["prod"], review_state["after"]
        assert prod["rating_count"] >= 1
        assert prod["rating_count"] == len(after)
        assert prod["rating_avg"] > 0


# ---------- Volume discount settings ----------
class TestVolumeDiscountSettings:
    def test_get_settings_has_volume_discounts(self, api: requests.Session) -> None:
        r = api.get(f"{BASE_URL}/api/settings")
        assert r.status_code == 200
        d = r.json()
        assert "volume_discounts" in d
        tiers = d["volume_discounts"]
        assert isinstance(tiers, list)
        assert len(tiers) >= 1
        # Every tier has min_qty and percent
        for t in tiers:
            assert "min_qty" in t and "percent" in t

    def test_buyer_cannot_update_settings(self, buyer: requests.Session, api: requests.Session) -> None:
        current = api.get(f"{BASE_URL}/api/settings").json()
        r = buyer.put(f"{BASE_URL}/api/admin/settings", json={
            "etransfer_email": current["etransfer_email"],
            "etransfer_name": current["etransfer_name"],
            "instructions": current["instructions"],
            "volume_discounts": DEFAULT_TIERS,
        })
        assert r.status_code == 403

    def test_admin_update_tiers_and_restore(self, admin: requests.Session, api: requests.Session) -> None:
        original = api.get(f"{BASE_URL}/api/settings").json()
        try:
            new_tiers = [{"min_qty": 4, "percent": 10.0}, {"min_qty": 8, "percent": 20.0}]
            # Send FULL settings payload — partial PUTs reset unsent fields to defaults.
            r = admin.put(f"{BASE_URL}/api/admin/settings", json={**original, "volume_discounts": new_tiers})
            assert r.status_code == 200
            got = api.get(f"{BASE_URL}/api/settings").json()
            assert got["volume_discounts"] == new_tiers
        finally:
            # Always restore the store's original settings verbatim
            r = admin.put(f"{BASE_URL}/api/admin/settings", json=original)
            assert r.status_code == 200
            got = api.get(f"{BASE_URL}/api/settings").json()
            assert got["volume_discounts"] == original["volume_discounts"]


# ---------- Admin product PUT preserves rating fields ----------
class TestAdminProductPutPreservesRating:
    def test_put_does_not_wipe_rating(self, admin: requests.Session, api: requests.Session) -> None:
        # lab product presumably has rating_count>=1 (a review exists per prompt)
        d = api.get(f"{BASE_URL}/api/products/{LAB_PRODUCT_ID}").json()
        avg_before = d["rating_avg"]
        count_before = d["rating_count"]
        payload = {
            "name": d["name"], "category": d["category"], "dosage": d.get("dosage", ""),
            "price": d["price"], "image_url": d["image_url"],
            "lab_result_url": d.get("lab_result_url"),
            "coa_file_url": d.get("coa_file_url"),
            "description": d.get("description", ""),
            "long_description": d.get("long_description", ""),
            "references": d.get("references", []),
            "purity": d.get("purity"),
            "lot_number": d.get("lot_number"),
            "coa_test_date": d.get("coa_test_date"),
            "coa_lab": d.get("coa_lab"),
            "stock_quantity": d.get("stock_quantity", 0),
            "featured": d.get("featured", False),
        }
        r = admin.put(f"{BASE_URL}/api/admin/products/{LAB_PRODUCT_ID}", json=payload)
        assert r.status_code == 200, r.text
        after = api.get(f"{BASE_URL}/api/products/{LAB_PRODUCT_ID}").json()
        assert after["rating_avg"] == avg_before, "rating_avg was wiped on PUT"
        assert after["rating_count"] == count_before, "rating_count was wiped on PUT"

    def test_admin_create_with_new_fields(self, admin: requests.Session, api: requests.Session) -> None:
        payload = {
            "name": "TEST_it5_new_product",
            "category": "Recovery & Healing",
            "dosage": "5mg",
            "price": 42.5,
            "image_url": "https://example.com/x.jpg",
            "description": "short",
            "long_description": "long description here",
            "references": ["https://example.com/paper1", "PMID:12345"],
            "purity": "99.2%",
            "lot_number": "LOT_TEST_001",
            "coa_test_date": "2026-01-05",
            "coa_lab": "Janoshik Analytical",
            "coa_file_url": None,
            "stock_quantity": 3,
            "featured": False,
        }
        r = admin.post(f"{BASE_URL}/api/admin/products", json=payload)
        assert r.status_code == 200, r.text
        prod = r.json()
        pid = prod["id"]
        try:
            got = api.get(f"{BASE_URL}/api/products/{pid}").json()
            assert got["purity"] == "99.2%"
            assert got["lot_number"] == "LOT_TEST_001"
            assert got["coa_test_date"] == "2026-01-05"
            assert got["coa_lab"] == "Janoshik Analytical"
            assert got["long_description"] == "long description here"
            assert got["references"] == ["https://example.com/paper1", "PMID:12345"]
            assert got["rating_avg"] == 0.0
            assert got["rating_count"] == 0
        finally:
            admin.delete(f"{BASE_URL}/api/admin/products/{pid}")


# ---------- Order discount math via API is blocked by Turnstile; assert that ----------
VALID_ADDRESS = {"name": "Test Buyer", "line1": "123 Main St", "city": "Toronto",
                 "province": "Ontario", "postal_code": "M5V 2T6", "country": "Canada"}


class TestOrderTurnstileGuard:
    def test_order_without_turnstile_rejected(self, buyer: requests.Session, admin: requests.Session, api: requests.Session) -> None:
        pid = api.get(f"{BASE_URL}/api/products").json()[0]["id"]
        r = buyer.post(f"{BASE_URL}/api/orders", json={
            "items": [{"product_id": pid, "quantity": 5}],
            "elapsed_ms": 5000, "research_ack": True,
            "shipping_address": VALID_ADDRESS,
        })
        if r.status_code == 200:  # Turnstile blanked in this environment
            admin.put(f"{BASE_URL}/api/admin/orders/{r.json()['id']}/status", json={"status": "cancelled"})
            pytest.skip("Turnstile disabled in this environment")
        if r.status_code == 429:
            pytest.skip(f"Rate-limited: {r.text}")
        # Turnstile ACTIVE — must reject cleanly with 400
        assert r.status_code == 400
        assert "verification" in r.text.lower()
