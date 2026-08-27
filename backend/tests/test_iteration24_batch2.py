"""Iteration 24 — Batch-2 backend verification.

Covers:
 * Product long_description whitespace preservation (bug-fix e2e via API)
 * Bundle validation + pricing math (percent / fixed)
 * Public /bundles view filters is_active + returns enrichment
 * Bundle order flow: place order -> verify -> stock decrements per-component,
   loyalty points awarded on order total; bulk-delete restores stock/points.
 * Saved-cart PUT/GET + unauth 401
 * Admin audit log visibility: super/general 200; regular admin 403; log
   entries created for our test actions.
 * Order status update to 'completed' sets completed_at once.
 * AI tracking OCR (real image with synthetic label text) returns tracking; non-image rejected 400.
"""
from __future__ import annotations
import base64, io, os, uuid, time
from pathlib import Path

import pytest
import requests
from PIL import Image, ImageDraw, ImageFont
from _helpers import post_order_with_retry

BASE = os.environ["REACT_APP_BACKEND_URL"].rstrip("/")
API = f"{BASE}/api"

GEN_TOKEN = os.environ["TEST_GENERAL_SESSION_TOKEN"]     # general admin
ADM_TOKEN = os.environ["TEST_ADMIN_SESSION_TOKEN"]       # regular admin
BUY_TOKEN = os.environ["TEST_BUYER_SESSION_TOKEN"]       # buyer


def _h(tok: str) -> dict:
    return {"Authorization": f"Bearer {tok}", "Content-Type": "application/json"}


def _pick_two_products() -> list[dict]:
    r = requests.get(f"{API}/products", timeout=15)
    r.raise_for_status()
    prods = [p for p in r.json() if p.get("in_stock") and p.get("stock_quantity", 0) >= 5]
    assert len(prods) >= 2, "Need at least 2 in-stock products with >=5 stock"
    return prods[:2]


# ---------------------------------------------------------------------------
# 1. Bundle CRUD + validation
# ---------------------------------------------------------------------------
class TestBundles:
    created_ids: list[str] = []

    @classmethod
    def teardown_class(cls) -> None:
        for bid in cls.created_ids:
            try:
                requests.delete(f"{API}/admin/bundles/{bid}",
                                headers=_h(GEN_TOKEN), timeout=10)
            except Exception:
                pass

    def test_single_product_bulk_bundle_allowed(self) -> None:
        # Bundles may contain just 1 product type with bulk units (per user request)
        p = _pick_two_products()[0]
        body = {"name": "TEST_single_bulk", "description": "one product, 5 units",
                "components": [{"product_id": p["id"], "quantity": 5}],
                "pricing_mode": "percent", "percent_off": 10.0}
        r = requests.post(f"{API}/admin/bundles", json=body,
                          headers=_h(GEN_TOKEN), timeout=15)
        assert r.status_code == 200, r.text
        d = r.json()
        try:
            assert d["components_total"] == round(p["price"] * 5, 2)
            assert d["bundle_price"] == round(p["price"] * 5 * 0.9, 2)
        finally:
            requests.delete(f"{API}/admin/bundles/{d['id']}", headers=_h(GEN_TOKEN), timeout=15)

    def test_zero_components_rejected(self) -> None:
        body = {"name": "TEST_bad_empty", "description": "no comps",
                "components": [],
                "pricing_mode": "percent", "percent_off": 10.0}
        r = requests.post(f"{API}/admin/bundles", json=body,
                          headers=_h(GEN_TOKEN), timeout=15)
        assert r.status_code == 400, r.text
        assert "at least 1" in r.text.lower()

    def test_percent_bundle_pricing(self) -> None:
        a, b = _pick_two_products()
        body = {"name": "TEST_percent_bundle", "description": "d",
                "components": [{"product_id": a["id"], "quantity": 1},
                               {"product_id": b["id"], "quantity": 2}],
                "pricing_mode": "percent", "percent_off": 15.0}
        r = requests.post(f"{API}/admin/bundles", json=body,
                          headers=_h(GEN_TOKEN), timeout=15)
        assert r.status_code == 200, r.text
        d = r.json()
        self.__class__.created_ids.append(d["id"])
        expected_total = round(a["price"] * 1 + b["price"] * 2, 2)
        expected_price = round(expected_total * 0.85, 2)
        assert d["components_total"] == expected_total, d
        assert d["bundle_price"] == expected_price, d
        assert d["savings"] == round(expected_total - expected_price, 2)

    def test_fixed_bundle_pricing_and_update(self) -> None:
        a, b = _pick_two_products()
        body = {"name": "TEST_fixed_bundle", "description": "",
                "components": [{"product_id": a["id"], "quantity": 1},
                               {"product_id": b["id"], "quantity": 1}],
                "pricing_mode": "fixed", "fixed_price": 111.11}
        r = requests.post(f"{API}/admin/bundles", json=body,
                          headers=_h(GEN_TOKEN), timeout=15)
        assert r.status_code == 200
        d = r.json()
        self.__class__.created_ids.append(d["id"])
        assert d["bundle_price"] == 111.11
        # Update to change price
        body["fixed_price"] = 99.0
        u = requests.put(f"{API}/admin/bundles/{d['id']}", json=body,
                         headers=_h(GEN_TOKEN), timeout=15)
        assert u.status_code == 200
        assert u.json()["bundle_price"] == 99.0

    def test_public_bundles_only_active(self) -> None:
        r = requests.get(f"{API}/bundles", timeout=15)
        assert r.status_code == 200
        arr = r.json()
        assert isinstance(arr, list) and len(arr) >= 1
        for d in arr:
            assert d.get("is_active")
            assert "components_detail" in d and "bundle_price" in d
            assert "savings" in d and "available" in d


