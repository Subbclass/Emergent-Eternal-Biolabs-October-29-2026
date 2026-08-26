"""Iteration 2 tests: inventory, stock auto-decrement, file uploads, lab_result_url."""
import io
import os
import struct
import zlib
import pytest
import requests

BASE_URL = os.environ.get('REACT_APP_BACKEND_URL', 'https://admin-insights-22.preview.emergentagent.com').rstrip('/')
ADMIN_TOKEN = os.environ.get('ADMIN_TEST_TOKEN', 'admin_test_session_token_001')
BUYER_TOKEN = os.environ.get('BUYER_TEST_TOKEN', 'buyer_test_session_token_001')
LAB_PRODUCT_ID = "8eb1ae6b-9519-4c1a-bc23-40ce14b2b10b"  # Retatrutide 10mg (has lab_result_url)


@pytest.fixture(scope="session")
def api() -> requests.Session:
    s = requests.Session()
    return s


@pytest.fixture(scope="session")
def admin() -> requests.Session:
    s = requests.Session()
    s.headers.update({"Authorization": f"Bearer {ADMIN_TOKEN}"})
    return s


@pytest.fixture(scope="session")
def buyer() -> requests.Session:
    s = requests.Session()
    s.headers.update({"Authorization": f"Bearer {BUYER_TOKEN}"})
    return s


def make_png_bytes() -> bytes:
    """Create a minimal valid 1x1 red PNG."""
    sig = b"\x89PNG\r\n\x1a\n"
    def chunk(t: bytes, d: bytes) -> bytes:
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xffffffff)
    ihdr = struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0)
    raw = b"\x00\xff\x00\x00"
    idat = zlib.compress(raw)
    return sig + chunk(b"IHDR", ihdr) + chunk(b"IDAT", idat) + chunk(b"IEND", b"")


# ---------- Product schema fields ----------
class TestProductSchema:
    def test_products_include_new_fields(self, api: requests.Session) -> None:
        r = api.get(f"{BASE_URL}/api/products")
        assert r.status_code == 200
        products = r.json()
        assert len(products) > 0
        p = products[0]
        for field in ("lab_result_url", "stock_quantity", "in_stock", "featured"):
            assert field in p, f"missing field {field}"

    def test_lab_product_has_lab_result(self, api: requests.Session) -> None:
        r = api.get(f"{BASE_URL}/api/products/{LAB_PRODUCT_ID}")
        assert r.status_code == 200
        d = r.json()
        assert d.get("lab_result_url"), "expected lab_result_url on seeded lab product"


# ---------- Stock adjust endpoint ----------
class TestStockAdjust:
    product_id = None
    original_qty = None

    @classmethod
    def _pick_product(cls, api: requests.Session) -> dict:
        if cls.product_id:
            return cls.product_id
        products = api.get(f"{BASE_URL}/api/products").json()
        # Pick a product that is NOT the lab-result one to avoid interference
        for p in products:
            if p["id"] != LAB_PRODUCT_ID and p.get("stock_quantity", 0) > 0:
                cls.product_id = p["id"]
                cls.original_qty = p["stock_quantity"]
                return cls.product_id
        cls.product_id = products[0]["id"]
        cls.original_qty = products[0]["stock_quantity"]
        return cls.product_id

    def test_stock_delta_positive(self, admin: requests.Session, api: requests.Session) -> None:
        pid = self._pick_product(api)
        before = api.get(f"{BASE_URL}/api/products/{pid}").json()["stock_quantity"]
        r = admin.put(f"{BASE_URL}/api/admin/products/{pid}/stock", json={"delta": 5})
        assert r.status_code == 200, r.text
        d = r.json()
        assert d["stock_quantity"] == before + 5
        assert d["in_stock"]

    def test_stock_delta_never_below_zero(self, admin: requests.Session, api: requests.Session) -> None:
        pid = self._pick_product(api)
        r = admin.put(f"{BASE_URL}/api/admin/products/{pid}/stock", json={"delta": -9999})
        assert r.status_code == 200
        d = r.json()
        assert d["stock_quantity"] == 0
        assert not d["in_stock"]

    def test_stock_set_to_zero_marks_out_of_stock(self, admin: requests.Session, api: requests.Session) -> None:
        pid = self._pick_product(api)
        r = admin.put(f"{BASE_URL}/api/admin/products/{pid}/stock", json={"set_to": 0})
        assert r.status_code == 200
        d = r.json()
        assert d["stock_quantity"] == 0
        assert not d["in_stock"]
        # verify persistence via public GET
        g = api.get(f"{BASE_URL}/api/products/{pid}").json()
        assert g["stock_quantity"] == 0
        assert not g["in_stock"]

    def test_stock_set_to_restores(self, admin: requests.Session, api: requests.Session) -> None:
        pid = self._pick_product(api)
        target = max(25, self.original_qty or 25)
        r = admin.put(f"{BASE_URL}/api/admin/products/{pid}/stock", json={"set_to": target})
        assert r.status_code == 200
        d = r.json()
        assert d["stock_quantity"] == target
        assert d["in_stock"]

    def test_stock_forbidden_for_buyer(self, buyer: requests.Session, api: requests.Session) -> None:
        pid = self._pick_product(api)
        r = buyer.put(f"{BASE_URL}/api/admin/products/{pid}/stock", json={"delta": 1})
        assert r.status_code == 403

    def test_stock_unauth(self, api: requests.Session) -> None:
        pid = self._pick_product(api)
        r = api.put(f"{BASE_URL}/api/admin/products/{pid}/stock", json={"delta": 1})
        assert r.status_code == 401

    def test_stock_missing_body_400(self, admin: requests.Session, api: requests.Session) -> None:
        pid = self._pick_product(api)
        r = admin.put(f"{BASE_URL}/api/admin/products/{pid}/stock", json={})
        assert r.status_code == 400


