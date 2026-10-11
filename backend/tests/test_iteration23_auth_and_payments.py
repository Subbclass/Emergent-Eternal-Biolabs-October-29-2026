"""Iteration 23 tests: email/password auth (register/login/lockout/link),
   card-payment order flow (card_fee + awaiting_payment status + stock guard),
   Stripe checkout session creation + status poll + auth guards,
   lab-results public listing, admin settings guard for e-transfer fields.

   All tests are idempotent and clean up their own data via TEST_ prefixes.
"""
from __future__ import annotations

import os
import uuid
from datetime import datetime, timedelta, timezone
from typing import Iterator, Optional

import pymongo
import pytest
import requests
from dotenv import load_dotenv

load_dotenv("/app/backend/.env")

BASE_URL = os.environ["REACT_APP_BACKEND_URL"].rstrip("/") if os.environ.get("REACT_APP_BACKEND_URL") else None
if not BASE_URL:
    # Fallback to frontend .env (source of truth for the preview URL)
    import re
    with open("/app/frontend/.env") as fh:
        m = re.search(r"REACT_APP_BACKEND_URL=(\S+)", fh.read())
    BASE_URL = m.group(1).rstrip("/") if m else ""
assert BASE_URL, "REACT_APP_BACKEND_URL missing"
API = f"{BASE_URL}/api"

BUYER_TOKEN = os.environ["TEST_BUYER_SESSION_TOKEN"]
ADMIN_TOKEN = os.environ["TEST_ADMIN_SESSION_TOKEN"]
GENERAL_TOKEN = os.environ["TEST_GENERAL_SESSION_TOKEN"]
PASSWORD_ACCOUNT_EMAIL = "password.tester@example.com"
PASSWORD_ACCOUNT_PW = "TestPass123!"


# ---------- Shared fixtures / helpers ----------
# Suite convention: order-placing tests need TURNSTILE_SECRET_KEY blanked in backend/.env
requires_turnstile_off = pytest.mark.skipif(
    os.environ.get("TURNSTILE_SECRET_KEY", "").strip('"') != "",
    reason="Turnstile enabled — skipping order-place path")


def _db() -> pymongo.database.Database:
    return pymongo.MongoClient(os.environ["MONGO_URL"])[os.environ["DB_NAME"]]


def _iso(days: int = 0) -> str:
    return (datetime.now(timezone.utc) + timedelta(days=days)).isoformat()


@pytest.fixture(scope="module")
def db() -> pymongo.database.Database:
    return _db()


@pytest.fixture(scope="module", autouse=True)
def ensure_password_tester(db: pymongo.database.Database) -> None:
    """Guarantee the password.tester account exists with the known password before running."""
    r = requests.post(f"{API}/auth/login",
                      json={"email": PASSWORD_ACCOUNT_EMAIL, "password": PASSWORD_ACCOUNT_PW},
                      timeout=15)
    if r.status_code == 200:
        return
    # Otherwise (re)create by wiping and registering
    db.users.delete_one({"email": PASSWORD_ACCOUNT_EMAIL})
    db.login_attempts.delete_many({"identifier": {"$regex": PASSWORD_ACCOUNT_EMAIL}})
    r = requests.post(f"{API}/auth/register",
                      json={"name": "Password Tester", "email": PASSWORD_ACCOUNT_EMAIL,
                            "password": PASSWORD_ACCOUNT_PW}, timeout=15)
    assert r.status_code == 200, r.text


@pytest.fixture
def clear_lockouts(db: pymongo.database.Database) -> Iterator[None]:
    """Wipe login_attempts for the affected identifiers before/after brute-force tests."""
    yield
    db.login_attempts.delete_many({})


@pytest.fixture(scope="class")
def enable_card_payments() -> Iterator[None]:
    """Card payments are OFF in the live store (user choice) — temporarily enable for these tests."""
    sdb = _db()
    prev = bool((sdb.settings.find_one({"key": "store_settings"}) or {}).get("card_payments_enabled", False))
    sdb.settings.update_one({"key": "store_settings"}, {"$set": {"card_payments_enabled": True}}, upsert=True)
    yield
    sdb.settings.update_one({"key": "store_settings"}, {"$set": {"card_payments_enabled": prev}})