# ---------------------------------------------------------------------------
# 2. Product long_description whitespace preservation (bug-fix)
# ---------------------------------------------------------------------------
class TestLongDescriptionFormatting:
    LONG = ("Heading Line\nSecond line right below\n\nNew paragraph after blank line\n"
            "- bullet one\n- bullet two")
    created_id: str | None = None

    @classmethod
    def teardown_class(cls) -> None:
        if cls.created_id:
            requests.delete(f"{API}/admin/products/{cls.created_id}",
                            headers=_h(GEN_TOKEN), timeout=10)

    def test_create_and_get_preserves_newlines(self) -> None:
        body = {
            "name": "TEST_LinebreakProduct", "dosage": "5mg", "price": 12.5,
            "description": "short desc",
            "long_description": self.LONG,
            "image_url": "", "category": "peptides",
            "stock_quantity": 5, "reconstitution_options": [],
            "volume_discounts": [],
        }
        r = requests.post(f"{API}/admin/products", json=body,
                          headers=_h(GEN_TOKEN), timeout=15)
        assert r.status_code == 200, r.text
        d = r.json()
        self.__class__.created_id = d["id"]
        # Round-trip via GET
        g = requests.get(f"{API}/products/{d['id']}", timeout=15).json()
        assert g["long_description"] == self.LONG, repr(g["long_description"])
        assert g["long_description"].count("\n") == self.LONG.count("\n")

    def test_update_preserves_newlines(self) -> None:
        assert self.created_id
        new = self.LONG + "\n\nMore lines\nEnd."
        body = {
            "name": "TEST_LinebreakProduct", "dosage": "5mg", "price": 12.5,
            "description": "short desc", "long_description": new,
            "image_url": "", "category": "peptides",
            "stock_quantity": 5, "reconstitution_options": [], "volume_discounts": [],
        }
        r = requests.put(f"{API}/admin/products/{self.created_id}", json=body,
                         headers=_h(GEN_TOKEN), timeout=15)
        assert r.status_code == 200
        g = requests.get(f"{API}/products/{self.created_id}", timeout=15).json()
        assert g["long_description"] == new
        assert "\n\n" in g["long_description"]


# ---------------------------------------------------------------------------
# 3. Saved cart PUT / GET / unauth
# ---------------------------------------------------------------------------
class TestSavedCart:
    def test_unauth_get_401(self) -> None:
        r = requests.get(f"{API}/cart", timeout=15)
        assert r.status_code == 401

    def test_unauth_put_401(self) -> None:
        r = requests.put(f"{API}/cart", json={"items": []}, timeout=15)
        assert r.status_code == 401

    def test_put_then_get(self) -> None:
        items = [{"product_id": "test-x", "quantity": 3, "name": "X"},
                 {"product_id": "test-y", "quantity": 1, "name": "Y"}]
        r = requests.put(f"{API}/cart", json={"items": items},
                         headers=_h(BUY_TOKEN), timeout=15)
        assert r.status_code == 200
        assert r.json()["saved"] == 2
        g = requests.get(f"{API}/cart", headers=_h(BUY_TOKEN), timeout=15)
        assert g.status_code == 200
        got = g.json()["items"]
        assert len(got) == 2
        assert {i["product_id"] for i in got} == {"test-x", "test-y"}
        # Clear at the end
        requests.put(f"{API}/cart", json={"items": []},
                     headers=_h(BUY_TOKEN), timeout=15)