# ---------- Verify order decrements stock ----------
VALID_ADDRESS = {"name": "Test Buyer", "line1": "123 Main St", "city": "Toronto",
                 "province": "Ontario", "postal_code": "M5V 2T6", "country": "Canada"}


def _create_order_or_skip(buyer: requests.Session, items: list) -> dict:
    """Create an order (waits out cooldown); skip when Turnstile is armed or rate-limited."""
    import time
    time.sleep(31)  # per-user order cooldown
    r = buyer.post(f"{BASE_URL}/api/orders", json={
        "items": items, "elapsed_ms": 5000, "research_ack": True, "shipping_address": VALID_ADDRESS})
    if r.status_code == 400 and "verification" in r.text.lower():
        pytest.skip("Turnstile active — cannot create order via API")
    if r.status_code == 429:
        pytest.skip(f"Rate-limited: {r.text}")
    assert r.status_code == 200, r.text
    return r.json()


class TestVerifyDecrementsStock:
    def test_verify_decrements_once(self, admin: requests.Session, buyer: requests.Session, api: requests.Session) -> None:
        products = api.get(f"{BASE_URL}/api/products").json()
        target = next(p for p in products if p["id"] != LAB_PRODUCT_ID)
        admin.put(f"{BASE_URL}/api/admin/products/{target['id']}/stock", json={"set_to": 20})
        order = _create_order_or_skip(buyer, [{"product_id": target["id"], "quantity": 3}])
        oid = order["id"]
        try:
            # verify order -> stock 20 - 3 = 17
            r = admin.put(f"{BASE_URL}/api/admin/orders/{oid}/status", json={"status": "verified"})
            assert r.status_code == 200
            stock_after = api.get(f"{BASE_URL}/api/products/{target['id']}").json()["stock_quantity"]
            assert stock_after == 17, f"expected 17, got {stock_after}"

            # verify again - should NOT decrement
            r2 = admin.put(f"{BASE_URL}/api/admin/orders/{oid}/status", json={"status": "verified"})
            assert r2.status_code == 200
            stock_after2 = api.get(f"{BASE_URL}/api/products/{target['id']}").json()["stock_quantity"]
            assert stock_after2 == 17, f"expected 17 (no re-decrement), got {stock_after2}"
        finally:
            # cancel claws back stock + any earned points, then restore known stock level
            admin.put(f"{BASE_URL}/api/admin/orders/{oid}/status", json={"status": "cancelled"})
            admin.put(f"{BASE_URL}/api/admin/products/{target['id']}/stock", json={"set_to": 25})

    def test_verify_never_below_zero(self, admin: requests.Session, buyer: requests.Session, api: requests.Session) -> None:
        products = api.get(f"{BASE_URL}/api/products").json()
        target = next(p for p in products if p["id"] != LAB_PRODUCT_ID)
        admin.put(f"{BASE_URL}/api/admin/products/{target['id']}/stock", json={"set_to": 2})
        order = _create_order_or_skip(buyer, [{"product_id": target["id"], "quantity": 5}])
        oid = order["id"]
        try:
            r = admin.put(f"{BASE_URL}/api/admin/orders/{oid}/status", json={"status": "verified"})
            assert r.status_code == 200
            stock = api.get(f"{BASE_URL}/api/products/{target['id']}").json()
            assert stock["stock_quantity"] == 0
            assert not stock["in_stock"]
        finally:
            admin.put(f"{BASE_URL}/api/admin/orders/{oid}/status", json={"status": "cancelled"})
            admin.put(f"{BASE_URL}/api/admin/products/{target['id']}/stock", json={"set_to": 25})