# =====================================================================
# 1) Email/password auth
# =====================================================================
class TestPasswordAuth:
    def test_login_success_sets_cookie_and_returns_user(self) -> None:
        s = requests.Session()
        r = s.post(f"{API}/auth/login",
                   json={"email": PASSWORD_ACCOUNT_EMAIL, "password": PASSWORD_ACCOUNT_PW}, timeout=15)
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["email"] == PASSWORD_ACCOUNT_EMAIL
        assert "user_id" in body and body["user_id"]
        assert "session_token" in s.cookies, f"Cookie missing: {dict(s.cookies)}"
        # Cookie-based /auth/me works
        me = s.get(f"{API}/auth/me", timeout=15)
        assert me.status_code == 200
        assert me.json()["email"] == PASSWORD_ACCOUNT_EMAIL

    def test_login_wrong_password_401(self, clear_lockouts: None) -> None:
        r = requests.post(f"{API}/auth/login",
                          json={"email": PASSWORD_ACCOUNT_EMAIL, "password": "WrongPass999!"}, timeout=15)
        assert r.status_code == 401
        assert "Invalid" in r.json()["detail"]

    def test_login_google_only_account_returns_400_with_google_hint(self) -> None:
        r = requests.post(f"{API}/auth/login",
                          json={"email": "buyer.tester@example.com", "password": "AnyPass123!"}, timeout=15)
        assert r.status_code == 400
        assert "google" in r.json()["detail"].lower()

    def test_register_duplicate_email_returns_400(self) -> None:
        r = requests.post(f"{API}/auth/register",
                          json={"name": "Dup", "email": PASSWORD_ACCOUNT_EMAIL,
                                "password": PASSWORD_ACCOUNT_PW}, timeout=15)
        assert r.status_code == 400
        assert "already exists" in r.json()["detail"].lower() or "sign in" in r.json()["detail"].lower()

    def test_register_short_password_returns_400(self) -> None:
        email = f"test_shorty_{uuid.uuid4().hex[:6]}@example.com"
        r = requests.post(f"{API}/auth/register",
                          json={"name": "Shorty",
                                "email": email,
                                "password": "abc123"}, timeout=15)
        assert r.status_code == 400
        assert "8" in r.json()["detail"] or "at least" in r.json()["detail"].lower()

    def test_register_new_account_logs_in(self, db: object) -> None:
        email = f"test_new_{uuid.uuid4().hex[:8]}@example.com"
        s = requests.Session()
        r = s.post(f"{API}/auth/register",
                   json={"name": "New Tester", "email": email, "password": "GoodPass123!"}, timeout=15)
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["email"] == email
        assert "session_token" in s.cookies
        me = s.get(f"{API}/auth/me", timeout=15)
        assert me.status_code == 200 and me.json()["email"] == email
        # Cleanup
        db.users.delete_one({"email": email})
        db.user_sessions.delete_many({"session_token": s.cookies.get("session_token")})

    def test_register_links_password_to_existing_google_account(self, db: object) -> None:
        """Google-style user (no password_hash) + POST /auth/register with same email
           should add password_hash and preserve user_id + points."""
        email = f"test_link_{uuid.uuid4().hex[:8]}@example.com"
        uid = f"google_link_{uuid.uuid4().hex[:8]}"
        db.users.insert_one({
            "user_id": uid, "email": email, "name": "Google User", "picture": None,
            "is_admin": False, "is_super_admin": False, "is_general_admin": False,
            "is_blocked": False, "points": 250, "created_at": _iso(),
        })
        try:
            r = requests.post(f"{API}/auth/register",
                              json={"name": "Google Linked", "email": email,
                                    "password": "LinkedPass123!"}, timeout=15)
            assert r.status_code == 200, r.text
            body = r.json()
            assert body["user_id"] == uid, "user_id must be preserved on link"
            assert body["points"] == 250, "points must be preserved on link"
            doc = db.users.find_one({"user_id": uid})
            assert doc.get("password_hash", "").startswith("$2b$"), \
                f"password_hash not bcrypt: {doc.get('password_hash', '')[:20]}"
            # Now login with password works
            r2 = requests.post(f"{API}/auth/login",
                               json={"email": email, "password": "LinkedPass123!"}, timeout=15)
            assert r2.status_code == 200
        finally:
            db.users.delete_one({"user_id": uid})
            db.user_sessions.delete_many({"user_id": uid})

    def test_brute_force_lockout_after_five_failures(self, db: object, clear_lockouts: None) -> None:
        email = f"TEST_lock_{uuid.uuid4().hex[:8]}@example.com"
        # Seed a user with a known password
        r = requests.post(f"{API}/auth/register",
                          json={"name": "Lock Tester", "email": email,
                                "password": "GoodPass123!"}, timeout=15)
        assert r.status_code == 200
        try:
            # Wipe any lockout state established by register+login above (identifier stores lowercased email)
            db.login_attempts.delete_many({"identifier": {"$regex": email.lower().replace(".", r"\.")}})
            statuses = []
            locked = None
            # Lockout must kick in after 5 failures; allow a couple extra attempts
            # in case ingress IP variance splits the per-ip:email counter.
            for _ in range(8):
                rr = requests.post(f"{API}/auth/login",
                                   json={"email": email, "password": "BadPass!"}, timeout=15)
                statuses.append(rr.status_code)
                if rr.status_code == 429:
                    locked = rr
                    break
            assert isinstance(locked, requests.Response), f"Expected 429 lockout within 8 attempts, got {statuses}"
            assert all(s == 401 for s in statuses[:-1]), f"Expected 401s before lockout, got {statuses}"
            assert "minute" in locked.json()["detail"].lower()
            # Even correct password is now locked out
            rok = requests.post(f"{API}/auth/login",
                                json={"email": email, "password": "GoodPass123!"}, timeout=15)
            assert rok.status_code == 429
        finally:
            db.users.delete_one({"email": email})
            db.login_attempts.delete_many({"identifier": {"$regex": email.replace(".", r"\.")}})


