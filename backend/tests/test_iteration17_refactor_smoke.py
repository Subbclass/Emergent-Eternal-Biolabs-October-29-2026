"""
Iteration 17 — Smoke test for the update_order_status refactor.

Bypasses Turnstile by seeding a pending order directly in Mongo, then exercises
the PUT /api/admin/orders/{id}/status endpoint end-to-end for:
  * invalid status string  -> 400
  * unknown order id       -> 404
  * pending -> verified    (stock decrements, points earned)
  * verified -> shipped    (tracking number saved)
  * shipped -> cancelled   (stock restored, earned points clawed back, redeemed refunded)

Every fixture cleans up: order deleted, product stock restored, buyer points reset.
"""
import os
import uuid
import pytest
import requests
from pymongo import MongoClient
from pymongo.database import Database

BASE_URL = os.environ.get("REACT_APP_BACKEND_URL", "https://admin-insights-22.preview.emergentagent.com").rstrip("/")
API = f"{BASE_URL}/api"

ADMIN_TOKEN = os.environ.get("TEST_ADMIN_SESSION_TOKEN", "admin_test_session_token_001")
BUYER_TOKEN = os.environ.get("TEST_BUYER_SESSION_TOKEN", "buyer_test_session_token_001")

ADMIN_COOKIE = {"session_token": ADMIN_TOKEN}
BUYER_COOKIE = {"session_token": BUYER_TOKEN}

MONGO_URL = os.environ.get("MONGO_URL", "mongodb://localhost:27017")
DB_NAME = os.environ.get("DB_NAME", "test_database")


@pytest.fixture(scope="module")
def db() -> Database:
    client = MongoClient(MONGO_URL)
    return client[DB_NAME]


@pytest.fixture(scope="module")
def product(db: Database) -> dict:
    # Dedicated throwaway product — parallel test files must not touch its stock
    pid = f"test-iter17-prod-{uuid.uuid4().hex[:8]}"
    doc = {"id": pid, "name": "TEST Iter17 Peptide", "dosage": "10mg", "price": 80.0,
           "category": "test", "image_url": "https://example.com/iter17.png",
           "description": "throwaway", "in_stock": True, "stock_quantity": 25}
    db.products.insert_one({**doc})
    yield doc
    db.products.delete_one({"id": pid})


@pytest.fixture(scope="module")
def buyer(db: Database) -> dict:
    # Dedicated throwaway buyer — parallel test files must not touch its points
    uid = f"test-iter17-user-{uuid.uuid4().hex[:8]}"
    doc = {"user_id": uid, "email": f"{uid}@example.com", "name": "Iter17 Buyer",
           "picture": None, "is_admin": False, "is_super_admin": False,
           "is_general_admin": False, "is_blocked": False, "points": 500}
    db.users.insert_one({**doc})
    yield doc
    db.orders.delete_many({"user_id": uid})
    db.users.delete_one({"user_id": uid})


def _seed_order(db: Database, buyer: dict, product: dict, redeemed_pts: int = 0) -> tuple:
    """Seed a pending order directly (bypasses Turnstile) and return its id."""
    oid = str(uuid.uuid4())
    order_number = f"SP-IT17{uuid.uuid4().hex[:4].upper()}"
    price = float(product["price"])
    qty = 2
    subtotal = round(price * qty, 2)
    shipping = 20.0
    redeem_rate = 100.0
    redeem_discount = redeemed_pts / redeem_rate
    total = round(subtotal - redeem_discount + shipping, 2)
    doc = {
        "id": oid,
        "order_number": order_number,
        "user_id": buyer["user_id"],
        "email": buyer["email"],
        "items": [{
            "product_id": product["id"],
            "name": product["name"],
            "dosage": product.get("dosage", ""),
            "quantity": qty,
            "price": price,
            "line_total": subtotal,
        }],
        "shipping_address": {"name": "T", "line1": "1", "city": "Toronto",
                              "province": "ON", "postal_code": "M5V2T6", "country": "Canada"},
        "subtotal": subtotal,
        "bulk_discount": 0.0,
        "rewards_points_used": redeemed_pts,
        "shipping_fee": shipping,
        "total": total,
        "status": "pending",
        "points_earned": 0,
        "created_at": "2026-01-01T00:00:00+00:00",
    }
    db.orders.insert_one(doc)
    return oid, doc


def _cleanup_order(db: Database, oid: str, buyer_user_id: str, product_id: str, orig_stock: int, orig_points: int) -> None:
    db.orders.delete_one({"id": oid})
    db.products.update_one({"id": product_id},
                            {"$set": {"stock_quantity": orig_stock,
                                      "in_stock": orig_stock > 0}})
    db.users.update_one({"user_id": buyer_user_id}, {"$set": {"points": orig_points}})


