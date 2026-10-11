"""Iteration 19 — Coupon system e2e:
- Admin CRUD + validation
- Public /coupons/validate
- Order-with-coupon math (percent, fixed, max_uses lifecycle, rewards cap)
- Analytics aggregation
Requires TURNSTILE_SECRET_KEY blank in /app/backend/.env for order placement.
"""
import re
import time
import uuid
import pytest
import requests
from typing import Iterator
from pathlib import Path

# --- Load env from /app/backend/.env (dotenv-style, cheap) ---
ENV_PATH = Path("/app/backend/.env")
_env = {}
for line in ENV_PATH.read_text().splitlines():
    if "=" in line and not line.strip().startswith("#"):
        k, v = line.split("=", 1)
        _env[k.strip()] = v.strip().strip('"')

BASE_URL = "https://checkout-fix-50.preview.emergentagent.com"
ADMIN_TOKEN = _env.get("TEST_ADMIN_SESSION_TOKEN")
SUPER_TOKEN = _env.get("TEST_SUPERADMIN_SESSION_TOKEN")
BUYER_TOKEN = _env.get("TEST_BUYER_SESSION_TOKEN")

from _helpers import post_order_with_retry  # noqa: E402

pytestmark = pytest.mark.usefixtures("ensure_env")

# Suite convention: order-placing tests need TURNSTILE_SECRET_KEY blanked in backend/.env
requires_turnstile_off = pytest.mark.skipif(
    _env.get("TURNSTILE_SECRET_KEY", "") != "",
    reason="Turnstile enabled — skipping order-place path")


@pytest.fixture(scope="session")
def ensure_env() -> Iterator[None]:
    assert ADMIN_TOKEN and BUYER_TOKEN, "Test tokens missing in .env"
    r = requests.get(f"{BASE_URL}/api/settings", timeout=10)
    assert r.status_code == 200, "Backend not reachable"
    yield


@pytest.fixture(scope="module")
def admin_h() -> dict:
    return {"Authorization": f"Bearer {ADMIN_TOKEN}"}


@pytest.fixture(scope="module")
def buyer_h() -> dict:
    return {"Authorization": f"Bearer {BUYER_TOKEN}"}


# --- Test data cleanup registry ---
_created_coupon_ids = []
_created_order_ids = []


def _register_coupon(cid: str) -> None:
    _created_coupon_ids.append(cid)


def _register_order(oid: str) -> None:
    _created_order_ids.append(oid)


@pytest.fixture(scope="module", autouse=True)
def _cleanup() -> Iterator[None]:
    yield
    admin_h = {"Authorization": f"Bearer {ADMIN_TOKEN}"}
    # Cancel test orders
    for oid in _created_order_ids:
        try:
            requests.put(f"{BASE_URL}/api/admin/orders/{oid}/status",
                         headers=admin_h, json={"status": "cancelled"}, timeout=10)
        except Exception:
            pass
    # Delete test coupons
    for cid in _created_coupon_ids:
        try:
            requests.delete(f"{BASE_URL}/api/admin/coupons/{cid}", headers=admin_h, timeout=10)
        except Exception:
            pass
    # Restore buyer points to 500
    try:
        from pymongo import MongoClient
        MongoClient(_env["MONGO_URL"])[_env["DB_NAME"]].users.update_one(
            {"email": "buyer.tester@example.com"}, {"$set": {"points": 500}})
    except Exception:
        pass


def _rand(prefix: str = "TEST") -> str:
    return f"{prefix}{uuid.uuid4().hex[:6].upper()}"


# ---------- Admin CRUD + validation ----------