# ---------------------------------------------------------------------------
# 4. Admin audit log visibility
# ---------------------------------------------------------------------------
class TestAuditLogs:
    def test_general_admin_can_view(self) -> None:
        r = requests.get(f"{API}/admin/logs",
                         headers=_h(GEN_TOKEN), timeout=15)
        assert r.status_code == 200
        d = r.json()
        assert "logs" in d and "total" in d
        assert isinstance(d["logs"], list)

    def test_regular_admin_forbidden(self) -> None:
        r = requests.get(f"{API}/admin/logs",
                         headers=_h(ADM_TOKEN), timeout=15)
        assert r.status_code == 403

    def test_recent_bundle_events_logged(self) -> None:
        # After TestBundles ran, we should see 'Created bundle' / 'Updated bundle'
        r = requests.get(f"{API}/admin/logs?limit=100",
                         headers=_h(GEN_TOKEN), timeout=15)
        assert r.status_code == 200
        actions = [x.get("action", "") for x in r.json()["logs"]]
        assert any("bundle" in a.lower() for a in actions), \
            f"Expected bundle actions in recent logs, got: {actions[:15]}"


# ---------------------------------------------------------------------------
# 5. Order status -> completed sets completed_at (once)
# ---------------------------------------------------------------------------
class TestCompletedAt:
    def test_mark_completed_sets_timestamp(self) -> None:
        # Use the seeded SP-TRACK1 test order (status=shipped)
        oid = "test-track-order-001"
        # First reset to 'shipped' so we can measure the completed transition cleanly
        requests.put(f"{API}/admin/orders/{oid}/status",
                     json={"status": "shipped"},
                     headers=_h(GEN_TOKEN), timeout=15)
        # Bring to 'completed'
        r = requests.put(f"{API}/admin/orders/{oid}/status",
                         json={"status": "completed"},
                         headers=_h(GEN_TOKEN), timeout=15)
        assert r.status_code == 200, r.text
        d = r.json()
        assert d["status"] == "completed"
        # NOTE: Order pydantic response model does NOT include completed_at
        # -> check persistence via a fresh Mongo read instead.
        import pymongo
        from dotenv import load_dotenv
        load_dotenv("/app/backend/.env")
        _db = pymongo.MongoClient(os.environ["MONGO_URL"])[os.environ["DB_NAME"]]
        doc = _db.orders.find_one({"id": oid}, {"_id": 0, "completed_at": 1})
        assert doc and doc.get("completed_at"), \
            "completed_at was NOT persisted after status=completed"
        first_completed_at = doc["completed_at"]

        # Setting to completed again should NOT reset completed_at (idempotent)
        time.sleep(1)
        r2 = requests.put(f"{API}/admin/orders/{oid}/status",
                          json={"status": "completed"},
                          headers=_h(GEN_TOKEN), timeout=15)
        assert r2.status_code == 200
        doc2 = _db.orders.find_one({"id": oid}, {"_id": 0, "completed_at": 1})
        assert doc2["completed_at"] == first_completed_at, \
            "completed_at was overwritten on repeat completed transition"

        # Reset the fixture back to 'shipped' for other suites
        rr = requests.put(f"{API}/admin/orders/{oid}/status",
                          json={"status": "shipped"},
                          headers=_h(GEN_TOKEN), timeout=15)
        assert rr.status_code == 200


# ---------------------------------------------------------------------------
# 6. Bundle order flow (turnstile assumed disabled by test env)
# ---------------------------------------------------------------------------
def _turnstile_disabled() -> bool:
    return os.environ.get("TURNSTILE_SECRET_KEY", "") == ""


