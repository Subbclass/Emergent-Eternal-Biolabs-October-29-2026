"""Iteration 59 — security-audit fixes.
   SEC-001 reward-points / once-per-customer coupon race → atomic, balance-guarded deduction and a unique
   (coupon_id, user_id) claim; hardening: register + set-password throttles, other sessions revoked on
   password change, canonical base URL for email links, safe download filenames.
   Order-placing cases need Turnstile blanked (they skip while it is armed); everything else runs always.
"""
from __future__ import annotations

import concurrent.futures
import os
import re
import sys
import uuid
from collections.abc import Iterator
from datetime import datetime, timedelta, timezone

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
SHIP_ADDR = {"name": "Race Tester", "line1": "123 Test Ave", "city": "Victoria", "province": "BC",
             "postal_code": "V1Y 9X2", "country": "Canada"}


def _iso(days: int = 0) -> str:
    return (datetime.now(timezone.utc) + timedelta(days=days)).isoformat()


@pytest.fixture(scope="module")
def db() -> pymongo.database.Database:
    return pymongo.MongoClient(os.environ["MONGO_URL"])[os.environ["DB_NAME"]]


def _make_user(db: pymongo.database.Database, points: int = 0, password_hash: str | None = None) -> tuple[str, str, str]:
    uid = f"test_sec_{uuid.uuid4().hex[:8]}"
    email = f"{uid}@example.com"
    doc = {"user_id": uid, "email": email, "name": "Sec Tester", "picture": None, "is_admin": False,
           "is_super_admin": False, "is_general_admin": False, "is_blocked": False, "points": points, "created_at": _iso()}
    if password_hash:
        doc["password_hash"] = password_hash
    db.users.insert_one(doc)
    token = f"sec_session_{uuid.uuid4().hex}"
    db.user_sessions.insert_one({"user_id": uid, "session_token": token, "expires_at": _iso(1), "is_test": True, "created_at": _iso()})
    return uid, email, token


def _cleanup_user(db: pymongo.database.Database, uid: str) -> None:
    db.orders.delete_many({"user_id": uid})
    db.coupon_user_claims.delete_many({"user_id": uid})
    db.user_sessions.delete_many({"user_id": uid})
    db.users.delete_one({"user_id": uid})
    db.login_attempts.delete_many({"identifier": f"setpw:{uid}"})


@pytest.fixture
def rich_user(db: pymongo.database.Database) -> Iterator[tuple[str, str, str]]:
    u = _make_user(db, points=5000)
    yield u
    _cleanup_user(db, u[0])


def _product_id() -> str:
    products = requests.get(f"{API}/products", timeout=15).json()
    return next(p["id"] for p in products if p["price"] >= 50 and p["in_stock"])


def _order_body(product_id: str, **extra: object) -> dict:
    body = {"items": [{"product_id": product_id, "quantity": 1}], "shipping_address": SHIP_ADDR,
            "payment_method": "etransfer", "elapsed_ms": 9999, "research_ack": True}
    body.update(extra)
    return body


