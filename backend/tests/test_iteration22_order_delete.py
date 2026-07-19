"""
Iteration 22 tests — order (transaction) deletion.

Covers:
  1) DELETE /api/admin/orders/{id} — RBAC (buyer/admin 403, super/general OK), 404
  2) Side-effect reversal on delete: stock restored, points_earned clawed back,
     rewards_points_used refunded (verified orders)
  3) Cancelled orders delete cleanly with NO double reversal
  4) POST /api/admin/orders/bulk-delete — RBAC, empty list 400, mixed ids count

Throwaway users/products/orders are seeded directly in Mongo and cleaned up in
teardown, so shared test data is never permanently modified.
"""
from __future__ import annotations

import os
import uuid
from datetime import datetime, timezone
from typing import Iterator

import pymongo
import pytest
import requests
from dotenv import load_dotenv

load_dotenv("/app/frontend/.env")
load_dotenv("/app/backend/.env")

BASE_URL: str = os.environ["REACT_APP_BACKEND_URL"].rstrip("/")
API: str = f"{BASE_URL}/api"

GENERAL: dict = {"Authorization": f"Bearer {os.environ['TEST_GENERAL_SESSION_TOKEN']}"}
SUPER: dict = {"Authorization": f"Bearer {os.environ['TEST_SUPERADMIN_SESSION_TOKEN']}"}
ADMIN: dict = {"Authorization": f"Bearer {os.environ['TEST_ADMIN_SESSION_TOKEN']}"}
BUYER: dict = {"Authorization": f"Bearer {os.environ['TEST_BUYER_SESSION_TOKEN']}"}

_mongo = pymongo.MongoClient(os.environ["MONGO_URL"])
_db = _mongo[os.environ["DB_NAME"]]


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _seed_buyer(points: int = 0) -> str:
    uid = f"test-delorder-user-{uuid.uuid4().hex[:8]}"
    _db.users.insert_one({
        "user_id": uid, "email": f"TEST_{uid}@example.com", "name": "TEST DelOrder",
        "is_admin": False, "is_super_admin": False, "is_general_admin": False,
        "is_blocked": False, "points": points, "created_at": _now_iso(),
    })
    return uid


def _seed_product(stock: int = 10) -> str:
    pid = f"test-delorder-prod-{uuid.uuid4().hex[:8]}"
    _db.products.insert_one({
        "id": pid, "name": "TEST Delete Peptide", "dosage": "5mg", "price": 40.0,
        "category": "test", "description": "throwaway", "in_stock": stock > 0,
        "image_url": "https://example.com/test-delorder.png",
        "stock_quantity": stock, "created_at": _now_iso(),
    })
    return pid


def _seed_order(user_id: str, product_id: str, status: str, *,
                qty: int = 2, points_earned: int = 0, rewards_points_used: int = 0) -> str:
    oid = f"test-delorder-{uuid.uuid4().hex[:8]}"
    _db.orders.insert_one({
        "id": oid, "order_number": f"SP-DEL{uuid.uuid4().hex[:6].upper()}",
        "user_id": user_id, "email": f"TEST_{user_id}@example.com",
        "customer_name": "TEST DelOrder",
        "items": [{"product_id": product_id, "name": "TEST Delete Peptide",
                   "dosage": "5mg", "price": 40.0, "quantity": qty, "discount_percent": 0.0}],
        "subtotal": 40.0 * qty, "total": 40.0 * qty, "shipping_fee": 0.0,
        "status": status, "points_earned": points_earned,
        "rewards_points_used": rewards_points_used, "created_at": _now_iso(),
    })
    return oid


def _points(user_id: str) -> int:
    return int(_db.users.find_one({"user_id": user_id})["points"])


def _stock(product_id: str) -> int:
    return int(_db.products.find_one({"id": product_id})["stock_quantity"])


@pytest.fixture()
def seeded() -> Iterator[dict]:
    uid = _seed_buyer(points=100)
    pid = _seed_product(stock=10)
    yield {"uid": uid, "pid": pid}
    _db.users.delete_many({"user_id": uid})
    _db.products.delete_many({"id": pid})
    _db.orders.delete_many({"user_id": uid})


class TestDeleteOrderRBAC:
    def test_buyer_forbidden(self, seeded: dict) -> None:
        oid = _seed_order(seeded["uid"], seeded["pid"], "pending")
        r = requests.delete(f"{API}/admin/orders/{oid}", headers=BUYER, timeout=15)
        assert r.status_code == 403
        assert _db.orders.find_one({"id": oid}) is not None

    def test_regular_admin_forbidden(self, seeded: dict) -> None:
        oid = _seed_order(seeded["uid"], seeded["pid"], "pending")
        r = requests.delete(f"{API}/admin/orders/{oid}", headers=ADMIN, timeout=15)
        assert r.status_code == 403
        assert _db.orders.find_one({"id": oid}) is not None

    def test_super_admin_allowed(self, seeded: dict) -> None:
        oid = _seed_order(seeded["uid"], seeded["pid"], "pending")
        r = requests.delete(f"{API}/admin/orders/{oid}", headers=SUPER, timeout=15)
        assert r.status_code == 200
        assert r.json() == {"deleted": 1}
        assert _db.orders.find_one({"id": oid}) is None

    def test_general_admin_allowed(self, seeded: dict) -> None:
        oid = _seed_order(seeded["uid"], seeded["pid"], "pending")
        r = requests.delete(f"{API}/admin/orders/{oid}", headers=GENERAL, timeout=15)
        assert r.status_code == 200
        assert _db.orders.find_one({"id": oid}) is None

    def test_bulk_delete_forbidden_for_admin(self, seeded: dict) -> None:
        oid = _seed_order(seeded["uid"], seeded["pid"], "pending")
        r = requests.post(f"{API}/admin/orders/bulk-delete", headers=ADMIN,
                          json={"order_ids": [oid]}, timeout=15)
        assert r.status_code == 403
        assert _db.orders.find_one({"id": oid}) is not None

    def test_missing_order_404(self) -> None:
        r = requests.delete(f"{API}/admin/orders/does-not-exist", headers=SUPER, timeout=15)
        assert r.status_code == 404


