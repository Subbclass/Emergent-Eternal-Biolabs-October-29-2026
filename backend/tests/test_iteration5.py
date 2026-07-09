"""Iteration 5 backend tests — Reviews, COA fields, Volume Discounts, Product persistence."""
import os
import pytest
import requests

BASE_URL = os.environ.get('REACT_APP_BACKEND_URL', 'https://peptide-checkout-12.preview.emergentagent.com').rstrip('/')
ADMIN_TOKEN = os.environ.get('ADMIN_TEST_TOKEN', 'admin_test_session_token_001')
BUYER_TOKEN = os.environ.get('BUYER_TEST_TOKEN', 'buyer_test_session_token_001')
LAB_PRODUCT_ID = "8eb1ae6b-9519-4c1a-bc23-40ce14b2b10b"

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
    def _find_purchased_non_lab_product(buyer: requests.Session, api: requests.Session) -> tuple:
        """Return (product, expected_verified): a product the buyer purchased (verified+) if any, else any non-lab product."""
        products = api.get(f"{BASE_URL}/api/products").json()
        my_orders = buyer.get(f"{BASE_URL}/api/orders/my").json()
        purchased_ids = {it["product_id"]
                         for o in my_orders if o.get("status") in ("verified", "shipped", "completed")
                         for it in o.get("items", [])}
        for p in products:
            if p["id"] in purchased_ids and p["id"] != LAB_PRODUCT_ID:
                return p, True
        return next(prod for prod in products if prod["id"] != LAB_PRODUCT_ID), False


class TestReviewCreateAndReplace:
    """A buyer's first review is created, a second one replaces it (never duplicates)."""

    @pytest.fixture(scope="class")
    @staticmethod
    def review_state(buyer: requests.Session, api: requests.Session) -> dict:
        """Create then replace a review once; capture the responses for the focused tests below."""
        target, expected_verified = TestReviews._find_purchased_non_lab_product(buyer, api)
        pid = target["id"]
        first = buyer.post(f"{BASE_URL}/api/products/{pid}/reviews",
                           json={"rating": 5, "comment": "TEST_first review"})
        second = buyer.post(f"{BASE_URL}/api/products/{pid}/reviews",
                            json={"rating": 4, "comment": "TEST_updated review"})
        after = api.get(f"{BASE_URL}/api/products/{pid}/reviews").json()
        prod = api.get(f"{BASE_URL}/api/products/{pid}").json()
        return {"expected_verified": expected_verified,
                "first": first, "second": second, "after": after, "prod": prod}

    def test_first_review_created(self, review_state: dict) -> None:
        r = review_state["first"]
        assert r.status_code == 200, r.text
        rev = r.json()
        assert rev["rating"] == 5
        assert rev["comment"] == "TEST_first review"
        assert rev["user_id"]  # populated

    def test_verified_purchase_flag(self, review_state: dict) -> None:
        if not review_state["expected_verified"]:
            pytest.skip("buyer has no verified purchase for this product")
        assert review_state["first"].json()["verified_purchase"], \
            "verified_purchase must be True when buyer has a completed/verified/shipped order for this product"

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
            "elapsed_ms": 5000,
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