class TestCouponAdminCRUD:
    def test_create_percent_coupon(self, admin_h: dict) -> None:
        code = _rand("TESTPCT")
        r = requests.post(f"{BASE_URL}/api/admin/coupons", headers=admin_h,
                          json={"code": code, "discount_type": "percent",
                                "discount_value": 10, "max_uses": 5}, timeout=10)
        assert r.status_code == 200, r.text
        d = r.json()
        assert d["code"] == code
        assert d["discount_type"] == "percent"
        assert d["discount_value"] == 10
        assert d["max_uses"] == 5
        assert d["uses_count"] == 0
        assert not d["expires_at"]
        assert d["created_by"] == "admin.tester@example.com"
        _register_coupon(d["id"])

    def test_create_fixed_coupon_with_expiry(self, admin_h: dict) -> None:
        code = _rand("TESTFIX")
        future = "2099-01-01T00:00:00+00:00"
        r = requests.post(f"{BASE_URL}/api/admin/coupons", headers=admin_h,
                          json={"code": code, "discount_type": "fixed",
                                "discount_value": 15, "expires_at": future}, timeout=10)
        assert r.status_code == 200, r.text
        d = r.json()
        assert d["discount_type"] == "fixed"
        assert d["discount_value"] == 15
        assert d["expires_at"]
        _register_coupon(d["id"])

    def test_auto_generated_code(self, admin_h: dict) -> None:
        r = requests.post(f"{BASE_URL}/api/admin/coupons", headers=admin_h,
                          json={"discount_type": "percent", "discount_value": 5}, timeout=10)
        assert r.status_code == 200, r.text
        d = r.json()
        assert re.match(r"^[A-Z0-9]{8}$", d["code"]), f"bad auto code: {d['code']}"
        _register_coupon(d["id"])

    def test_duplicate_code_rejected(self, admin_h: dict) -> None:
        code = _rand("TESTDUP")
        r1 = requests.post(f"{BASE_URL}/api/admin/coupons", headers=admin_h,
                           json={"code": code, "discount_type": "fixed", "discount_value": 5}, timeout=10)
        assert r1.status_code == 200
        _register_coupon(r1.json()["id"])
        r2 = requests.post(f"{BASE_URL}/api/admin/coupons", headers=admin_h,
                           json={"code": code, "discount_type": "fixed", "discount_value": 5}, timeout=10)
        assert r2.status_code == 400
        assert "already exists" in r2.json()["detail"].lower()

    def test_percent_over_100_rejected(self, admin_h: dict) -> None:
        r = requests.post(f"{BASE_URL}/api/admin/coupons", headers=admin_h,
                          json={"discount_type": "percent", "discount_value": 150}, timeout=10)
        assert r.status_code == 400

    def test_negative_value_rejected(self, admin_h: dict) -> None:
        r = requests.post(f"{BASE_URL}/api/admin/coupons", headers=admin_h,
                          json={"discount_type": "fixed", "discount_value": -10}, timeout=10)
        assert r.status_code == 400

    def test_past_expiry_rejected(self, admin_h: dict) -> None:
        r = requests.post(f"{BASE_URL}/api/admin/coupons", headers=admin_h,
                          json={"discount_type": "percent", "discount_value": 5,
                                "expires_at": "2000-01-01T00:00:00+00:00"}, timeout=10)
        assert r.status_code == 400

    def test_zero_max_uses_rejected(self, admin_h: dict) -> None:
        r = requests.post(f"{BASE_URL}/api/admin/coupons", headers=admin_h,
                          json={"discount_type": "percent", "discount_value": 5, "max_uses": 0}, timeout=10)
        assert r.status_code == 400

    def test_bad_code_chars_rejected(self, admin_h: dict) -> None:
        r = requests.post(f"{BASE_URL}/api/admin/coupons", headers=admin_h,
                          json={"code": "bad code!", "discount_type": "percent",
                                "discount_value": 5}, timeout=10)
        assert r.status_code == 400

    def test_non_admin_cannot_create(self, buyer_h: dict) -> None:
        r = requests.post(f"{BASE_URL}/api/admin/coupons", headers=buyer_h,
                          json={"discount_type": "percent", "discount_value": 5}, timeout=10)
        assert r.status_code == 403

    def test_non_admin_cannot_list(self, buyer_h: dict) -> None:
        r = requests.get(f"{BASE_URL}/api/admin/coupons", headers=buyer_h, timeout=10)
        assert r.status_code == 403

    def test_list_returns_summary_and_status(self, admin_h: dict) -> None:
        r = requests.get(f"{BASE_URL}/api/admin/coupons", headers=admin_h, timeout=10)
        assert r.status_code == 200
        d = r.json()
        assert "coupons" in d and "summary" in d
        s = d["summary"]
        for k in ("total", "unused", "live", "expired", "total_redemptions",
                  "total_discount_given", "coupon_revenue"):
            assert k in s, f"missing {k}"
        # every coupon should have derived analytics fields
        for c in d["coupons"]:
            assert c["status"] in ("unused", "live", "expired")
            for k in ("orders", "paid_orders", "discount_given", "revenue"):
                assert k in c

    def test_delete_unknown_coupon(self, admin_h: dict) -> None:
        r = requests.delete(f"{BASE_URL}/api/admin/coupons/does-not-exist", headers=admin_h, timeout=10)
        assert r.status_code == 404

    def test_non_admin_cannot_delete(self, buyer_h: dict, admin_h: dict) -> None:
        # create one first
        r = requests.post(f"{BASE_URL}/api/admin/coupons", headers=admin_h,
                          json={"discount_type": "fixed", "discount_value": 1}, timeout=10)
        cid = r.json()["id"]
        _register_coupon(cid)
        r2 = requests.delete(f"{BASE_URL}/api/admin/coupons/{cid}", headers=buyer_h, timeout=10)
        assert r2.status_code == 403


