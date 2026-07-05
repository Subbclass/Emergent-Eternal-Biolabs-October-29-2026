"""
Iteration 6 backend tests — Eternal Biolabs new features:
- Free shipping threshold + shipping fee in settings
- Order creation shipping calculation
- Order tracking number updates
- Admin label listings + PDF serving

NOTE: This suite expects TURNSTILE_SECRET_KEY to be TEMPORARILY blanked in
/app/backend/.env before running (see conftest guidance). The runner
(driver script) is responsible for restoring the original value + restarting.
"""
import os
import pytest
import requests
from dotenv import load_dotenv

load_dotenv("/app/backend/.env")

BASE = os.environ.get("REACT_APP_BACKEND_URL", "https://biolabs-preview.preview.emergentagent.com").rstrip("/")
ADMIN_TOKEN = os.environ["TEST_ADMIN_SESSION_TOKEN"]
BUYER_TOKEN = os.environ["TEST_BUYER_SESSION_TOKEN"]

ADMIN_H = {"Authorization": f"Bearer {ADMIN_TOKEN}"}
BUYER_H = {"Authorization": f"Bearer {BUYER_TOKEN}"}


# ---------- Settings ----------
class TestSettings:
    def test_get_settings_shipping_fields(self):
        r = requests.get(f"{BASE}/api/settings", timeout=15)
        assert r.status_code == 200
        d = r.json()
        assert d.get("free_shipping_threshold") == 300.0
        assert d.get("shipping_fee") == 20.0
        assert "volume_discounts" in d

    def test_admin_put_settings_persists_shipping(self):
        # Fetch current settings so we can restore them
        current = requests.get(f"{BASE}/api/settings", timeout=15).json()
        payload = {
            "etransfer_email": current["etransfer_email"],
            "etransfer_name": current["etransfer_name"],
            "instructions": current["instructions"],
            "volume_discounts": current.get("volume_discounts", []),
            "free_shipping_threshold": 250.0,
            "shipping_fee": 15.0,
        }
        r = requests.put(f"{BASE}/api/admin/settings", json=payload, headers=ADMIN_H, timeout=15)
        assert r.status_code == 200, r.text
        d = r.json()
        assert d["free_shipping_threshold"] == 250.0
        assert d["shipping_fee"] == 15.0
        # Verify via GET
        g = requests.get(f"{BASE}/api/settings", timeout=15).json()
        assert g["free_shipping_threshold"] == 250.0
        assert g["shipping_fee"] == 15.0
        # Restore original
        restore = {
            "etransfer_email": current["etransfer_email"],
            "etransfer_name": current["etransfer_name"],
            "instructions": current["instructions"],
            "volume_discounts": current.get("volume_discounts", []),
            "free_shipping_threshold": 300.0,
            "shipping_fee": 20.0,
        }
        rr = requests.put(f"{BASE}/api/admin/settings", json=restore, headers=ADMIN_H, timeout=15)
        assert rr.status_code == 200
        assert rr.json()["free_shipping_threshold"] == 300.0
        assert rr.json()["shipping_fee"] == 20.0

    def test_admin_put_settings_requires_admin(self):
        r = requests.put(f"{BASE}/api/admin/settings", json={
            "etransfer_email": "x", "etransfer_name": "x", "instructions": "x",
            "volume_discounts": [], "free_shipping_threshold": 300.0, "shipping_fee": 20.0,
        }, headers=BUYER_H, timeout=15)
        assert r.status_code == 403


# ---------- Order creation shipping ----------
def _find_product(name_substr: str, dosage: str = None):
    r = requests.get(f"{BASE}/api/products", timeout=15)
    assert r.status_code == 200
    for p in r.json():
        if name_substr.lower() in p["name"].lower():
            if dosage is None or p.get("dosage") == dosage:
                return p
    return None


