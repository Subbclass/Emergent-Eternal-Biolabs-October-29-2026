"""Iteration 53 — code-review fixes:
   1) POST /auth/set-password lets a signed-in Google-only user add a password (and later change it
      only with the current one); it never works anonymously.
   2) Cancelling or deleting an order releases the limited-use coupon slots it claimed; reinstating a
      cancelled order re-claims them.
   Orders are inserted straight into Mongo so the suite runs with Turnstile ARMED.
"""
from __future__ import annotations

import os
import re
import uuid
from collections.abc import Iterator
from datetime import datetime, timedelta, timezone

import pymongo
import pytest
import requests
from dotenv import load_dotenv

load_dotenv("/app/backend/.env")

with open("/app/frontend/.env") as fh:
    _m = re.search(r"REACT_APP_BACKEND_URL=(\S+)", fh.read())
API = f"{_m.group(1).rstrip('/')}/api"
ADMIN_H = {"Authorization": f"Bearer {os.environ['TEST_ADMIN_SESSION_TOKEN']}"}
SUPER_H = {"Authorization": f"Bearer {os.environ['TEST_SUPERADMIN_SESSION_TOKEN']}"}
BUYER_H = {"Authorization": f"Bearer {os.environ['TEST_BUYER_SESSION_TOKEN']}"}


def _iso(days: int = 0) -> str:
    return (datetime.now(timezone.utc) + timedelta(days=days)).isoformat()


@pytest.fixture(scope="module")
def db() -> pymongo.database.Database:
    return pymongo.MongoClient(os.environ["MONGO_URL"])[os.environ["DB_NAME"]]


# ---------------------------------------------------------------- set-password
@pytest.fixture
def google_user(db: pymongo.database.Database) -> Iterator[tuple[str, str, str]]:
    """A Google-style account (no password_hash) with a preview-only test session."""
    uid = f"test_setpw_{uuid.uuid4().hex[:8]}"
    email = f"{uid}@example.com"
    token = f"setpw_session_{uuid.uuid4().hex}"
    db.users.insert_one({"user_id": uid, "email": email, "name": "Set PW Tester", "picture": None,
                         "is_admin": False, "is_super_admin": False, "is_general_admin": False,
                         "is_blocked": False, "points": 0, "created_at": _iso()})
    db.user_sessions.insert_one({"user_id": uid, "session_token": token, "expires_at": _iso(1),
                                 "is_test": True, "created_at": _iso()})
    yield uid, email, token
    db.users.delete_one({"user_id": uid})
    db.user_sessions.delete_many({"user_id": uid})
    db.login_attempts.delete_many({"identifier": {"$regex": re.escape(email)}})


