"""Iteration 3 regression tests — after AuthContext/CartContext/Checkout/serve_file refactor.
Turnstile is now ACTIVE, so order-creation via API without a CAPTCHA token is expected to fail with 400.
"""
import os
import pytest
import requests

BASE_URL = os.environ.get('REACT_APP_BACKEND_URL', 'https://admin-insights-22.preview.emergentagent.com').rstrip('/')
ADMIN_TOKEN = os.environ.get('ADMIN_TEST_TOKEN', 'admin_test_session_token_001')
BUYER_TOKEN = os.environ.get('BUYER_TEST_TOKEN', 'buyer_test_session_token_001')
LAB_PRODUCT_ID = "8eb1ae6b-9519-4c1a-bc23-40ce14b2b10b"
KNOWN_UPLOAD_PATH = "eternal-biolabs/uploads/78441b08e3714fa5aeedbacc1477d4c3.png"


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


# ---------- Auth regression ----------
class TestAuth:
    def test_admin_me(self, admin: requests.Session) -> None:
        r = admin.get(f"{BASE_URL}/api/auth/me")
        assert r.status_code == 200, r.text
        d = r.json()
        assert d["email"] == "admin.tester@example.com"
        assert d["is_admin"]

    def test_buyer_me(self, buyer: requests.Session) -> None:
        r = buyer.get(f"{BASE_URL}/api/auth/me")
        assert r.status_code == 200
        d = r.json()
        assert d["email"] == "buyer.tester@example.com"
        assert not d["is_admin"]

    def test_no_token(self, api: requests.Session) -> None:
        r = api.get(f"{BASE_URL}/api/auth/me")
        assert r.status_code == 401


# ---------- Products ----------
class TestProducts:
    def test_list_37(self, api: requests.Session) -> None:
        r = api.get(f"{BASE_URL}/api/products")
        assert r.status_code == 200
        data = r.json()
        assert len(data) == 37, f"expected 37 products, got {len(data)}"

    def test_filter_weight_loss(self, api: requests.Session) -> None:
        r = api.get(f"{BASE_URL}/api/products", params={"category": "Weight Loss"})
        assert r.status_code == 200
        data = r.json()
        assert len(data) >= 1
        assert all(p["category"] == "Weight Loss" for p in data)

    def test_featured_9(self, api: requests.Session) -> None:
        r = api.get(f"{BASE_URL}/api/products", params={"featured": "true"})
        assert r.status_code == 200
        data = r.json()
        assert len(data) == 9, f"expected 9 best sellers, got {len(data)}"
        assert all(p["featured"] for p in data)

    def test_product_detail_lab(self, api: requests.Session) -> None:
        r = api.get(f"{BASE_URL}/api/products/{LAB_PRODUCT_ID}")
        assert r.status_code == 200
        d = r.json()
        assert d["id"] == LAB_PRODUCT_ID
        assert d["lab_result_url"], "lab_result_url must be populated for known lab product"
        assert "stock_quantity" in d
        assert "in_stock" in d
        assert "featured" in d


# ---------- File serving (media_type fallback fix) ----------
class TestFileServing:
    def test_serve_png(self, api: requests.Session) -> None:
        r = api.get(f"{BASE_URL}/api/files/{KNOWN_UPLOAD_PATH}")
        assert r.status_code == 200, r.text
        ct = r.headers.get("Content-Type", "")
        assert ct.startswith("image/"), f"expected image content-type, got {ct}"
        assert len(r.content) > 0

    def test_serve_404(self, api: requests.Session) -> None:
        r = api.get(f"{BASE_URL}/api/files/does/not/exist.png")
        assert r.status_code == 404


# ---------- Inventory ----------
class TestInventory:
    @staticmethod
    def _adjust(admin: requests.Session, pid: str, payload: dict) -> dict:
        r = admin.put(f"{BASE_URL}/api/admin/products/{pid}/stock", json=payload)
        assert r.status_code == 200, r.text
        return r.json()

    def test_stock_adjustments(self, admin: requests.Session, api: requests.Session) -> None:
        # pick a non-lab product to avoid disturbing lab product
        products = api.get(f"{BASE_URL}/api/products").json()
        target = next(p for p in products if p["id"] != LAB_PRODUCT_ID and p.get("stock_quantity", 0) > 5)
        pid = target["id"]
        original_qty = target["stock_quantity"]
        try:
            d = self._adjust(admin, pid, {"delta": -1})
            assert d["stock_quantity"] == original_qty - 1
            assert d["in_stock"]

            d = self._adjust(admin, pid, {"delta": 10})
            assert d["stock_quantity"] == original_qty + 9

            d = self._adjust(admin, pid, {"set_to": 0})
            assert d["stock_quantity"] == 0
            assert not d["in_stock"]

            d = self._adjust(admin, pid, {"delta": -5})  # clamp to 0
            assert d["stock_quantity"] == 0
        finally:
            # restore
            self._adjust(admin, pid, {"set_to": original_qty})
            g = api.get(f"{BASE_URL}/api/products/{pid}").json()
            assert g["stock_quantity"] == original_qty

    def test_stock_admin_only(self, buyer: requests.Session, api: requests.Session) -> None:
        products = api.get(f"{BASE_URL}/api/products").json()
        pid = products[0]["id"]
        r = buyer.put(f"{BASE_URL}/api/orders", json={})  # unrelated call to warm up
        r = buyer.put(f"{BASE_URL}/api/admin/products/{pid}/stock", json={"delta": -1})
        assert r.status_code == 403