@pytest.mark.order(1)
class TestOrderShipping:
    """Requires TURNSTILE_SECRET_KEY blanked in backend .env (external runner)."""

    def test_shipping_added_when_under_threshold(self):
        bpc = _find_product("BPC-157", "10mg")
        assert bpc, "BPC-157 10mg product must exist"
        # $70 * 1 = $70 -> merch < 300 -> $20 shipping -> $90 total
        payload = {"items": [{"product_id": bpc["id"], "quantity": 1}], "elapsed_ms": 3000}
        r = requests.post(f"{BASE}/api/orders", json=payload, headers=BUYER_H, timeout=20)
        if r.status_code == 429:
            pytest.skip(f"Rate-limited: {r.text}")
        if r.status_code == 400 and "Human verification" in r.text:
            pytest.skip("Turnstile still active — cannot exercise order endpoint")
        assert r.status_code == 200, r.text
        o = r.json()
        assert o["subtotal"] == 70.0
        assert o["shipping_fee"] == 20.0
        assert o["total"] == 90.0
        # Cleanup: cancel this pending order
        oid = o["id"]
        requests.put(f"{BASE}/api/admin/orders/{oid}/status",
                     json={"status": "cancelled"}, headers=ADMIN_H, timeout=15)

    def test_free_shipping_when_at_or_above_threshold(self):
        # Wait for user cooldown before another order
        import time
        time.sleep(31)
        # Need merch total AFTER discount >= 300 with 1 qty (no discount tier at qty=1)
        # Retatrutide 20mg = $120 * 3 = $360 subtotal, qty=3 -> 5% off => $342 merch total.
        reta = _find_product("Retatrutide", "20mg")
        assert reta and reta["price"] == 120.0
        payload = {"items": [{"product_id": reta["id"], "quantity": 3}], "elapsed_ms": 3000}
        r = requests.post(f"{BASE}/api/orders", json=payload, headers=BUYER_H, timeout=20)
        if r.status_code == 429:
            pytest.skip(f"Rate-limited: {r.text}")
        if r.status_code == 400 and "Human verification" in r.text:
            pytest.skip("Turnstile still active")
        assert r.status_code == 200, r.text
        o = r.json()
        assert o["subtotal"] == 360.0
        assert o["discount_percent"] == 5.0
        assert o["discount_amount"] == 18.0
        assert o["shipping_fee"] == 0.0
        assert o["total"] == 342.0
        # Cleanup
        oid = o["id"]
        requests.put(f"{BASE}/api/admin/orders/{oid}/status",
                     json={"status": "cancelled"}, headers=ADMIN_H, timeout=15)