# ---------- File upload / serving ----------
class TestFileUpload:
    uploaded_path = None
    url_path = None

    def test_upload_admin_returns_paths(self, admin: requests.Session) -> None:
        png = make_png_bytes()
        files = {"file": ("test.png", io.BytesIO(png), "image/png")}
        r = requests.post(f"{BASE_URL}/api/admin/upload",
                          files=files,
                          headers={"Authorization": f"Bearer {ADMIN_TOKEN}"},
                          timeout=60)
        assert r.status_code == 200, r.text
        d = r.json()
        assert "path" in d
        assert "url_path" in d
        assert d["url_path"].startswith("/api/files/")
        TestFileUpload.uploaded_path = d["path"]
        TestFileUpload.url_path = d["url_path"]

    def test_upload_forbidden_for_buyer(self, buyer: requests.Session) -> None:
        png = make_png_bytes()
        files = {"file": ("test.png", io.BytesIO(png), "image/png")}
        r = requests.post(f"{BASE_URL}/api/admin/upload", files=files,
                          headers={"Authorization": f"Bearer {BUYER_TOKEN}"}, timeout=30)
        assert r.status_code == 403

    def test_upload_unauth(self) -> None:
        png = make_png_bytes()
        files = {"file": ("test.png", io.BytesIO(png), "image/png")}
        r = requests.post(f"{BASE_URL}/api/admin/upload", files=files, timeout=30)
        assert r.status_code == 401

    def test_serve_file_public(self, api: requests.Session) -> None:
        assert TestFileUpload.url_path, "prior upload test must have succeeded"
        r = api.get(f"{BASE_URL}{TestFileUpload.url_path}")
        assert r.status_code == 200
        assert r.headers.get("content-type", "").startswith("image/")
        assert len(r.content) > 0

    def test_serve_file_not_found(self, api: requests.Session) -> None:
        r = api.get(f"{BASE_URL}/api/files/does/not/exist.png")
        assert r.status_code == 404

    def test_upload_bad_extension(self, admin: requests.Session) -> None:
        files = {"file": ("test.exe", io.BytesIO(b"MZ"), "application/octet-stream")}
        r = requests.post(f"{BASE_URL}/api/admin/upload", files=files,
                          headers={"Authorization": f"Bearer {ADMIN_TOKEN}"}, timeout=30)
        assert r.status_code == 400


# ---------- Product create/update carries new fields ----------
class TestProductNewFields:
    created_id = None

    def test_create_with_lab_and_stock(self, admin: requests.Session) -> None:
        r = admin.post(f"{BASE_URL}/api/admin/products", json={
            "name": "TEST_Iter2_Peptide", "category": "Recovery", "dosage": "1mg",
            "price": 12.34, "image_url": "https://example.com/x.jpg",
            "lab_result_url": "/api/files/some/lab.png",
            "description": "iter2", "stock_quantity": 7, "featured": True
        })
        assert r.status_code == 200, r.text
        d = r.json()
        assert d["lab_result_url"] == "/api/files/some/lab.png"
        assert d["stock_quantity"] == 7
        assert d["featured"]
        assert d["in_stock"]
        TestProductNewFields.created_id = d["id"]

    def test_update_zero_stock_flips_in_stock(self, admin: requests.Session) -> None:
        pid = TestProductNewFields.created_id
        r = admin.put(f"{BASE_URL}/api/admin/products/{pid}", json={
            "name": "TEST_Iter2_Peptide", "category": "Recovery", "dosage": "1mg",
            "price": 12.34, "image_url": "https://example.com/x.jpg",
            "lab_result_url": None, "description": "iter2",
            "stock_quantity": 0, "featured": False
        })
        assert r.status_code == 200
        d = r.json()
        assert d["stock_quantity"] == 0
        assert not d["in_stock"]
        assert not d["featured"]

    def test_cleanup(self, admin: requests.Session) -> None:
        pid = TestProductNewFields.created_id
        r = admin.delete(f"{BASE_URL}/api/admin/products/{pid}")
        assert r.status_code == 200
