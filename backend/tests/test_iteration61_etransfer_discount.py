"""Iteration 61 — e-Transfer discount (admin toggle + %, stacks with coupons) and payment-method reporting
   (admin stats `payment_methods`). Order-placing cases need Turnstile blanked (skip while armed)."""
from __future__ import annotations

import os
import re
import sys
import uuid
from collections.abc import Iterator

import pymongo
import pytest
import requests
from dotenv import load_dotenv

load_dotenv("/app/backend/.env")
sys.path.insert(0, "/app/backend")

with open("/app/frontend/.env") as fh:
    _m = re.search(r"REACT_APP_BACKEND_URL=(\S+)", fh.read())
API = f"{_m.group(1).rstrip('/')}/api"
ADMIN_H = {"Authorization": "Bearer general_test_session_token_001"}
TURNSTILE_ARMED = bool(os.environ.get("TURNSTILE_SECRET_KEY", "").strip())
SHIP_ADDR = {"name": "Disc Tester", "line1": "12 Lab Rd", "city": "Ottawa", "province": "ON",
             "postal_code": "K1A 0B1", "country": "Canada"}


@pytest.fixture(scope="module")
def db() -> pymongo.database.Database:
    return pymongo.MongoClient(os.environ["MONGO_URL"])[os.environ["DB_NAME"]]


@pytest.fixture(scope="module")
def settings_backup(db: pymongo.database.Database) -> Iterator[dict]:
    """Snapshot store settings and restore them after the module (the discount is left OFF, as it was)."""
    original = db.settings.find_one({"key": "store_settings"}, {"_id": 0})
    yield original
    db.settings.replace_one({"key": "store_settings"}, original)


def _settings_put(**changes: object) -> requests.Response:
    current = requests.get(f"{API}/admin/settings", headers=ADMIN_H, timeout=15).json()
    current.update(changes)
    return requests.put(f"{API}/admin/settings", headers=ADMIN_H, json=current, timeout=15)


def _product() -> dict:
    products = requests.get(f"{API}/products", timeout=15).json()
    return next(p for p in products if p["price"] >= 50 and p["in_stock"] and not p.get("volume_tiers"))


def _order_body(product_id: str, **extra: object) -> dict:
    body = {"items": [{"product_id": product_id, "quantity": 1}], "shipping_address": SHIP_ADDR,
            "payment_method": "etransfer", "elapsed_ms": 9999, "research_ack": True}
    body.update(extra)
    return body