# ---------- Tracking ----------
class TestOrderTracking:
    SEED_ORDER_ID = "test-track-order-001"

    def test_seed_order_has_tracking_and_shipping_fee(self):
        r = requests.get(f"{BASE}/api/orders/my", headers=BUYER_H, timeout=15)
        assert r.status_code == 200
        orders = r.json()
        seed = [o for o in orders if o["id"] == self.SEED_ORDER_ID]
        assert seed, "Seeded tracking order test-track-order-001 not found in buyer's my orders"
        o = seed[0]
        assert o["tracking_number"] == "9999 0000 1111 CA"
        assert o["shipping_fee"] == 20.0
        assert o["status"] == "shipped"

    def test_put_tracking_updates_field(self):
        new_track = "TEST_TRK_1234"
        r = requests.put(f"{BASE}/api/admin/orders/{self.SEED_ORDER_ID}/tracking",
                         json={"tracking_number": new_track}, headers=ADMIN_H, timeout=15)
        assert r.status_code == 200, r.text
        assert r.json()["tracking_number"] == new_track
        # Restore original
        restore = requests.put(f"{BASE}/api/admin/orders/{self.SEED_ORDER_ID}/tracking",
                               json={"tracking_number": "9999 0000 1111 CA"},
                               headers=ADMIN_H, timeout=15)
        assert restore.status_code == 200
        assert restore.json()["tracking_number"] == "9999 0000 1111 CA"

    def test_put_tracking_unknown_id_404(self):
        r = requests.put(f"{BASE}/api/admin/orders/does-not-exist/tracking",
                         json={"tracking_number": "X"}, headers=ADMIN_H, timeout=15)
        assert r.status_code == 404

    def test_put_tracking_requires_admin(self):
        r = requests.put(f"{BASE}/api/admin/orders/{self.SEED_ORDER_ID}/tracking",
                         json={"tracking_number": "X"}, headers=BUYER_H, timeout=15)
        assert r.status_code == 403

    def test_put_status_shipped_with_tracking_on_verified_order(self):
        """Seed a fresh pending order via DB-less flow: use admin to move an
        existing seed pending/verified order.
        Because /api/orders endpoint is Turnstile-gated in prod, we create an
        order by first temporarily using the admin route to seed one is not
        available. Instead, exercise this against a fresh order created here
        (requires TURNSTILE blanked)."""
        import time
        # Create a fresh order first
        bpc = _find_product("BPC-157", "10mg")
        assert bpc
        payload = {"items": [{"product_id": bpc["id"], "quantity": 1}], "elapsed_ms": 3000}
        time.sleep(31)  # cooldown
        r = requests.post(f"{BASE}/api/orders", json=payload, headers=BUYER_H, timeout=20)
        if r.status_code == 400 and "Human verification" in r.text:
            pytest.skip("Turnstile active — can't seed pending order")
        if r.status_code == 429:
            pytest.skip(f"Rate-limited: {r.text}")
        assert r.status_code == 200, r.text
        oid = r.json()["id"]
        # Verify -> decrements stock
        v = requests.put(f"{BASE}/api/admin/orders/{oid}/status",
                         json={"status": "verified"}, headers=ADMIN_H, timeout=15)
        assert v.status_code == 200, v.text
        assert v.json()["status"] == "verified"
        # Ship with tracking
        s = requests.put(f"{BASE}/api/admin/orders/{oid}/status",
                         json={"status": "shipped", "tracking_number": "TEST_ABC123"},
                         headers=ADMIN_H, timeout=15)
        assert s.status_code == 200, s.text
        assert s.json()["status"] == "shipped"
        assert s.json()["tracking_number"] == "TEST_ABC123"
        # Cleanup: cancel to restore stock
        c = requests.put(f"{BASE}/api/admin/orders/{oid}/status",
                         json={"status": "cancelled"}, headers=ADMIN_H, timeout=15)
        assert c.status_code == 200


# ---------- Labels ----------
class TestLabels:
    def test_admin_labels_list_38(self):
        r = requests.get(f"{BASE}/api/admin/labels", headers=ADMIN_H, timeout=20)
        assert r.status_code == 200
        d = r.json()
        assert isinstance(d, list)
        assert len(d) == 38, f"Expected 38 labels, got {len(d)}"
        assert any(x["name"] == "ALL_LABELS.pdf" for x in d)
        # url_path shape
        for x in d[:3]:
            assert x["url_path"].startswith("/api/files/eternal-biolabs/labels/")

    def test_admin_labels_requires_admin(self):
        r = requests.get(f"{BASE}/api/admin/labels", headers=BUYER_H, timeout=15)
        assert r.status_code == 403

    def test_download_a_label_pdf(self):
        r = requests.get(f"{BASE}/api/admin/labels", headers=ADMIN_H, timeout=15)
        first = r.json()[0]
        url = f"{BASE}{first['url_path']}"
        dl = requests.get(url, timeout=30)
        assert dl.status_code == 200
        assert dl.headers.get("content-type", "").startswith("application/pdf")
        assert dl.content[:4] == b"%PDF"


# ---------- Product images ----------
class TestProductImages:
    def test_all_products_use_new_vial_images(self):
        r = requests.get(f"{BASE}/api/products", timeout=15)
        assert r.status_code == 200
        products = r.json()
        assert len(products) == 37
        for p in products:
            assert "/api/files/eternal-biolabs/products/" in p["image_url"], (
                f"Product {p['name']} {p.get('dosage')} still uses non-branded image: {p['image_url']}"
            )
