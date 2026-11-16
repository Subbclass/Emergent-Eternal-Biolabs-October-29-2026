# Iteration 60: end-to-end Resend email delivery (order placed/verified emails + admin test-email endpoint)
# Run serially (-n 0 / -p no:xdist): tests mutate the same users.email. NOTE: order test requires TURNSTILE_SECRET_KEY blanked in backend/.env (skips otherwise).
import os
import re
import time
import uuid
from datetime import datetime, timedelta, timezone

import pytest
import requests
from pymongo import MongoClient


def _env(path, key):
    for line in open(path):
        if line.startswith(key + "="):
            return line.split("=", 1)[1].strip().strip('"').strip("'")
    return None


BASE_URL = (os.environ.get("REACT_APP_BACKEND_URL") or _env("/app/frontend/.env", "REACT_APP_BACKEND_URL")).rstrip("/")
MONGO_URL = _env("/app/backend/.env", "MONGO_URL")
DB_NAME = _env("/app/backend/.env", "DB_NAME")
LOG = "/var/log/supervisor/backend.err.log"
SINK = "delivered@resend.dev"
ADMIN = {"Authorization": "Bearer admin_test_session_token_001"}
BUYER = {"Authorization": "Bearer buyer_test_session_token_001"}

db = MongoClient(MONGO_URL)[DB_NAME]


def _log_tail():
    with open(LOG, errors="ignore") as f:
        return f.read()[-200000:]


def _wait_log(pattern, timeout=20):
    end = time.time() + timeout
    while time.time() < end:
        txt = _log_tail()
        if re.search(pattern, txt):
            return txt
        time.sleep(1)
    return _log_tail()


# ---- test-email endpoint ----
class TestEmailTestEndpoint:
    def test_anonymous_401(self):
        r = requests.post(f"{BASE_URL}/api/admin/email/test", timeout=30)
        assert r.status_code == 401

    def test_buyer_403(self):
        r = requests.post(f"{BASE_URL}/api/admin/email/test", headers=BUYER, timeout=30)
        assert r.status_code == 403

    def test_admin_example_com_424(self):
        r = requests.post(f"{BASE_URL}/api/admin/email/test", headers=ADMIN, timeout=60)
        assert r.status_code == 424, r.text
        detail = r.json()["detail"]
        assert detail.startswith("Email could not be sent: ")
        assert "to" in detail.lower()
        assert "API key is invalid" not in detail
        print("424 detail:", detail)

    def test_admin_sink_200(self):
        orig = db.users.find_one({"user_id": "test-admin-001"})["email"]
        db.users.update_one({"user_id": "test-admin-001"}, {"$set": {"email": SINK}})
        try:
            r = requests.post(f"{BASE_URL}/api/admin/email/test", headers=ADMIN, timeout=60)
            assert r.status_code == 200, r.text
            d = r.json()
            assert d["ok"]
            assert isinstance(d["id"], str) and d["id"]
            assert d["to"] == SINK
            assert d["sender"].endswith("@eternalbiolabs.ca")
        finally:
            db.users.update_one({"user_id": "test-admin-001"}, {"$set": {"email": orig}})
        assert db.users.find_one({"user_id": "test-admin-001"})["email"] == orig


# ---- order placed / verified emails ----
SHIPPING = {"name": "Email Tester", "line1": "1 Test St", "city": "Victoria", "province": "BC", "postal_code": "V1Y 9X2", "country": "Canada"}


@pytest.fixture
def buyer():
    """Throwaway customer whose address is the Resend sink; removed (with any order) afterwards."""
    uid = f"TEST_email_{uuid.uuid4().hex[:8]}"
    token = f"TEST_tok_{uuid.uuid4().hex}"
    now = datetime.now(timezone.utc)
    db.users.insert_one({"user_id": uid, "email": SINK, "name": "Email Tester", "is_admin": False,
                         "points": 0, "is_blocked": False, "created_at": now.isoformat()})
    db.user_sessions.insert_one({"user_id": uid, "session_token": token, "is_test": True, "created_at": now.isoformat(),
                                 "expires_at": (now + timedelta(days=1)).isoformat()})
    state = {"token": token, "order_id": None}
    yield state
    if state["order_id"]:
        requests.delete(f"{BASE_URL}/api/admin/orders/{state['order_id']}", headers=ADMIN, timeout=30)
        db.orders.delete_one({"id": state["order_id"]})
    db.user_sessions.delete_many({"user_id": uid})
    db.users.delete_one({"user_id": uid})


def _in_stock_product() -> dict:
    prods = requests.get(f"{BASE_URL}/api/products", timeout=30).json()
    prods = prods.get("products", prods) if isinstance(prods, dict) else prods
    return next(p for p in prods if (p.get("stock") or p.get("stock_quantity") or 0) > 0 and p.get("in_stock", True))


def _place_etransfer_order(buyer: dict) -> dict:
    payload = {"items": [{"product_id": _in_stock_product()["id"], "quantity": 1}], "shipping_address": SHIPPING,
               "payment_method": "etransfer", "elapsed_ms": 9999, "research_ack": True}
    r = requests.post(f"{BASE_URL}/api/orders", json=payload, headers={"Authorization": f"Bearer {buyer['token']}"}, timeout=60)
    if r.status_code in (400, 401) and ("urnstile" in r.text or "verification" in r.text):
        pytest.skip("Turnstile enabled")
    assert r.status_code == 200, r.text
    buyer["order_id"] = r.json()["id"]
    return r.json()


def _assert_email_sent(kind: str, order_number: str) -> None:
    txt = _wait_log(rf"Sent '{kind}' email for {order_number} to {re.escape(SINK)} \(id=")
    assert re.search(rf"Sent '{kind}' email for {order_number} to {re.escape(SINK)} \(id=[^)]+\)", txt), f"{kind} email not sent"
    assert f"Email '{kind}' failed for {order_number}" not in txt


class TestOrderEmails:
    def test_order_placed_and_verified_emails(self, buyer):
        order = _place_etransfer_order(buyer)
        assert order["email"] == SINK
        _assert_email_sent("placed", order["order_number"])

        r = requests.put(f"{BASE_URL}/api/admin/orders/{order['id']}/status", json={"status": "verified"}, headers=ADMIN, timeout=60)
        assert r.status_code == 200, r.text
        assert r.json()["status"] == "verified"
        _assert_email_sent("verified", order["order_number"])