class TestSetPassword:
    def test_anonymous_rejected(self) -> None:
        r = requests.post(f"{API}/auth/set-password", json={"password": "GoodPass123!"}, timeout=15)
        assert r.status_code == 401

    def test_me_reports_has_password_false_for_google_account(self, google_user: tuple[str, str, str]) -> None:
        _, _, token = google_user
        me = requests.get(f"{API}/auth/me", headers={"Authorization": f"Bearer {token}"}, timeout=15)
        assert me.status_code == 200
        assert not me.json()["has_password"]

    def test_short_password_rejected(self, google_user: tuple[str, str, str]) -> None:
        _, _, token = google_user
        r = requests.post(f"{API}/auth/set-password", json={"password": "short"},
                          headers={"Authorization": f"Bearer {token}"}, timeout=15)
        assert r.status_code == 400 and "8" in r.json()["detail"]

    def test_google_user_adds_password_and_can_log_in_with_it(self, db: pymongo.database.Database,
                                                             google_user: tuple[str, str, str]) -> None:
        uid, email, token = google_user
        h = {"Authorization": f"Bearer {token}"}
        r = requests.post(f"{API}/auth/set-password", json={"password": "FirstPass123!"}, headers=h, timeout=15)
        assert r.status_code == 200
        assert r.json()["has_password"]
        assert db.users.find_one({"user_id": uid})["password_hash"].startswith("$2b$")
        assert requests.get(f"{API}/auth/me", headers=h, timeout=15).json()["has_password"]
        login = requests.post(f"{API}/auth/login", json={"email": email, "password": "FirstPass123!"}, timeout=15)
        assert login.status_code == 200
        assert login.json()["user_id"] == uid

    def test_changing_password_requires_the_current_one(self, google_user: tuple[str, str, str]) -> None:
        _, email, token = google_user
        h = {"Authorization": f"Bearer {token}"}
        assert requests.post(f"{API}/auth/set-password", json={"password": "FirstPass123!"}, headers=h, timeout=15).status_code == 200
        bad = requests.post(f"{API}/auth/set-password",
                            json={"password": "SecondPass123!", "current_password": "nope"}, headers=h, timeout=15)
        assert bad.status_code == 400
        assert "current password" in bad.json()["detail"].lower()
        missing = requests.post(f"{API}/auth/set-password", json={"password": "SecondPass123!"}, headers=h, timeout=15)
        assert missing.status_code == 400
        ok = requests.post(f"{API}/auth/set-password",
                           json={"password": "SecondPass123!", "current_password": "FirstPass123!"}, headers=h, timeout=15)
        assert ok.status_code == 200
        assert requests.post(f"{API}/auth/login", json={"email": email, "password": "SecondPass123!"}, timeout=15).status_code == 200
        assert requests.post(f"{API}/auth/login", json={"email": email, "password": "FirstPass123!"}, timeout=15).status_code == 401

    def test_password_account_me_reports_true(self) -> None:
        s = requests.Session()
        r = s.post(f"{API}/auth/login", json={"email": "password.tester@example.com", "password": "TestPass123!"}, timeout=15)
        if r.status_code != 200:
            pytest.skip("password.tester account not seeded")
        assert r.json()["has_password"]
        assert s.get(f"{API}/auth/me", timeout=15).json()["has_password"]


# ---------------------------------------------------------------- coupon slot rollback
@pytest.fixture
def limited_coupon(db: pymongo.database.Database) -> Iterator[dict]:
    code = f"TESTREL{uuid.uuid4().hex[:5].upper()}"
    r = requests.post(f"{API}/admin/coupons", headers=ADMIN_H, timeout=15,
                      json={"code": code, "discount_type": "percent", "discount_value": 10, "max_uses": 1})
    assert r.status_code == 200, r.text
    yield r.json()
    db.coupons.delete_one({"code": code})


def _insert_order(db: pymongo.database.Database, coupon_code: str, status: str = "pending") -> str:
    oid = f"test-rel-{uuid.uuid4().hex[:8]}"
    db.orders.insert_one({
        "id": oid, "order_number": f"SP-{oid[-6:].upper()}", "user_id": "test-buyer-001",
        "email": "buyer.tester@example.com", "customer_name": "Buyer Tester",
        "items": [{"product_id": "no-such-product", "name": "Peptide", "dosage": "5mg", "price": 50.0,
                   "quantity": 1, "discount_percent": 0.0}],
        "subtotal": 50.0, "discount_percent": 0.0, "discount_amount": 0.0, "rewards_discount": 0.0,
        "rewards_points_used": 0, "points_earned": 0, "coupon_code": coupon_code, "coupon_discount": 5.0,
        "coupons_applied": [{"code": coupon_code, "discount": 5.0}],
        "shipping_fee": 20.0, "total": 65.0, "status": status, "created_at": _iso(),
        "shipping_address": {"name": "Buyer Tester", "line1": "100 King St W", "line2": "", "city": "Toronto",
                             "province": "Ontario", "postal_code": "M5V 2T6", "phone": "416-555-0100"},
    })
    return oid


def _uses(db: pymongo.database.Database, code: str) -> int:
    return int(db.coupons.find_one({"code": code})["uses_count"])


def _set_status(oid: str, status: str) -> requests.Response:
    return requests.put(f"{API}/admin/orders/{oid}/status", headers=ADMIN_H, json={"status": status}, timeout=15)