# ------------------------------------------- settings + pricing (one class → one xdist worker; both mutate the global settings doc)
class TestSettingsAndPricing:
    def test_defaults_exposed_off_at_five_percent(self, settings_backup: dict) -> None:
        r = requests.get(f"{API}/admin/settings", headers=ADMIN_H, timeout=15)
        assert r.status_code == 200
        body = r.json()
        assert "etransfer_discount_enabled" in body
        assert float(body["etransfer_discount_percent"]) == pytest.approx(float(settings_backup.get("etransfer_discount_percent", 5.0)))

    def test_toggle_and_percent_persist_and_reach_public_settings(self, settings_backup: dict) -> None:
        assert _settings_put(etransfer_discount_enabled=True, etransfer_discount_percent=7.5).status_code == 200
        admin = requests.get(f"{API}/admin/settings", headers=ADMIN_H, timeout=15).json()
        assert admin["etransfer_discount_enabled"]
        assert admin["etransfer_discount_percent"] == 7.5
        public = requests.get(f"{API}/settings", timeout=15).json()
        assert public["etransfer_discount_enabled"]
        assert public["etransfer_discount_percent"] == 7.5
        assert _settings_put(etransfer_discount_enabled=False, etransfer_discount_percent=5.0).status_code == 200
        assert not requests.get(f"{API}/settings", timeout=15).json()["etransfer_discount_enabled"]

    def test_percent_out_of_range_rejected(self, settings_backup: dict) -> None:
        assert _settings_put(etransfer_discount_percent=150).status_code == 400
        assert _settings_put(etransfer_discount_percent=-1).status_code == 400

    @pytest.mark.skipif(TURNSTILE_ARMED, reason="order placement needs TURNSTILE_SECRET_KEY blanked")
    def test_etransfer_order_gets_percent_off_merch_total(self, discount_on: None, buyer: str) -> None:
        p = _product()
        order = _place(_order_body(p["id"]), buyer)
        expected = round(p["price"] * 0.05, 2)
        assert order["etransfer_discount"] == pytest.approx(expected)
        assert order["total"] == pytest.approx(round(p["price"] - expected + order["shipping_fee"], 2))

    @pytest.mark.skipif(TURNSTILE_ARMED, reason="order placement needs TURNSTILE_SECRET_KEY blanked")
    def test_discount_stacks_on_top_of_coupon(self, discount_on: None, stackable_coupon: str, buyer: str) -> None:
        p = _product()
        order = _place(_order_body(p["id"], coupon_codes=[stackable_coupon]), buyer)
        coupon = round(p["price"] * 0.10, 2)
        expected = round((p["price"] - coupon) * 0.05, 2)
        assert order["coupon_discount"] == pytest.approx(coupon)
        assert order["etransfer_discount"] == pytest.approx(expected)
        assert order["total"] == pytest.approx(round(p["price"] - coupon - expected + order["shipping_fee"], 2))

    @pytest.mark.skipif(TURNSTILE_ARMED, reason="order placement needs TURNSTILE_SECRET_KEY blanked")
    def test_disabled_means_zero(self, settings_backup: dict, buyer: str) -> None:
        assert _settings_put(etransfer_discount_enabled=False).status_code == 200
        order = _place(_order_body(_product()["id"], package_protection=True), buyer)
        assert order["etransfer_discount"] == 0.0
        base = round(_product()["price"] + order["shipping_fee"], 2)
        assert order["package_protection"] == pytest.approx(round(base * 0.02, 2))
        assert order["total"] == pytest.approx(round(base + order["package_protection"], 2))

    @pytest.mark.skipif(TURNSTILE_ARMED, reason="order placement needs TURNSTILE_SECRET_KEY blanked")
    def test_card_orders_get_no_discount(self, discount_on: None, buyer: str) -> None:
        assert _settings_put(card_payments_enabled=True).status_code == 200
        order = _place(_order_body(_product()["id"], payment_method="card"), buyer)
        assert order["etransfer_discount"] == 0.0
        assert order["card_fee"] > 0

    @pytest.mark.skipif(TURNSTILE_ARMED, reason="order placement needs TURNSTILE_SECRET_KEY blanked")
    def test_rewards_apply_after_discount(self, discount_on: None, rich_buyer: str) -> None:
        p = _product()
        order = _place(_order_body(p["id"], redeem_points=True), rich_buyer)
        disc = round(p["price"] * 0.05, 2)
        assert order["etransfer_discount"] == pytest.approx(disc)
        assert order["rewards_discount"] > 0
        assert order["total"] == pytest.approx(round(p["price"] - disc - order["rewards_discount"] + order["shipping_fee"], 2))

    def test_boundaries_accepted_and_non_admin_rejected(self, settings_backup: dict) -> None:
        assert _settings_put(etransfer_discount_percent=0).status_code == 200
        assert _settings_put(etransfer_discount_percent=100).status_code == 200
        assert _settings_put(etransfer_discount_percent=5.0, etransfer_discount_enabled=False).status_code == 200
        r = requests.put(f"{API}/admin/settings", headers={"Authorization": "Bearer buyer_test_session_token_001"},
                         json={"etransfer_discount_enabled": True}, timeout=15)
        assert r.status_code in (401, 403)