# ---------- /coupons/validate ----------

class TestCouponValidate:
    def test_valid_code(self, admin_h: dict, buyer_h: dict) -> None:
        code = _rand("TESTVAL")
        r = requests.post(f"{BASE_URL}/api/admin/coupons", headers=admin_h,
                          json={"code": code, "discount_type": "percent",
                                "discount_value": 25}, timeout=10)
        _register_coupon(r.json()["id"])
        # buyer validates
        r2 = requests.post(f"{BASE_URL}/api/coupons/validate", headers=buyer_h,
                           json={"code": code}, timeout=10)
        assert r2.status_code == 200
        d = r2.json()
        assert d["valid"]
        assert d["code"] == code
        assert d["discount_type"] == "percent"
        assert d["discount_value"] == 25

    def test_case_insensitive(self, admin_h: dict, buyer_h: dict) -> None:
        code = _rand("TESTCASE")
        r = requests.post(f"{BASE_URL}/api/admin/coupons", headers=admin_h,
                          json={"code": code, "discount_type": "fixed",
                                "discount_value": 3}, timeout=10)
        _register_coupon(r.json()["id"])
        r2 = requests.post(f"{BASE_URL}/api/coupons/validate", headers=buyer_h,
                           json={"code": code.lower()}, timeout=10)
        assert r2.status_code == 200
        assert r2.json()["code"] == code

    def test_unknown_returns_404(self, buyer_h: dict) -> None:
        r = requests.post(f"{BASE_URL}/api/coupons/validate", headers=buyer_h,
                          json={"code": "NEVERGENERATED123"}, timeout=10)
        assert r.status_code == 404

    def test_unauthenticated(self) -> None:
        r = requests.post(f"{BASE_URL}/api/coupons/validate",
                          json={"code": "ANY"}, timeout=10)
        assert r.status_code == 401

    def test_expired_by_date(self, admin_h: dict, buyer_h: dict) -> None:
        # Insert directly with expired date (server rejects past dates in create)
        from pymongo import MongoClient
        db = MongoClient(_env["MONGO_URL"])[_env["DB_NAME"]]
        code = _rand("TESTEXPD")
        cid = str(uuid.uuid4())
        db.coupons.insert_one({
            "id": cid, "code": code, "discount_type": "percent", "discount_value": 10,
            "max_uses": None, "expires_at": "2000-01-01T00:00:00+00:00",
            "uses_count": 0, "created_at": "2024-01-01T00:00:00+00:00",
            "created_by": "admin.tester@example.com"})
        _register_coupon(cid)
        r = requests.post(f"{BASE_URL}/api/coupons/validate", headers=buyer_h,
                          json={"code": code}, timeout=10)
        assert r.status_code == 400
        assert "expired" in r.json()["detail"].lower()


# ---------- Order-with-coupon math ----------

# Simple product for math tests: pick lowest price so orders stay under free-shipping threshold ($300)
def _pick_product() -> dict:
    r = requests.get(f"{BASE_URL}/api/products", timeout=10)
    for p in r.json():
        if p.get("price", 0) < 100 and p.get("stock", 1) > 0:
            return p
    return r.json()[0]