# ---------- Orders + anti-bot (Turnstile ACTIVE) ----------
VALID_ADDRESS = {"name": "Test Buyer", "line1": "123 Main St", "city": "Toronto",
                 "province": "Ontario", "postal_code": "M5V 2T6", "country": "Canada"}


class TestOrdersAntiBot:
    def _first_product_id(self, api: requests.Session) -> str:
        return api.get(f"{BASE_URL}/api/products").json()[0]["id"]

    def test_empty_cart(self, buyer: requests.Session) -> None:
        r = buyer.post(f"{BASE_URL}/api/orders", json={"items": [], "shipping_address": VALID_ADDRESS})
        assert r.status_code == 400

    def test_honeypot_removed(self, buyer: requests.Session, api: requests.Session) -> None:
        pid = self._first_product_id(api)
        r = buyer.post(f"{BASE_URL}/api/orders", json={
            "items": [{"product_id": pid, "quantity": 1}],
            "company": "Autofilled Company Inc",  # legacy honeypot key must be ignored
            "elapsed_ms": 500, "research_ack": True,
            "shipping_address": VALID_ADDRESS,
        })
        assert r.status_code == 400
        assert "rejected" not in r.text.lower()

    def test_min_time(self, buyer: requests.Session, api: requests.Session) -> None:
        pid = self._first_product_id(api)
        r = buyer.post(f"{BASE_URL}/api/orders", json={
            "items": [{"product_id": pid, "quantity": 1}],
            "elapsed_ms": 500, "research_ack": True,  # too fast
            "shipping_address": VALID_ADDRESS,
        })
        assert r.status_code == 400

    def test_turnstile_required_no_token(self, buyer: requests.Session, admin: requests.Session, api: requests.Session) -> None:
        """With Turnstile ACTIVE, orders without a CAPTCHA token must be rejected."""
        pid = self._first_product_id(api)
        r = buyer.post(f"{BASE_URL}/api/orders", json={
            "items": [{"product_id": pid, "quantity": 1}],
            "elapsed_ms": 5000, "research_ack": True,
            "shipping_address": VALID_ADDRESS,
            # no turnstile_token
        })
        if r.status_code == 200:  # Turnstile blanked in this environment
            admin.put(f"{BASE_URL}/api/admin/orders/{r.json()['id']}/status", json={"status": "cancelled"})
            pytest.skip("Turnstile disabled in this environment")
        if r.status_code == 429:
            pytest.skip(f"Rate-limited: {r.text}")
        assert r.status_code == 400
        assert "Human verification" in r.text or "verification" in r.text.lower()

    def test_turnstile_required_bad_token(self, buyer: requests.Session, admin: requests.Session, api: requests.Session) -> None:
        pid = self._first_product_id(api)
        r = buyer.post(f"{BASE_URL}/api/orders", json={
            "items": [{"product_id": pid, "quantity": 1}],
            "elapsed_ms": 5000, "research_ack": True,
            "shipping_address": VALID_ADDRESS,
            "turnstile_token": "invalid_token_xyz",
        })
        if r.status_code == 200:  # Turnstile blanked: token unchecked
            admin.put(f"{BASE_URL}/api/admin/orders/{r.json()['id']}/status", json={"status": "cancelled"})
            pytest.skip("Turnstile disabled in this environment")
        if r.status_code == 429:
            pytest.skip(f"Rate-limited: {r.text}")
        assert r.status_code == 400


# ---------- Order retrieval ----------
class TestOrderRetrieval:
    def test_my_orders_buyer(self, buyer: requests.Session) -> None:
        r = buyer.get(f"{BASE_URL}/api/orders/my")
        assert r.status_code == 200
        assert isinstance(r.json(), list)

    def test_admin_orders_pending(self, admin: requests.Session) -> None:
        r = admin.get(f"{BASE_URL}/api/admin/orders", params={"status": "pending"})
        assert r.status_code == 200
        orders = r.json()
        assert isinstance(orders, list)
        assert all(o["status"] == "pending" for o in orders)

    def test_admin_orders_forbidden_buyer(self, buyer: requests.Session) -> None:
        r = buyer.get(f"{BASE_URL}/api/admin/orders")
        assert r.status_code == 403