# ---------------------------------------------------------------- SEC-001: checkout races
@pytest.mark.skipif(TURNSTILE_ARMED, reason="order placement needs TURNSTILE_SECRET_KEY blanked")
class TestCheckoutRaces:
    def test_concurrent_checkouts_cannot_double_spend_points(self, db: pymongo.database.Database, rich_user: tuple[str, str, str]) -> None:
        uid, _, token = rich_user
        h = {"Authorization": f"Bearer {token}"}
        body = _order_body(_product_id(), redeem_points=True)

        def fire(_: int) -> requests.Response:
            return requests.post(f"{API}/orders", json=body, headers=h, timeout=30)
        with concurrent.futures.ThreadPoolExecutor(2) as ex:
            r1, r2 = list(ex.map(fire, range(2)))
        codes = sorted([r1.status_code, r2.status_code])
        assert codes[0] == 200, (r1.text[:200], r2.text[:200])
        assert codes[1] in (400, 429), (r1.text[:200], r2.text[:200])
        winner = r1 if r1.status_code == 200 else r2
        assert winner.json()["rewards_points_used"] == 5000
        assert db.orders.count_documents({"user_id": uid}) == 1
        assert db.users.find_one({"user_id": uid})["points"] == 0, "balance can never go negative"

    def test_once_per_user_coupon_cannot_be_raced_onto_two_orders(self, db: pymongo.database.Database, rich_user: tuple[str, str, str]) -> None:
        uid, _, token = rich_user
        code = f"ONCE{uuid.uuid4().hex[:5].upper()}"
        r = requests.post(f"{API}/admin/coupons", headers=ADMIN_H, timeout=15,
                          json={"code": code, "discount_type": "percent", "discount_value": 5, "once_per_user": True})
        assert r.status_code == 200, r.text
        h = {"Authorization": f"Bearer {token}"}
        body = _order_body(_product_id(), coupon_codes=[code])
        try:
            with concurrent.futures.ThreadPoolExecutor(2) as ex:
                rs = list(ex.map(lambda _: requests.post(f"{API}/orders", json=body, headers=h, timeout=30), range(2)))
            codes = sorted(x.status_code for x in rs)
            assert codes[0] == 200
            assert codes[1] in (400, 429)
            assert db.orders.count_documents({"user_id": uid, "coupons_applied.code": code}) == 1
            assert db.coupon_user_claims.count_documents({"user_id": uid, "code": code}) == 1
            # Cancelling frees the claim, so the customer may use the coupon again
            oid = db.orders.find_one({"user_id": uid})["id"]
            assert requests.put(f"{API}/admin/orders/{oid}/status", headers=ADMIN_H, json={"status": "cancelled"}, timeout=15).status_code == 200
            assert db.coupon_user_claims.count_documents({"user_id": uid, "code": code}) == 0
            assert requests.put(f"{API}/admin/orders/{oid}/status", headers=ADMIN_H, json={"status": "pending"}, timeout=15).status_code == 200
            assert db.coupon_user_claims.count_documents({"user_id": uid, "code": code}) == 1
        finally:
            db.coupons.delete_one({"code": code})

    def test_failed_coupon_claim_rolls_back_points(self, db: pymongo.database.Database, rich_user: tuple[str, str, str]) -> None:
        uid, _, token = rich_user
        code = f"FULL{uuid.uuid4().hex[:5].upper()}"
        r = requests.post(f"{API}/admin/coupons", headers=ADMIN_H, timeout=15,
                          json={"code": code, "discount_type": "percent", "discount_value": 5, "max_uses": 1})
        assert r.status_code == 200, r.text
        try:
            # Validation passes (uses_count 0 at read time) but the atomic claim then fails → points must come back
            db.coupons.update_one({"code": code}, {"$set": {"uses_count": 1}})
            r2 = requests.post(f"{API}/orders", json=_order_body(_product_id(), coupon_codes=[code], redeem_points=True),
                               headers={"Authorization": f"Bearer {token}"}, timeout=30)
            assert r2.status_code == 400, r2.text
            assert db.users.find_one({"user_id": uid})["points"] == 5000
            assert db.orders.count_documents({"user_id": uid}) == 0
        finally:
            db.coupons.delete_one({"code": code})


class TestClaimIndex:
    def test_unique_claim_index_exists(self, db: pymongo.database.Database) -> None:
        info = db.coupon_user_claims.index_information()
        unique = [v for v in info.values() if v.get("unique") and v["key"] == [("coupon_id", 1), ("user_id", 1)]]
        assert unique, info