def _base_shipping() -> dict:
    return {"name": "Test Buyer", "line1": "123 Test St", "city": "Toronto",
            "province": "ON", "postal_code": "M5V 2N4", "country": "Canada",
            "phone": "6135551212"}


def _coupon_by_id(admin_h: dict, cid: str) -> dict:
    lst = requests.get(f"{BASE_URL}/api/admin/coupons", headers=admin_h, timeout=10).json()
    return next(c for c in lst["coupons"] if c["id"] == cid)


@requires_turnstile_off
class TestCouponOrders:
    def test_percent_coupon_wins_over_no_volume_discount(self, admin_h: dict, buyer_h: dict) -> None:
        code = _rand("TESTPCT")
        # 10% off
        r = requests.post(f"{BASE_URL}/api/admin/coupons", headers=admin_h,
                          json={"code": code, "discount_type": "percent",
                                "discount_value": 10}, timeout=10)
        _register_coupon(r.json()["id"])

        prod = _pick_product()
        qty = 2
        payload = {"items": [{"product_id": prod["id"], "quantity": qty}],
                   "shipping_address": _base_shipping(),
                   "coupon_code": code, "elapsed_ms": 5000, "research_ack": True}
        rr = post_order_with_retry(f"{BASE_URL}/api/orders", payload,
                                    headers=buyer_h, timeout=20)
        assert rr.status_code == 200, rr.text
        o = rr.json()
        _register_order(o["id"])

        subtotal = round(prod["price"] * qty, 2)
        # No stacking: when the coupon wins, the bulk discount is dropped entirely
        assert o["coupon_code"] == code
        assert o["discount_amount"] == 0.0, "bulk discount must be dropped when coupon wins"
        expected_coupon = round(subtotal * 0.10, 2)
        assert o["coupon_discount"] == expected_coupon
        expected_total = round(subtotal - expected_coupon - o["rewards_discount"] + o["shipping_fee"], 2)
        assert o["total"] == expected_total, f"total {o['total']} != expected {expected_total}"

    def test_fixed_coupon_capped_at_subtotal(self, admin_h: dict, buyer_h: dict) -> None:
        time.sleep(32)  # respect per-user cooldown
        # Coupon larger than order total to test cap
        code = _rand("TESTBIG")
        r = requests.post(f"{BASE_URL}/api/admin/coupons", headers=admin_h,
                          json={"code": code, "discount_type": "fixed",
                                "discount_value": 100000}, timeout=10)
        _register_coupon(r.json()["id"])

        prod = _pick_product()
        payload = {"items": [{"product_id": prod["id"], "quantity": 1}],
                   "shipping_address": _base_shipping(),
                   "coupon_code": code, "elapsed_ms": 5000, "research_ack": True}
        rr = post_order_with_retry(f"{BASE_URL}/api/orders", payload,
                                    headers=buyer_h, timeout=20)
        assert rr.status_code == 200, rr.text
        o = rr.json()
        _register_order(o["id"])

        # Coupon wins (bulk dropped): capped at the full subtotal
        assert o["discount_amount"] == 0.0
        assert o["coupon_discount"] == round(prod["price"], 2)
        # Merch fully covered; total = shipping only (rewards=0 since after_coupon=0)
        assert o["total"] == round(o["shipping_fee"], 2)

    def test_uses_count_and_status_flip_unused_to_live(self, admin_h: dict, buyer_h: dict) -> None:
        time.sleep(32)
        code = _rand("TESTLIVE")
        r = requests.post(f"{BASE_URL}/api/admin/coupons", headers=admin_h,
                          json={"code": code, "discount_type": "percent",
                                "discount_value": 5, "max_uses": 3}, timeout=10)
        _register_coupon(r.json()["id"])

        prod = _pick_product()
        payload = {"items": [{"product_id": prod["id"], "quantity": 1}],
                   "shipping_address": _base_shipping(),
                   "coupon_code": code, "elapsed_ms": 5000, "research_ack": True}
        rr = post_order_with_retry(f"{BASE_URL}/api/orders", payload,
                                    headers=buyer_h, timeout=20)
        assert rr.status_code == 200
        _register_order(rr.json()["id"])

        lst = requests.get(f"{BASE_URL}/api/admin/coupons", headers=admin_h, timeout=10).json()
        c = next(c for c in lst["coupons"] if c["code"] == code)
        assert c["uses_count"] == 1
        assert c["status"] == "live"

    def test_rewards_cap_against_after_coupon(self, admin_h: dict, buyer_h: dict) -> None:
        """Rewards redemption must be capped at (merch_total - coupon_discount)."""
        time.sleep(32)
        # Ensure buyer has plenty of points
        from pymongo import MongoClient
        db = MongoClient(_env["MONGO_URL"])[_env["DB_NAME"]]
        db.users.update_one({"email": "buyer.tester@example.com"}, {"$set": {"points": 5000}})

        code = _rand("TESTCAP")
        # 50% off — makes cap significant
        r = requests.post(f"{BASE_URL}/api/admin/coupons", headers=admin_h,
                          json={"code": code, "discount_type": "percent",
                                "discount_value": 50}, timeout=10)
        _register_coupon(r.json()["id"])

        prod = _pick_product()
        payload = {"items": [{"product_id": prod["id"], "quantity": 1}],
                   "shipping_address": _base_shipping(),
                   "coupon_code": code, "redeem_points": True, "elapsed_ms": 5000, "research_ack": True}
        rr = post_order_with_retry(f"{BASE_URL}/api/orders", payload,
                                    headers=buyer_h, timeout=20)
        assert rr.status_code == 200, rr.text
        o = rr.json()
        _register_order(o["id"])

        merch = round(prod["price"] - o["discount_amount"], 2)
        after_coupon = round(merch - o["coupon_discount"], 2)
        # rewards_discount must be <= after_coupon (never exceed)
        assert o["rewards_discount"] <= after_coupon + 0.005, \
            f"rewards_discount {o['rewards_discount']} > after_coupon {after_coupon}"