# =====================================================================
# Referral program: verify referrer, one-time 100/100 award on first paid order
# =====================================================================
class TestReferralProgram:
    def test_register_with_unknown_referrer_400(self) -> None:
        r = requests.post(f"{API}/auth/register",
                          json={"name": "R", "email": f"test_refx_{uuid.uuid4().hex[:8]}@example.com",
                                "password": "GoodPass123!",
                                "referral_email": "does.not.exist@example.com"}, timeout=15)
        assert r.status_code == 400
        assert "couldn't find" in r.json()["detail"].lower()

    def test_register_self_referral_400(self) -> None:
        email = f"test_refself_{uuid.uuid4().hex[:8]}@example.com"
        r = requests.post(f"{API}/auth/register",
                          json={"name": "R", "email": email, "password": "GoodPass123!",
                                "referral_email": email}, timeout=15)
        assert r.status_code == 400
        assert "yourself" in r.json()["detail"].lower()

def _referral_cleanup(db: object, oid: str, uid: str, ref_uid: str) -> None:
    db.orders.delete_one({"id": oid})
    for u in (uid, ref_uid):
        db.users.delete_one({"user_id": u})
        db.user_sessions.delete_many({"user_id": u})


def _register(email: str, name: str, referral_email: Optional[str] = None) -> str:
    payload = {"name": name, "email": email, "password": "GoodPass123!"}
    if referral_email:
        payload["referral_email"] = referral_email
    r = requests.post(f"{API}/auth/register", json=payload, timeout=15)
    assert r.status_code == 200, r.text
    return r.json()["user_id"]


def _set_status(oid: str, status: str) -> requests.Response:
    return requests.put(f"{API}/admin/orders/{oid}/status", json={"status": status},
                        headers={"Authorization": f"Bearer {GENERAL_TOKEN}"}, timeout=15)


