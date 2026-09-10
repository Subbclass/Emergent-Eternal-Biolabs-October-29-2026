"""Blocked Checkout Log: anti-bot rejections are recorded and exposed to admins."""
import os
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
MARKER_IP = "198.51.100.48"  # TEST-NET-2, unique to this suite so cleanup is precise
ADDRESS = {"name": "Buyer", "line1": "1 Test", "city": "Toronto", "province": "ON",
           "postal_code": "M5V2T6", "country": "Canada"}


@pytest.fixture(scope="module")
def db() -> Iterator[pymongo.database.Database]:
    client = pymongo.MongoClient(os.environ["MONGO_URL"])
    database = client[os.environ["DB_NAME"]]
    yield database
    database.order_rejections.delete_many({"ip": MARKER_IP})
    client.close()


def _first_product_id() -> str:
    r = requests.get(f"{API}/products", timeout=15)
    r.raise_for_status()
    return r.json()[0]["id"]


class TestBlockedCheckoutLog:
    def test_too_fast_rejection_is_logged(self, db: pymongo.database.Database) -> None:
        r = requests.post(f"{API}/orders", headers={**BUYER_H, "X-Forwarded-For": MARKER_IP}, json={
            "items": [{"product_id": _first_product_id(), "quantity": 3}],
            "elapsed_ms": 700, "research_ack": True, "shipping_address": ADDRESS,
        }, timeout=15)
        assert r.status_code == 400
        doc = db.order_rejections.find_one({"ip": MARKER_IP, "reason": "too_fast"}, {"_id": 0})
        assert doc, "rejection was not recorded"
        assert doc["user_id"] == "test-buyer-001"
        assert doc["email"] == "buyer.tester@example.com"
        assert doc["elapsed_ms"] == 700 and doc["items"] == 3
        assert doc["had_token"] is False

    def test_empty_cart_is_not_a_bot_rejection(self, db: pymongo.database.Database) -> None:
        before = db.order_rejections.count_documents({"ip": MARKER_IP})
        r = requests.post(f"{API}/orders", headers={**BUYER_H, "X-Forwarded-For": MARKER_IP}, json={
            "items": [], "elapsed_ms": 5000, "research_ack": True, "shipping_address": ADDRESS,
        }, timeout=15)
        assert r.status_code == 400 and "empty" in r.text.lower()
        assert db.order_rejections.count_documents({"ip": MARKER_IP}) == before

    def test_admin_log_lists_rejection_with_summary(self) -> None:
        r = requests.get(f"{API}/admin/order-rejections", headers=ADMIN_H, timeout=15)
        assert r.status_code == 200, r.text
        data = r.json()
        assert set(data["reasons"]) == {"too_fast", "rate_limited", "cooldown", "captcha_failed"}
        summary = data["summary"]
        assert summary["total_7d"] >= 1 and summary["total_30d"] >= summary["total_7d"]
        assert summary["by_reason_7d"]["too_fast"] >= 1
        assert summary["unique_customers_7d"] >= 1
        mine = [x for x in data["recent"] if x["ip"] == MARKER_IP]
        assert mine and mine[0]["reason"] == "too_fast"
        assert "_id" not in mine[0]

    def test_admin_log_limit_is_capped(self) -> None:
        r = requests.get(f"{API}/admin/order-rejections?limit=5000", headers=ADMIN_H, timeout=15)
        assert r.status_code == 200
        assert len(r.json()["recent"]) <= 200

    def test_admin_log_requires_admin(self) -> None:
        assert requests.get(f"{API}/admin/order-rejections", timeout=15).status_code == 401
        assert requests.get(f"{API}/admin/order-rejections", headers=BUYER_H, timeout=15).status_code == 403