# ---------- Once-per-user coupon limit (no order placement needed) ----------

class TestOncePerUserCoupon:
    def test_validate_blocks_second_use(self, admin_h: dict, buyer_h: dict) -> None:
        from pymongo import MongoClient
        db = MongoClient(_env["MONGO_URL"])[_env["DB_NAME"]]
        code = _rand("TESTONCEPU")
        r = requests.post(f"{BASE_URL}/api/admin/coupons", headers=admin_h,
                          json={"code": code, "discount_type": "percent",
                                "discount_value": 10, "once_per_user": True}, timeout=10)
        assert r.status_code == 200, r.text
        assert r.json()["once_per_user"]
        _register_coupon(r.json()["id"])

        # First validate passes (no prior use)
        v1 = requests.post(f"{BASE_URL}/api/coupons/validate", headers=buyer_h,
                           json={"code": code}, timeout=10)
        assert v1.status_code == 200, v1.text

        # Simulate a prior order that used the coupon
        oid = f"TEST_oncepu_{uuid.uuid4().hex[:8]}"
        db.orders.insert_one({"id": oid, "order_number": f"SP-OPU{uuid.uuid4().hex[:4].upper()}",
                              "user_id": "test-buyer-001", "email": "buyer.tester@example.com",
                              "items": [], "subtotal": 10.0, "total": 10.0, "status": "pending",
                              "coupon_code": code, "coupon_discount": 1.0,
                              "created_at": "2026-01-01T00:00:00+00:00"})
        try:
            v2 = requests.post(f"{BASE_URL}/api/coupons/validate", headers=buyer_h,
                               json={"code": code}, timeout=10)
            assert v2.status_code == 400
            assert "already used" in v2.json().get("detail", "").lower()
            # Cancelled orders free the coupon again
            db.orders.update_one({"id": oid}, {"$set": {"status": "cancelled"}})
            v3 = requests.post(f"{BASE_URL}/api/coupons/validate", headers=buyer_h,
                               json={"code": code}, timeout=10)
            assert v3.status_code == 200
        finally:
            db.orders.delete_one({"id": oid})

    def test_toggle_editable_on_existing_coupon(self, admin_h: dict) -> None:
        code = _rand("TESTOPUED")
        r = requests.post(f"{BASE_URL}/api/admin/coupons", headers=admin_h,
                          json={"code": code, "discount_type": "fixed", "discount_value": 5}, timeout=10)
        cid = r.json()["id"]
        _register_coupon(cid)
        assert not r.json()["once_per_user"]
        r2 = requests.put(f"{BASE_URL}/api/admin/coupons/{cid}", headers=admin_h,
                          json={"discount_type": "fixed", "discount_value": 5,
                                "once_per_user": True}, timeout=10)
        assert r2.status_code == 200, r2.text
        assert r2.json()["once_per_user"]