class TestStatusRefactor:
    """Iteration 17 — update_order_status regression suite."""

    def test_invalid_status_returns_400(self, db: Database, buyer: dict, product: dict) -> None:
        oid, _ = _seed_order(db, buyer, product)
        try:
            r = requests.put(f"{API}/admin/orders/{oid}/status",
                             cookies=ADMIN_COOKIE, json={"status": "wat"}, timeout=15)
            assert r.status_code == 400, r.text
            assert "Invalid status" in r.text
        finally:
            db.orders.delete_one({"id": oid})

    def test_unknown_order_returns_404(self) -> None:
        r = requests.put(f"{API}/admin/orders/does-not-exist/status",
                         cookies=ADMIN_COOKIE, json={"status": "verified"}, timeout=15)
        assert r.status_code == 404

    def test_pending_to_verified_decrements_stock_and_credits_points(self, db: Database, buyer: dict, product: dict) -> None:
        orig_stock = product["stock_quantity"]
        orig_points = db.users.find_one({"user_id": buyer["user_id"]})["points"]
        oid, doc = _seed_order(db, buyer, product)
        try:
            r = requests.put(f"{API}/admin/orders/{oid}/status",
                             cookies=ADMIN_COOKIE, json={"status": "verified"}, timeout=20)
            assert r.status_code == 200, r.text
            body = r.json()
            assert body["status"] == "verified"
            # Stock decremented by qty=2
            p_now = db.products.find_one({"id": product["id"]})
            assert p_now["stock_quantity"] == orig_stock - 2, \
                f"stock: {orig_stock} - 2 expected, got {p_now['stock_quantity']}"
            # Points = round((total - shipping) * earn_rate)  ; earn_rate default=1.0
            expected_pts = round(doc["total"] - doc["shipping_fee"])
            u_now = db.users.find_one({"user_id": buyer["user_id"]})
            assert u_now["points"] == orig_points + expected_pts, \
                f"points: {orig_points} + {expected_pts} expected, got {u_now['points']}"
            assert body.get("points_earned") == expected_pts
        finally:
            _cleanup_order(db, oid, buyer["user_id"], product["id"], orig_stock, orig_points)

    def test_verified_to_shipped_saves_tracking(self, db: Database, buyer: dict, product: dict) -> None:
        orig_stock = product["stock_quantity"]
        orig_points = db.users.find_one({"user_id": buyer["user_id"]})["points"]
        oid, _ = _seed_order(db, buyer, product)
        try:
            # verify first
            requests.put(f"{API}/admin/orders/{oid}/status",
                         cookies=ADMIN_COOKIE, json={"status": "verified"}, timeout=20)
            # then ship with tracking
            r = requests.put(f"{API}/admin/orders/{oid}/status",
                             cookies=ADMIN_COOKIE,
                             json={"status": "shipped", "tracking_number": "IT17TRACK"},
                             timeout=20)
            assert r.status_code == 200, r.text
            body = r.json()
            assert body["status"] == "shipped"
            assert body.get("tracking_number") == "IT17TRACK"
        finally:
            # cancel to unwind, then cleanup
            requests.put(f"{API}/admin/orders/{oid}/status",
                         cookies=ADMIN_COOKIE, json={"status": "cancelled"}, timeout=20)
            _cleanup_order(db, oid, buyer["user_id"], product["id"], orig_stock, orig_points)

    def test_paid_to_cancelled_restores_stock_claws_earn_refunds_redeem(self, db: Database, buyer: dict, product: dict) -> None:
        orig_stock = product["stock_quantity"]
        orig_points = db.users.find_one({"user_id": buyer["user_id"]})["points"]
        # seed order that redeemed 100 points => -$1 discount
        redeem = 100
        # temporarily deduct redeem from buyer (simulate the redemption at place-order)
        db.users.update_one({"user_id": buyer["user_id"]}, {"$inc": {"points": -redeem}})
        oid, doc = _seed_order(db, buyer, product, redeemed_pts=redeem)
        try:
            # pending -> verified (earns pts)
            requests.put(f"{API}/admin/orders/{oid}/status",
                         cookies=ADMIN_COOKIE, json={"status": "verified"}, timeout=20)
            # verified -> cancelled  (must restore stock, claw back earn, refund redeem)
            r = requests.put(f"{API}/admin/orders/{oid}/status",
                             cookies=ADMIN_COOKIE, json={"status": "cancelled"}, timeout=20)
            assert r.status_code == 200, r.text
            body = r.json()
            assert body["status"] == "cancelled"
            assert body.get("points_earned") == 0  # earned pts clawed back
            # stock fully restored
            p_now = db.products.find_one({"id": product["id"]})
            assert p_now["stock_quantity"] == orig_stock
            # points fully restored (earn clawed back + redeem refunded)
            u_now = db.users.find_one({"user_id": buyer["user_id"]})
            assert u_now["points"] == orig_points, \
                f"points not restored: expected {orig_points}, got {u_now['points']}"
        finally:
            _cleanup_order(db, oid, buyer["user_id"], product["id"], orig_stock, orig_points)