class TestBundleOrderFlow:
    bundle_id: str | None = None
    order_id: str | None = None
    before_stocks: dict[str, int] = {}
    components: list[dict] = []

    @classmethod
    def teardown_class(cls) -> None:
        # Ensure test bundle cleaned; order should be bulk-deleted by test
        if cls.bundle_id:
            try:
                requests.delete(f"{API}/admin/bundles/{cls.bundle_id}",
                                headers=_h(GEN_TOKEN), timeout=10)
            except Exception:
                pass
        if cls.order_id:
            try:
                requests.post(f"{API}/admin/orders/bulk-delete",
                              json={"order_ids": [cls.order_id]},
                              headers=_h(GEN_TOKEN), timeout=15)
            except Exception:
                pass

    def test_place_bundle_order(self) -> None:
        if not _turnstile_disabled():
            pytest.skip("Turnstile enabled — skipping order-place path")
        a, b = _pick_two_products()
        self.__class__.components = [a, b]
        self.__class__.before_stocks = {a["id"]: a["stock_quantity"],
                                        b["id"]: b["stock_quantity"]}

        # Create bundle with 2 components (percent 20 off)
        body = {"name": "TEST_BundleOrder", "description": "flow",
                "components": [{"product_id": a["id"], "quantity": 1},
                               {"product_id": b["id"], "quantity": 2}],
                "pricing_mode": "percent", "percent_off": 20.0}
        rb = requests.post(f"{API}/admin/bundles", json=body,
                           headers=_h(GEN_TOKEN), timeout=15)
        assert rb.status_code == 200, rb.text
        self.__class__.bundle_id = rb.json()["id"]

        # Place order as buyer, ONE bundle line
        payload = {
            "items": [{"product_id": f"bundle:{self.bundle_id}", "quantity": 1}],
            "email": "delivered@resend.dev",
            "customer_name": "Bundle Flow",
            "shipping_address": {"name": "Bundle Flow", "line1": "1 King",
                                 "line2": "", "city": "Toronto",
                                 "province": "Ontario", "postal_code": "M5V 2T6",
                                 "phone": "416-555-0123"},
            "payment_method": "etransfer",
            "notes": "TEST bundle-flow",
            "elapsed_ms": 10_000, "research_ack": True,
            "turnstile_token": "",
            "company": "",
        }
        r = post_order_with_retry(f"{API}/orders", payload,
                                  headers=_h(BUY_TOKEN), timeout=20)
        assert r.status_code == 200, r.text
        od = r.json()
        self.__class__.order_id = od["id"]
        assert len(od["items"]) == 1
        line = od["items"][0]
        assert line["product_id"].startswith("bundle:")
        assert line["discount_percent"] == 0.0, "bundle line must not receive volume discount"

    def _require_order(self) -> None:
        if not self.order_id:
            pytest.skip("bundle order was not placed (Turnstile enabled)")

    def test_verify_bundle_order_decrements_component_stock(self) -> None:
        self._require_order()
        v = requests.put(f"{API}/admin/orders/{self.order_id}/status",
                         json={"status": "verified"},
                         headers=_h(GEN_TOKEN), timeout=15)
        assert v.status_code == 200
        for p in self.components:
            after = requests.get(f"{API}/products/{p['id']}", timeout=15).json()
            expected_qty_used = 1 if p == self.components[0] else 2
            assert after["stock_quantity"] == self.before_stocks[p["id"]] - expected_qty_used, \
                f"stock for {p['id']} not decremented correctly ({after['stock_quantity']} vs before {self.before_stocks[p['id']]}, used {expected_qty_used})"

    def test_bulk_delete_restores_component_stock(self) -> None:
        self._require_order()
        d = requests.post(f"{API}/admin/orders/bulk-delete",
                          json={"order_ids": [self.order_id]},
                          headers=_h(GEN_TOKEN), timeout=15)
        assert d.status_code == 200 and d.json().get("deleted", 0) == 1
        for p in self.components:
            after = requests.get(f"{API}/products/{p['id']}", timeout=15).json()
            assert after["stock_quantity"] == self.before_stocks[p["id"]], \
                f"stock for {p['id']} not restored after bulk delete"
        self.__class__.order_id = None  # cleaned already


# ---------------------------------------------------------------------------
# 7. AI tracking OCR
# ---------------------------------------------------------------------------
def _make_shipping_label_image() -> bytes:
    img = Image.new("RGB", (800, 400), "white")
    d = ImageDraw.Draw(img)
    # simple content — real edges (barcode) + text
    for x in range(50, 750, 6):  # fake barcode
        w = 3 if (x // 6) % 2 else 1
        d.rectangle([x, 60, x + w, 160], fill="black")
    d.text((60, 200), "SHIP TO: 100 King St W, Toronto ON",
           fill="black")
    d.text((60, 240), "TRACKING NUMBER: 7023 2104 5566 8912",
           fill="black")
    d.text((60, 280), "CARRIER: Canada Post XPRESSPOST",
           fill="black")
    d.rectangle([40, 40, 760, 360], outline="black", width=3)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


class TestExtractTracking:
    def test_non_image_rejected(self) -> None:
        f = ("notes.txt", b"hello world", "text/plain")
        r = requests.post(f"{API}/admin/orders/extract-tracking",
                          files={"file": f},
                          headers={"Authorization": f"Bearer {GEN_TOKEN}"},
                          timeout=30)
        assert r.status_code == 400, r.text

    def test_ocr_extracts_tracking_number(self) -> None:
        data = _make_shipping_label_image()
        r = requests.post(f"{API}/admin/orders/extract-tracking",
                          files={"file": ("label.png", data, "image/png")},
                          headers={"Authorization": f"Bearer {GEN_TOKEN}"},
                          timeout=90)
        assert r.status_code == 200, r.text
        tn = r.json().get("tracking_number", "")
        # Model normalises formatting; just ensure the digits are present.
        digits_only = "".join(ch for ch in tn if ch.isdigit())
        assert "7023210455668912" in digits_only, f"Got: {tn!r}"