# ---------- No discount stacking: bigger of coupon vs bulk wins ----------

@requires_turnstile_off
class TestNoDiscountStacking:
    def test_bulk_bigger_drops_coupon_and_preserves_use(self, admin_h: dict, buyer_h: dict) -> None:
        """Volume discount beats a tiny coupon → coupon is NOT consumed or recorded."""
        time.sleep(32)
        code = _rand("TESTTINY")
        r = requests.post(f"{BASE_URL}/api/admin/coupons", headers=admin_h,
                          json={"code": code, "discount_type": "fixed",
                                "discount_value": 0.5}, timeout=10)
        cid = r.json()["id"]
        _register_coupon(cid)

        prod = _pick_product()
        qty = 10  # default tiers give 12% at 10+
        payload = {"items": [{"product_id": prod["id"], "quantity": qty}],
                   "shipping_address": _base_shipping(),
                   "coupon_code": code, "elapsed_ms": 5000, "research_ack": True}
        rr = post_order_with_retry(f"{BASE_URL}/api/orders", payload,
                                    headers=buyer_h, timeout=20)
        assert rr.status_code == 200, rr.text
        o = rr.json()
        _register_order(o["id"])

        assert o["discount_amount"] > 0.5, "bulk discount should apply and beat the tiny coupon"
        assert not o["coupon_code"], "losing coupon must not be recorded on the order"
        assert o["coupon_discount"] == 0.0
        # Coupon must not be consumed
        assert _coupon_by_id(admin_h, cid)["uses_count"] == 0

    def test_coupon_bigger_drops_bulk(self, admin_h: dict, buyer_h: dict) -> None:
        """A 50% coupon beats the volume discount → bulk dropped, line discount_percent zeroed."""
        time.sleep(32)
        code = _rand("TESTHALF")
        r = requests.post(f"{BASE_URL}/api/admin/coupons", headers=admin_h,
                          json={"code": code, "discount_type": "percent",
                                "discount_value": 50}, timeout=10)
        _register_coupon(r.json()["id"])

        prod = _pick_product()
        qty = 10
        payload = {"items": [{"product_id": prod["id"], "quantity": qty}],
                   "shipping_address": _base_shipping(),
                   "coupon_code": code, "elapsed_ms": 5000, "research_ack": True}
        rr = post_order_with_retry(f"{BASE_URL}/api/orders", payload,
                                    headers=buyer_h, timeout=20)
        assert rr.status_code == 200, rr.text
        o = rr.json()
        _register_order(o["id"])

        subtotal = round(prod["price"] * qty, 2)
        assert o["coupon_code"] == code
        assert o["discount_amount"] == 0.0
        assert all(it["discount_percent"] == 0.0 for it in o["items"])
        assert o["coupon_discount"] == round(subtotal * 0.5, 2)


# ---------- max_uses lifecycle: unused -> live/expired -> rejected ----------