# ---------------------------------------------------------------- hardening: auth throttles & session revocation
class TestAuthHardening:
    def test_register_duplicate_attempts_get_throttled(self, db: pymongo.database.Database) -> None:
        payload = {"name": "Dup", "email": "buyer.tester@example.com", "password": "LongEnough123!"}  # existing Google account
        try:
            statuses = [requests.post(f"{API}/auth/register", json=payload, timeout=15).status_code for _ in range(6)]
            assert statuses[:5] == [400] * 5, statuses
            assert statuses[5] == 429, statuses
        finally:
            db.login_attempts.delete_many({"identifier": {"$regex": "^register:"}})

    def test_wrong_current_password_gets_throttled(self, db: pymongo.database.Database) -> None:
        from routes.auth import hash_password
        uid, _, token = _make_user(db, password_hash=hash_password("RightPass123!"))
        h = {"Authorization": f"Bearer {token}"}
        try:
            statuses = [requests.post(f"{API}/auth/set-password", json={"password": "NewPass12345!", "current_password": "wrong"},
                                      headers=h, timeout=15).status_code for _ in range(6)]
            assert statuses[:5] == [400] * 5, statuses
            assert statuses[5] == 429, statuses
        finally:
            _cleanup_user(db, uid)

    def test_password_change_revokes_other_sessions(self, db: pymongo.database.Database) -> None:
        uid, email, token_a = _make_user(db)
        token_b = f"sec_session_{uuid.uuid4().hex}"
        db.user_sessions.insert_one({"user_id": uid, "session_token": token_b, "expires_at": _iso(1), "is_test": True, "created_at": _iso()})
        ha, hb = {"Authorization": f"Bearer {token_a}"}, {"Authorization": f"Bearer {token_b}"}
        try:
            assert requests.get(f"{API}/auth/me", headers=hb, timeout=15).status_code == 200
            r = requests.post(f"{API}/auth/set-password", json={"password": "BrandNew123!"}, headers=ha, timeout=15)
            assert r.status_code == 200, r.text
            assert requests.get(f"{API}/auth/me", headers=ha, timeout=15).status_code == 200, "the changing session stays signed in"
            assert requests.get(f"{API}/auth/me", headers=hb, timeout=15).status_code == 401, "every other session is revoked"
            assert requests.post(f"{API}/auth/login", json={"email": email, "password": "BrandNew123!"}, timeout=15).status_code == 200
        finally:
            _cleanup_user(db, uid)


# ---------------------------------------------------------------- hardening: email links & download filenames
class TestMiscHardening:
    def test_email_links_ignore_request_host(self) -> None:
        from deps import base_url_from, public_base_url

        class _Req:
            def __init__(self) -> None:
                self.headers = {"host": "evil.example", "x-forwarded-host": "evil.example"}
        assert public_base_url(), "SITE_BASE_URL / CORS_ORIGINS must be configured"
        assert base_url_from(_Req()) == public_base_url()
        assert "evil.example" not in base_url_from(_Req())

    def test_download_filename_is_sanitised(self, db: pymongo.database.Database) -> None:
        products = requests.get(f"{API}/products", timeout=15).json()
        rel = next(p["image_url"] for p in products if (p.get("image_url") or "").startswith("/api/files/"))
        path = rel[len("/api/files/"):]
        rec = db.files.find_one({"storage_path": path, "is_deleted": False})
        assert rec, "file record for a product image must exist"
        original = rec.get("original_filename")
        try:
            db.files.update_one({"_id": rec["_id"]}, {"$set": {"original_filename": 'evil"\r\nSet-Cookie: x=1;.png'}})
            r = requests.get(f"{API}/files/{path}?download=1", timeout=60)
            assert r.status_code == 200
            cd = r.headers["Content-Disposition"]
            assert cd.startswith('attachment; filename="')
            assert "\r" not in cd and "\n" not in cd and '""' not in cd
            assert re.fullmatch(r'attachment; filename="[A-Za-z0-9._ -]+"', cd), cd
            assert "x=1" not in r.headers.get("Set-Cookie", ""), "crafted filename must never become a real header"
        finally:
            db.files.update_one({"_id": rec["_id"]}, {"$set": {"original_filename": original}})