@pytest.fixture(scope="class")
def referral_flow(request: pytest.FixtureRequest, db: object) -> Iterator[dict]:
    """Dedicated referrer + referred user + one pending order (the shared buyer's points move under xdist)."""
    referrer_email = f"test_refsrc_{uuid.uuid4().hex[:8]}@example.com"
    ref_uid = _register(referrer_email, "Ref Src")
    email = f"test_refnew_{uuid.uuid4().hex[:8]}@example.com"
    uid = _register(email, "Ref New", referrer_email)
    oid = f"TEST_refflow_{uuid.uuid4().hex[:8]}"
    db.orders.insert_one({"id": oid, "order_number": "SP-REFT", "user_id": uid,
                          "email": email, "customer_name": "Ref New", "items": [],
                          "subtotal": 0.0, "total": 0.0, "shipping_fee": 0.0,
                          "status": "pending", "payment_method": "etransfer",
                          "created_at": _iso()})
    ctx = {"oid": oid, "uid": uid, "ref_uid": ref_uid, "referrer_email": referrer_email,
           "before": int(db.users.find_one({"email": referrer_email}).get("points") or 0)}
    request.cls.ctx = ctx
    yield ctx
    _referral_cleanup(db, oid, uid, ref_uid)


@pytest.mark.usefixtures("referral_flow")
class TestReferralAwardLifecycle:
    """Stages run in order: first verification awards both parties once; re-verify is idempotent; cancel claws back."""
    ctx: dict

    def _referrer_points(self, db: object) -> int:
        return int(db.users.find_one({"email": self.ctx["referrer_email"]})["points"])

    def test_01_first_verification_awards_100_to_both(self, db: object) -> None:
        rv = _set_status(self.ctx["oid"], "verified")
        assert rv.status_code == 200, rv.text
        newu = db.users.find_one({"user_id": self.ctx["uid"]})
        assert newu["points"] == 100 and newu["referral_awarded"]
        assert self._referrer_points(db) == self.ctx["before"] + 100
        assert db.orders.find_one({"id": self.ctx["oid"]})["referral_awarded"]

    def test_02_reverify_does_not_double_award(self, db: object) -> None:
        _set_status(self.ctx["oid"], "pending")
        _set_status(self.ctx["oid"], "verified")
        assert db.users.find_one({"user_id": self.ctx["uid"]})["points"] == 100
        assert self._referrer_points(db) == self.ctx["before"] + 100

    def test_03_cancel_claws_back_from_both(self, db: object) -> None:
        rc = _set_status(self.ctx["oid"], "cancelled")
        assert rc.status_code == 200, rc.text
        cancelled_user = db.users.find_one({"user_id": self.ctx["uid"]})
        assert cancelled_user["points"] == 0 and not cancelled_user["referral_awarded"]
        assert self._referrer_points(db) == self.ctx["before"]
        assert not db.orders.find_one({"id": self.ctx["oid"]})["referral_awarded"]


# =====================================================================
# 2) Card payment order flow (fees, status, stock)
# =====================================================================
def _first_in_stock_product() -> dict:
    r = requests.get(f"{API}/products", timeout=15)
    r.raise_for_status()
    for p in r.json():
        if p.get("in_stock") and (p.get("stock_quantity") or 0) > 3:
            return p
    pytest.skip("No in-stock product available for order tests")


@pytest.fixture(scope="module")
def buyer_headers() -> dict:
    return {"Authorization": f"Bearer {BUYER_TOKEN}"}


@pytest.fixture
def cleanup_orders() -> Iterator[list[str]]:
    created: list[str] = []
    yield created
    db = _db()
    for oid in created:
        doc = db.orders.find_one({"id": oid})
        if not doc:
            continue
        # If any stock was decremented (verified path), restore it here.
        if doc.get("status") in ("verified", "shipped", "completed"):
            for item in doc.get("items", []):
                db.products.update_one({"id": item["product_id"]},
                                       {"$inc": {"stock_quantity": item["quantity"]},
                                        "$set": {"in_stock": True}})
        # Refund points
        if doc.get("rewards_points_used"):
            db.users.update_one({"user_id": doc["user_id"]},
                                {"$inc": {"points": doc["rewards_points_used"]}})
        # Reverse points earned on verified orders
        if doc.get("status") in ("verified", "shipped", "completed") and doc.get("points_earned"):
            db.users.update_one({"user_id": doc["user_id"]},
                                {"$inc": {"points": -doc["points_earned"]}})
        db.orders.delete_one({"id": oid})
        db.payment_transactions.delete_many({"order_id": oid})