# ---------------------------------------------------------------- stats
class TestStats:
    def test_payment_methods_breakdown_present(self) -> None:
        r = requests.get(f"{API}/admin/stats", headers=ADMIN_H, timeout=20)
        assert r.status_code == 200
        rows = r.json()["payment_methods"]
        assert isinstance(rows, list) and rows, "fixture order SP-TRACK1 is shipped, so at least one row"
        for row in rows:
            assert {"method", "label", "orders", "revenue", "orders_30d", "revenue_30d", "share"} <= set(row)
            assert row["method"] in ("etransfer", "card", "credit", "crypto")
        assert sum(r["share"] for r in rows) == pytest.approx(100.0, abs=0.5)

    def test_pending_orders_not_counted(self, db: pymongo.database.Database) -> None:
        before = {r["method"]: r["orders"] for r in requests.get(f"{API}/admin/stats", headers=ADMIN_H, timeout=20).json()["payment_methods"]}
        oid = f"test-pend-{uuid.uuid4().hex[:6]}"
        db.orders.insert_one({"id": oid, "order_number": f"SP-PX{uuid.uuid4().hex[:4].upper()}", "user_id": "test-buyer-001",
                              "items": [], "total": 99.0, "payment_method": "crypto", "status": "pending",
                              "created_at": "2026-01-01T00:00:00+00:00"})
        try:
            after = {r["method"]: r["orders"] for r in requests.get(f"{API}/admin/stats", headers=ADMIN_H, timeout=20).json()["payment_methods"]}
            assert after.get("crypto", 0) == before.get("crypto", 0)
        finally:
            db.orders.delete_one({"id": oid})

    def test_legacy_stripe_card_orders_counted_as_credit(self, db: pymongo.database.Database) -> None:
        oid = f"test-credit-{uuid.uuid4().hex[:6]}"
        db.orders.insert_one({"id": oid, "order_number": f"SP-CR{uuid.uuid4().hex[:4].upper()}", "user_id": "test-buyer-001",
                              "email": "buyer.tester@example.com", "items": [], "subtotal": 10.0, "total": 10.0,
                              "payment_method": "card", "stripe_session_id": "cs_test_legacy", "status": "completed",
                              "created_at": "2026-01-01T00:00:00+00:00"})
        try:
            rows = {r["method"]: r for r in requests.get(f"{API}/admin/stats", headers=ADMIN_H, timeout=20).json()["payment_methods"]}
            assert rows["credit"]["orders"] >= 1
            assert rows["credit"]["label"] == "Credit Card"
        finally:
            db.orders.delete_one({"id": oid})


# ---------------------------------------------------------------- pricing helpers
@pytest.fixture
def discount_on(settings_backup: dict) -> Iterator[None]:
    assert _settings_put(etransfer_discount_enabled=True, etransfer_discount_percent=5.0).status_code == 200
    yield
    _settings_put(etransfer_discount_enabled=False, card_payments_enabled=bool(settings_backup.get("card_payments_enabled")))


class TestEmailLines:
    def test_discount_line_present_only_when_positive(self) -> None:
        import emails
        with_disc = emails._discount_lines({"items": [], "etransfer_discount": 4.5, "coupons_applied": []})
        assert "e-Transfer discount" in with_disc and "4.50" in with_disc
        assert "e-Transfer discount" not in emails._discount_lines({"items": [], "etransfer_discount": 0})


@pytest.fixture
def stackable_coupon(db: pymongo.database.Database) -> Iterator[str]:
    code = f"STK{uuid.uuid4().hex[:5].upper()}"
    r = requests.post(f"{API}/admin/coupons", headers=ADMIN_H, timeout=15,
                      json={"code": code, "discount_type": "percent", "discount_value": 10, "stackable": True})
    assert r.status_code == 200, r.text
    yield code
    db.coupons.delete_one({"code": code})


def _place(body: dict, token: str) -> dict:
    r = requests.post(f"{API}/orders", json=body, headers={"Authorization": f"Bearer {token}"}, timeout=30)
    assert r.status_code == 200, r.text
    return r.json()


@pytest.fixture
def buyer(db: pymongo.database.Database) -> Iterator[str]:
    """Fresh user per test — the per-user 30s order cooldown would otherwise serialise the suite."""
    yield from _make_buyer(db, points=0)


@pytest.fixture
def rich_buyer(db: pymongo.database.Database) -> Iterator[str]:
    yield from _make_buyer(db, points=1000)


def _make_buyer(db: pymongo.database.Database, points: int) -> Iterator[str]:
    uid = f"test_etd_{uuid.uuid4().hex[:8]}"
    token = f"etd_session_{uuid.uuid4().hex}"
    db.users.insert_one({"user_id": uid, "email": f"{uid}@example.com", "name": "Disc Tester", "picture": None,
                         "is_admin": False, "is_super_admin": False, "is_general_admin": False, "is_blocked": False, "points": points})
    db.user_sessions.insert_one({"user_id": uid, "session_token": token, "expires_at": "2099-01-01T00:00:00+00:00", "is_test": True})
    yield token
    db.orders.delete_many({"user_id": uid})
    db.user_sessions.delete_many({"user_id": uid})
    db.users.delete_one({"user_id": uid})