class TestDeleteOrderReversal:
    def test_pending_delete_no_side_effects(self, seeded: dict) -> None:
        oid = _seed_order(seeded["uid"], seeded["pid"], "pending")
        r = requests.delete(f"{API}/admin/orders/{oid}", headers=SUPER, timeout=15)
        assert r.status_code == 200
        assert _points(seeded["uid"]) == 100
        assert _stock(seeded["pid"]) == 10

    def test_verified_delete_restores_stock_and_reverses_points(self, seeded: dict) -> None:
        oid = _seed_order(seeded["uid"], seeded["pid"], "verified",
                          qty=2, points_earned=8, rewards_points_used=5)
        r = requests.delete(f"{API}/admin/orders/{oid}", headers=SUPER, timeout=15)
        assert r.status_code == 200
        # 100 - 8 (claw back earned) + 5 (refund redeemed) = 97
        assert _points(seeded["uid"]) == 97
        assert _stock(seeded["pid"]) == 12  # +2 restored

    def test_completed_delete_restores_stock(self, seeded: dict) -> None:
        oid = _seed_order(seeded["uid"], seeded["pid"], "completed", qty=3, points_earned=12)
        r = requests.delete(f"{API}/admin/orders/{oid}", headers=GENERAL, timeout=15)
        assert r.status_code == 200
        assert _points(seeded["uid"]) == 88
        assert _stock(seeded["pid"]) == 13

    def test_cancelled_delete_no_double_reversal(self, seeded: dict) -> None:
        # cancelled orders already had points refunded / stock restored at cancellation
        oid = _seed_order(seeded["uid"], seeded["pid"], "cancelled",
                          qty=2, points_earned=0, rewards_points_used=5)
        r = requests.delete(f"{API}/admin/orders/{oid}", headers=SUPER, timeout=15)
        assert r.status_code == 200
        assert _points(seeded["uid"]) == 100
        assert _stock(seeded["pid"]) == 10


class TestBulkDelete:
    def test_empty_list_400(self) -> None:
        r = requests.post(f"{API}/admin/orders/bulk-delete", headers=SUPER,
                          json={"order_ids": []}, timeout=15)
        assert r.status_code == 400

    def test_bulk_mixed_ids(self, seeded: dict) -> None:
        oid1 = _seed_order(seeded["uid"], seeded["pid"], "pending")
        oid2 = _seed_order(seeded["uid"], seeded["pid"], "verified", qty=1, points_earned=4)
        r = requests.post(f"{API}/admin/orders/bulk-delete", headers=SUPER,
                          json={"order_ids": [oid1, oid2, "missing-id"]}, timeout=15)
        assert r.status_code == 200
        assert r.json() == {"deleted": 2}
        assert _db.orders.find_one({"id": oid1}) is None
        assert _db.orders.find_one({"id": oid2}) is None
        assert _points(seeded["uid"]) == 96
        assert _stock(seeded["pid"]) == 11


def _seed_review(product_id: str, user_id: str, rating: int = 5) -> str:
    rid = str(uuid.uuid4())
    _db.reviews.insert_one({
        "id": rid, "product_id": product_id, "user_id": user_id,
        "user_name": "TEST DelOrder", "rating": rating,
        "comment": "TEST throwaway review", "verified_purchase": False,
        "created_at": _now_iso(),
    })
    return rid


class TestDeleteReview:
    def test_regular_admin_forbidden(self, seeded: dict) -> None:
        rid = _seed_review(seeded["pid"], seeded["uid"])
        r = requests.delete(f"{API}/products/{seeded['pid']}/reviews/{rid}", headers=ADMIN, timeout=15)
        assert r.status_code == 403
        assert _db.reviews.find_one({"id": rid}) is not None
        _db.reviews.delete_many({"id": rid})

    def test_super_admin_deletes_and_rating_recomputed(self, seeded: dict) -> None:
        rid = _seed_review(seeded["pid"], seeded["uid"], rating=5)
        r = requests.delete(f"{API}/products/{seeded['pid']}/reviews/{rid}", headers=SUPER, timeout=15)
        assert r.status_code == 200
        assert r.json() == {"deleted": 1}
        assert _db.reviews.find_one({"id": rid}) is None
        prod = _db.products.find_one({"id": seeded["pid"]})
        assert prod["rating_count"] == 0
        assert prod["rating_avg"] == 0.0

    def test_missing_review_404(self, seeded: dict) -> None:
        r = requests.delete(f"{API}/products/{seeded['pid']}/reviews/does-not-exist",
                            headers=GENERAL, timeout=15)
        assert r.status_code == 404