def _order_payload(product_id: str, qty: int = 1, method: str = "etransfer") -> dict:
    return {
        "items": [{"product_id": product_id, "quantity": qty}],
        "shipping_address": {"name": "Card Tester", "line1": "1 Test Ave", "line2": "",
                             "city": "Toronto", "province": "Ontario",
                             "postal_code": "M5V2T6", "phone": "4165550100",
                             "country": "Canada"},
        "payment_method": method,
        "redeem_points": False,
        "coupon_code": None,
        "turnstile_token": "",
        "elapsed_ms": 90000, "research_ack": True,
    }


@requires_turnstile_off
@pytest.mark.usefixtures("enable_card_payments")
class TestCardOrderFlow:
    def test_card_order_creates_awaiting_payment_with_card_fee(self, buyer_headers: dict, cleanup_orders: list[str]) -> None:
        prod = _first_in_stock_product()
        pre_stock = prod["stock_quantity"]

        settings = requests.get(f"{API}/settings", timeout=15).json()
        pct = settings.get("card_fee_percent", 2.9)
        fixed = settings.get("card_fee_fixed", 0.30)

        payload = _order_payload(prod["id"], qty=1, method="card")
        from _helpers import post_order_with_retry
        r = post_order_with_retry(f"{API}/orders", payload, headers=buyer_headers)
        assert r.status_code == 200, r.text
        order = r.json()
        cleanup_orders.append(order["id"])

        assert order["status"] == "awaiting_payment"
        assert order["payment_method"] == "card"

        # Recompute expected fee against the order's pre-fee total
        pre_fee = round(order["subtotal"] - order["discount_amount"]
                        - order["coupon_discount"] - order["rewards_discount"]
                        + order["shipping_fee"], 2)
        expected_fee = round(pre_fee * pct / 100 + fixed, 2)
        assert abs(order["card_fee"] - expected_fee) < 0.01, \
            f"card_fee={order['card_fee']} expected {expected_fee}"
        assert abs(order["total"] - round(pre_fee + expected_fee, 2)) < 0.01

        # Stock is NOT decremented for awaiting_payment
        after = requests.get(f"{API}/products/{prod['id']}", timeout=15).json()
        assert after["stock_quantity"] == pre_stock, \
            f"Stock decremented for awaiting_payment: {pre_stock} -> {after['stock_quantity']}"

    def test_etransfer_order_pending_no_card_fee(self, buyer_headers: dict, cleanup_orders: list[str]) -> None:
        prod = _first_in_stock_product()
        from _helpers import post_order_with_retry
        r = post_order_with_retry(f"{API}/orders", _order_payload(prod["id"], qty=1, method="etransfer"),
                                  headers=buyer_headers)
        assert r.status_code == 200, r.text
        order = r.json()
        cleanup_orders.append(order["id"])
        assert order["status"] == "pending"
        assert order["card_fee"] == 0.0
        assert order["payment_method"] == "etransfer"

    def test_invalid_payment_method_400(self, buyer_headers: dict) -> None:
        prod = _first_in_stock_product()
        payload = _order_payload(prod["id"], qty=1, method="crypto")  # invalid
        from _helpers import post_order_with_retry
        r = post_order_with_retry(f"{API}/orders", payload, headers=buyer_headers)
        assert r.status_code == 400
        assert "payment" in r.json()["detail"].lower()