class TestCouponSlotRollback:
    def test_cancel_releases_slot_and_coupon_validates_again(self, db: pymongo.database.Database, limited_coupon: dict) -> None:
        code = limited_coupon["code"]
        db.coupons.update_one({"code": code}, {"$set": {"uses_count": 1}})  # as if claimed at order creation
        oid = _insert_order(db, code)
        try:
            v = requests.post(f"{API}/coupons/validate", headers=BUYER_H, json={"code": code}, timeout=15)
            assert v.status_code == 400 and "expired" in v.json()["detail"].lower()
            assert _set_status(oid, "cancelled").status_code == 200
            assert _uses(db, code) == 0
            v2 = requests.post(f"{API}/coupons/validate", headers=BUYER_H, json={"code": code}, timeout=15)
            assert v2.status_code == 200, v2.text
        finally:
            db.orders.delete_one({"id": oid})

    def test_cancel_twice_never_goes_negative(self, db: pymongo.database.Database, limited_coupon: dict) -> None:
        code = limited_coupon["code"]
        oid = _insert_order(db, code)  # uses_count already 0
        try:
            assert _set_status(oid, "cancelled").status_code == 200
            assert _uses(db, code) == 0
            assert _set_status(oid, "cancelled").status_code == 200  # same status again: no transition
            assert _uses(db, code) == 0
        finally:
            db.orders.delete_one({"id": oid})

    def test_reinstating_cancelled_order_reclaims_slot(self, db: pymongo.database.Database, limited_coupon: dict) -> None:
        code = limited_coupon["code"]
        db.coupons.update_one({"code": code}, {"$set": {"uses_count": 1}})
        oid = _insert_order(db, code)
        try:
            assert _set_status(oid, "cancelled").status_code == 200
            assert _uses(db, code) == 0
            assert _set_status(oid, "pending").status_code == 200
            assert _uses(db, code) == 1
        finally:
            db.orders.delete_one({"id": oid})

    def test_delete_releases_slot(self, db: pymongo.database.Database, limited_coupon: dict) -> None:
        code = limited_coupon["code"]
        db.coupons.update_one({"code": code}, {"$set": {"uses_count": 1}})
        oid = _insert_order(db, code)
        r = requests.delete(f"{API}/admin/orders/{oid}", headers=SUPER_H, timeout=15)
        assert r.status_code == 200, r.text
        assert _uses(db, code) == 0
        assert not db.orders.find_one({"id": oid})

    def test_delete_of_already_cancelled_order_does_not_double_release(self, db: pymongo.database.Database, limited_coupon: dict) -> None:
        code = limited_coupon["code"]
        db.coupons.update_one({"code": code}, {"$set": {"uses_count": 1}})
        oid = _insert_order(db, code, status="cancelled")  # slot was released when it was cancelled
        r = requests.delete(f"{API}/admin/orders/{oid}", headers=SUPER_H, timeout=15)
        assert r.status_code == 200, r.text
        assert _uses(db, code) == 1

    def test_legacy_single_coupon_code_field_is_released(self, db: pymongo.database.Database, limited_coupon: dict) -> None:
        code = limited_coupon["code"]
        db.coupons.update_one({"code": code}, {"$set": {"uses_count": 1}})
        oid = _insert_order(db, code)
        db.orders.update_one({"id": oid}, {"$set": {"coupons_applied": []}})  # pre-stacking order shape
        try:
            assert _set_status(oid, "cancelled").status_code == 200
            assert _uses(db, code) == 0
        finally:
            db.orders.delete_one({"id": oid})


class TestDirectPaidJump:
    """API-only jumps straight into a paid status must run the same side-effects as 'verified'."""

    def test_pending_to_shipped_sets_verified_at_and_earns_points(self, db: pymongo.database.Database, limited_coupon: dict) -> None:
        before = int(db.users.find_one({"user_id": "test-buyer-001"})["points"])
        oid = _insert_order(db, limited_coupon["code"])
        try:
            r = _set_status(oid, "shipped")
            assert r.status_code == 200, r.text
            doc = db.orders.find_one({"id": oid})
            assert doc["status"] == "shipped" and doc.get("verified_at")
            rewards_on = bool((db.settings.find_one({"key": "store_settings"}) or {}).get("rewards_enabled", True))
            if rewards_on:
                assert doc["points_earned"] > 0
                assert int(db.users.find_one({"user_id": "test-buyer-001"})["points"]) == before + doc["points_earned"]
            assert _set_status(oid, "cancelled").status_code == 200  # claws the points back
            assert int(db.users.find_one({"user_id": "test-buyer-001"})["points"]) == before
        finally:
            db.orders.delete_one({"id": oid})
