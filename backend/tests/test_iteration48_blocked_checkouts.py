"""Blocked Checkout Log: anti-bot rejections are recorded and exposed to admins."""
import os
from datetime import datetime, timezone
from typing import Iterator

import pymongo
import pytest
import requests
from dotenv import load_dotenv

load_dotenv("/app/backend/.env")
load_dotenv("/app/frontend/.env")

API = os.environ["REACT_APP_BACKEND_URL"].rstrip("/") + "/api"
ADMIN_H = {"Authorization": f"Bearer {os.environ['TEST_ADMIN_SESSION_TOKEN']}"}
BUYER_H = {"Authorization": f"Bearer {os.environ['TEST_BUYER_SESSION_TOKEN']}"}
BUYER_ID = "test-buyer-001"
SPOOFED_IP = "198.51.100.48"  # sent in X-Forwarded-For; must NOT be trusted/recorded
STARTED_AT = datetime.now(timezone.utc).isoformat()
ADDRESS = {"name": "Buyer", "line1": "1 Test", "city": "Toronto", "province": "ON",
           "postal_code": "M5V2T6", "country": "Canada"}


@pytest.fixture(scope="module")
def db() -> Iterator[pymongo.database.Database]:
    client = pymongo.MongoClient(os.environ["MONGO_URL"])
    database = client[os.environ["DB_NAME"]]
    yield database
    database.order_rejections.delete_many({"user_id": BUYER_ID})
    client.close()


def _first_product_id() -> str:
    r = requests.get(f"{API}/products", timeout=15)
    r.raise_for_status()
    return r.json()[0]["id"]


def _rejection_log() -> dict:
    r = requests.get(f"{API}/admin/order-rejections", headers=ADMIN_H, timeout=15)
    assert r.status_code == 200, r.text
    return r.json()


class TestBlockedCheckoutLog:
    def test_too_fast_rejection_is_logged(self, db: pymongo.database.Database) -> None:
        r = requests.post(f"{API}/orders", headers={**BUYER_H, "X-Forwarded-For": SPOOFED_IP}, json={
            "items": [{"product_id": _first_product_id(), "quantity": 3}],
            "elapsed_ms": 700, "research_ack": True, "shipping_address": ADDRESS,
        }, timeout=15)
        assert r.status_code == 400
        doc = db.order_rejections.find_one(
            {"user_id": BUYER_ID, "reason": "too_fast", "created_at": {"$gte": STARTED_AT}}, {"_id": 0})
        assert doc, "rejection was not recorded"
        assert doc["email"] == "buyer.tester@example.com"
        assert doc["elapsed_ms"] == 700 and doc["items"] == 3
        assert not doc["had_token"]
        assert doc["ip"] and doc["ip"] != SPOOFED_IP, "client-controlled XFF hop must not be trusted"
        assert isinstance(doc["ts"], datetime)  # real datetime for the TTL index

    def test_empty_cart_is_not_a_bot_rejection(self, db: pymongo.database.Database) -> None:
        before = db.order_rejections.count_documents({"user_id": BUYER_ID})
        r = requests.post(f"{API}/orders", headers=BUYER_H, json={
            "items": [], "elapsed_ms": 5000, "research_ack": True, "shipping_address": ADDRESS,
        }, timeout=15)
        assert r.status_code == 400 and "empty" in r.text.lower()
        assert db.order_rejections.count_documents({"user_id": BUYER_ID}) == before

    def test_admin_log_reasons_and_summary(self) -> None:
        data = _rejection_log()
        assert set(data["reasons"]) == {"too_fast", "rate_limited", "cooldown", "captcha_failed"}
        summary = data["summary"]
        assert summary["total_7d"] >= 1 and summary["total_30d"] >= summary["total_7d"]
        assert summary["by_reason_7d"]["too_fast"] >= 1
        assert summary["unique_customers_7d"] >= 1

    def test_admin_log_recent_contains_this_runs_rejection(self) -> None:
        mine = [x for x in _rejection_log()["recent"] if x["user_id"] == BUYER_ID and x["created_at"] >= STARTED_AT]
        assert mine and mine[0]["reason"] == "too_fast"
        assert "_id" not in mine[0]

    def test_admin_log_limit_is_capped(self) -> None:
        r = requests.get(f"{API}/admin/order-rejections?limit=5000", headers=ADMIN_H, timeout=15)
        assert r.status_code == 200
        assert len(r.json()["recent"]) <= 200

    def test_admin_log_requires_admin(self) -> None:
        assert requests.get(f"{API}/admin/order-rejections", timeout=15).status_code == 401
        assert requests.get(f"{API}/admin/order-rejections", headers=BUYER_H, timeout=15).status_code == 403


class TestRejectionFloodProtection:
    """A single account can't bloat the log: throttle runs first and writes are capped per hour."""

    def test_too_fast_spam_is_rate_limited_and_log_capped(self, db: pymongo.database.Database) -> None:
        import uuid
        email = f"test_flood_{uuid.uuid4().hex[:8]}@example.com"
        sess = requests.Session()
        r = sess.post(f"{API}/auth/register", json={"name": "Flood Bot", "email": email,
                                                   "password": "GoodPass123!"}, timeout=15)
        assert r.status_code == 200, r.text
        uid = r.json()["user_id"]
        try:
            pid = _first_product_id()
            statuses = []
            for _ in range(30):
                rr = sess.post(f"{API}/orders", json={
                    "items": [{"product_id": pid, "quantity": 1}],
                    "elapsed_ms": 100, "research_ack": True, "shipping_address": ADDRESS,
                }, timeout=15)
                statuses.append(rr.status_code)
            assert statuses[0] == 400
            assert 429 in statuses, f"rate limiter never engaged: {statuses}"
            assert statuses.index(429) <= 9  # 8 attempts/min then throttled
            logged = db.order_rejections.count_documents({"user_id": uid})
            assert 1 <= logged <= 20, f"log cap not enforced: {logged}"
            reasons = {d["reason"] for d in db.order_rejections.find({"user_id": uid}, {"_id": 0, "reason": 1})}
            assert reasons <= {"too_fast", "rate_limited"}
        finally:
            db.order_rejections.delete_many({"user_id": uid})
            db.user_sessions.delete_many({"user_id": uid})
            db.users.delete_one({"user_id": uid})