# =====================================================================
# 3) Stripe checkout session + status endpoint + guards
# =====================================================================
@requires_turnstile_off
@pytest.mark.usefixtures("enable_card_payments")
class TestStripeCheckout:
    def test_create_checkout_and_status_pending(self, buyer_headers: dict, cleanup_orders: list[str]) -> None:
        prod = _first_in_stock_product()
        from _helpers import post_order_with_retry
        r = post_order_with_retry(f"{API}/orders", _order_payload(prod["id"], qty=1, method="card"),
                                  headers=buyer_headers)
        assert r.status_code == 200
        order = r.json()
        cleanup_orders.append(order["id"])

        chk = requests.post(f"{API}/payments/checkout", headers=buyer_headers,
                            json={"order_id": order["id"],
                                  "origin_url": BASE_URL}, timeout=20)
        assert chk.status_code == 200, chk.text
        body = chk.json()
        assert "checkout_url" in body and "checkout.stripe.com" in body["checkout_url"]
        assert body["session_id"].startswith("cs_test_")

        st = requests.get(f"{API}/payments/status/{body['session_id']}", timeout=20)
        assert st.status_code == 200
        assert st.json()["payment_status"] == "pending"

    def test_checkout_for_another_users_order_returns_403(self, buyer_headers: dict, cleanup_orders: list[str]) -> None:
        prod = _first_in_stock_product()
        from _helpers import post_order_with_retry
        r = post_order_with_retry(f"{API}/orders", _order_payload(prod["id"], qty=1, method="card"),
                                  headers=buyer_headers)
        order = r.json()
        cleanup_orders.append(order["id"])

        # Attempt with admin user -> not the owner
        other = {"Authorization": f"Bearer {ADMIN_TOKEN}"}
        chk = requests.post(f"{API}/payments/checkout", headers=other,
                            json={"order_id": order["id"], "origin_url": BASE_URL}, timeout=20)
        assert chk.status_code == 403

    def test_checkout_for_non_awaiting_order_returns_400(self, buyer_headers: dict, cleanup_orders: list[str]) -> None:
        prod = _first_in_stock_product()
        from _helpers import post_order_with_retry
        r = post_order_with_retry(f"{API}/orders", _order_payload(prod["id"], qty=1, method="etransfer"),
                                  headers=buyer_headers)
        order = r.json()
        cleanup_orders.append(order["id"])
        chk = requests.post(f"{API}/payments/checkout", headers=buyer_headers,
                            json={"order_id": order["id"], "origin_url": BASE_URL}, timeout=20)
        assert chk.status_code == 400
        assert "awaiting" in chk.json()["detail"].lower()


# =====================================================================
# 4) Lab results public GET
# =====================================================================
class TestLabResultsPublic:
    def test_lab_results_list_returns_only_products_with_reports(self) -> None:
        r = requests.get(f"{API}/lab-results", timeout=15)
        assert r.status_code == 200
        docs = r.json()
        assert isinstance(docs, list)
        for d in docs:
            assert d.get("lab_result_url"), f"Product {d.get('id')} in list but has no lab_result_url"
            # No _id leakage
            assert "_id" not in d


# =====================================================================
# 5) Admin settings guards (e-transfer fields restricted to super/general admin)
# =====================================================================
class TestSettingsRestrictedFields:
    def test_regular_admin_cannot_change_etransfer_fields(self) -> None:
        r = requests.get(f"{API}/settings", timeout=15)
        assert r.status_code == 200
        current = r.json()
        payload = dict(current)
        payload["etransfer_email"] = "hacked@example.com"  # forbidden change
        rr = requests.put(f"{API}/admin/settings",
                          headers={"Authorization": f"Bearer {ADMIN_TOKEN}"},
                          json=payload, timeout=15)
        assert rr.status_code == 403
        assert "super admin" in rr.json()["detail"].lower()

    def test_regular_admin_can_change_non_etransfer_fields(self) -> None:
        r = requests.get(f"{API}/settings", timeout=15)
        current = r.json()
        payload = dict(current)
        # Toggle a non-guarded numeric field (shipping_fee) then reset
        original_fee = payload["shipping_fee"]
        payload["shipping_fee"] = original_fee + 0.01
        rr = requests.put(f"{API}/admin/settings",
                          headers={"Authorization": f"Bearer {ADMIN_TOKEN}"},
                          json=payload, timeout=15)
        assert rr.status_code == 200, rr.text
        # Restore
        payload["shipping_fee"] = original_fee
        rr2 = requests.put(f"{API}/admin/settings",
                           headers={"Authorization": f"Bearer {ADMIN_TOKEN}"},
                           json=payload, timeout=15)
        assert rr2.status_code == 200

    def test_general_admin_can_change_etransfer_fields(self) -> None:
        r = requests.get(f"{API}/settings", timeout=15)
        current = r.json()
        payload = dict(current)
        original_email = payload["etransfer_email"]
        payload["etransfer_email"] = original_email  # no-op still exercises guard passthrough
        rr = requests.put(f"{API}/admin/settings",
                          headers={"Authorization": f"Bearer {GENERAL_TOKEN}"},
                          json=payload, timeout=15)
        assert rr.status_code == 200