@requires_turnstile_off
class TestMaxUsesLifecycle:
    @pytest.fixture(scope="class")
    @staticmethod
    def lifecycle(admin_h: dict, buyer_h: dict) -> dict:
        """Run the max_uses=1 lifecycle once; the tests below each assert one stage."""
        time.sleep(32)  # respect per-user order cooldown
        code = _rand("TESTONCE")
        r = requests.post(f"{BASE_URL}/api/admin/coupons", headers=admin_h,
                          json={"code": code, "discount_type": "fixed",
                                "discount_value": 5, "max_uses": 1}, timeout=10)
        cid = r.json()["id"]
        _register_coupon(cid)
        status_before = _coupon_by_id(admin_h, cid)["status"]

        payload = {"items": [{"product_id": _pick_product()["id"], "quantity": 1}],
                   "shipping_address": _base_shipping(),
                   "coupon_code": code, "elapsed_ms": 5000, "research_ack": True}
        first = post_order_with_retry(f"{BASE_URL}/api/orders", payload,
                                      headers=buyer_h, timeout=20)
        if first.status_code == 200:
            _register_order(first.json()["id"])
        coupon_after = _coupon_by_id(admin_h, cid)

        time.sleep(32)
        second = post_order_with_retry(f"{BASE_URL}/api/orders", payload,
                                       headers=buyer_h, timeout=20)
        if second.status_code == 200:
            _register_order(second.json()["id"])
        return {"code": code, "status_before": status_before,
                "first": first, "coupon_after": coupon_after, "second": second}

    def test_starts_unused(self, lifecycle: dict) -> None:
        assert lifecycle["status_before"] == "unused"

    def test_first_use_applies_discount(self, lifecycle: dict) -> None:
        first = lifecycle["first"]
        assert first.status_code == 200, first.text
        o = first.json()
        assert o["coupon_code"] == lifecycle["code"]
        assert o["coupon_discount"] == 5.0

    def test_expired_after_max_uses(self, lifecycle: dict) -> None:
        c = lifecycle["coupon_after"]
        assert c["uses_count"] == 1
        assert c["status"] == "expired", f"expected expired, got {c['status']}"

    def test_second_use_rejected(self, lifecycle: dict) -> None:
        second = lifecycle["second"]
        assert second.status_code == 400, second.text
        detail = second.json()["detail"].lower()
        assert "expired" in detail or "redeemed" in detail


# ---------- Analytics ----------

class TestCouponAnalytics:
    def test_analytics_reflects_orders(self, admin_h: dict) -> None:
        """Self-sufficient: seed a used coupon + paid order directly in Mongo,
        then assert /admin/coupons summary and per-coupon stats reflect them."""
        db, cid, oid, code = _seed_analytics_fixture()
        try:
            r = requests.get(f"{BASE_URL}/api/admin/coupons", headers=admin_h, timeout=10).json()
            _assert_analytics_summary(r, code)
            _assert_paid_only_revenue(r)
        finally:
            db.coupons.delete_one({"id": cid})
            db.orders.delete_one({"id": oid})


def _seed_analytics_fixture() -> tuple:
    from datetime import datetime, timezone
    from pymongo import MongoClient
    db = MongoClient(_env["MONGO_URL"])[_env["DB_NAME"]]
    code = f"TESTANLYT{uuid.uuid4().hex[:6].upper()}"
    cid = str(uuid.uuid4())
    oid = f"test-analytics-{uuid.uuid4().hex[:8]}"
    now = datetime.now(timezone.utc).isoformat()
    db.coupons.insert_one({
        "id": cid, "code": code, "discount_type": "fixed", "discount_value": 5.0,
        "max_uses": None, "expires_at": None, "uses_count": 1,
        "created_at": now, "created_by": "TEST_analytics"})
    db.orders.insert_one({
        "id": oid, "order_number": f"SP-ANLYT{uuid.uuid4().hex[:4].upper()}",
        "user_id": "test-buyer-001", "email": "buyer.tester@example.com",
        "customer_name": "Buyer Tester", "items": [],
        "subtotal": 100.0, "coupon_code": code, "coupon_discount": 5.0,
        "shipping_fee": 0.0, "total": 95.0, "status": "verified",
        "points_earned": 0, "rewards_points_used": 0, "created_at": now})
    return db, cid, oid, code


def _assert_analytics_summary(r: dict, code: str) -> None:
    s = r["summary"]
    assert s["total_redemptions"] >= 1
    assert s["total_discount_given"] >= 5.0
    row = next(c for c in r["coupons"] if c["code"] == code)
    assert row["orders"] >= 1
    assert row["paid_orders"] >= 1
    assert row["discount_given"] >= 5.0
    assert row["revenue"] >= 95.0


def _assert_paid_only_revenue(r: dict) -> None:
    # Per-coupon fields present; revenue counts only paid statuses
    for c in r["coupons"]:
        assert c["orders"] >= 0
        assert c["paid_orders"] >= 0
        if c["paid_orders"] == 0:
            assert c["revenue"] == 0.0
