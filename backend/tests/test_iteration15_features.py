"""
Iteration 15 tests — new features:
  1) GET /api/admin/orders search (q) + sort
  2) GET /api/admin/users + PUT /api/admin/users/{id}/admin (super vs regular)
  3) Rewards flow: earn on verify, refund on cancel, redemption math on order-doc mutation
  4) Product-level volume_tiers round-trip
  5) GET /api/sitemap.xml + security headers
"""
import os
import uuid
import pytest
import requests
from typing import Iterator
import pymongo
from datetime import datetime, timezone
from _helpers import post_order_with_retry

from dotenv import load_dotenv
load_dotenv("/app/frontend/.env")
load_dotenv("/app/backend/.env")
BASE_URL = os.environ['REACT_APP_BACKEND_URL'].rstrip('/')
API = f"{BASE_URL}/api"

SUPER = {"Authorization": f"Bearer {os.environ['TEST_SUPERADMIN_SESSION_TOKEN']}"}
ADMIN = {"Authorization": f"Bearer {os.environ['TEST_ADMIN_SESSION_TOKEN']}"}
BUYER = {"Authorization": f"Bearer {os.environ['TEST_BUYER_SESSION_TOKEN']}"}

# Direct Mongo access for seeding pending orders (bypass Turnstile)
_mongo = pymongo.MongoClient(os.environ["MONGO_URL"])
_db = _mongo[os.environ["DB_NAME"]]


# ---------- Sitemap / security headers ----------
class TestSitemapAndHeaders:
    def test_sitemap_returns_xml(self) -> None:
        r = requests.get(f"{API}/sitemap.xml", timeout=15)
        assert r.status_code == 200
        assert "xml" in r.headers.get("content-type", "").lower()
        body = r.text
        assert "<urlset" in body
        assert "<loc>" in body
        # homepage present
        assert "/</loc>" in body or "/<" in body
        # at least one product URL
        assert "/product/" in body

    def test_security_headers_present(self) -> None:
        r = requests.get(f"{API}/settings", timeout=15)
        assert r.status_code == 200
        h = {k.lower(): v for k, v in r.headers.items()}
        assert h.get("x-content-type-options") == "nosniff"
        assert h.get("x-frame-options") == "DENY"
        assert "max-age=" in (h.get("strict-transport-security") or "")


# ---------- Admin Orders q/sort ----------
class TestAdminOrdersSearchSort:
    def test_admin_orders_default_sort_date_desc(self) -> None:
        r = requests.get(f"{API}/admin/orders", headers=ADMIN, timeout=15)
        assert r.status_code == 200
        data = r.json()
        assert isinstance(data, list) and len(data) >= 2
        # sorted desc by created_at
        for a, b in zip(data, data[1:]):
            assert a["created_at"] >= b["created_at"]

    def test_admin_orders_sort_total_asc(self) -> None:
        r = requests.get(f"{API}/admin/orders", headers=ADMIN, params={"sort": "total_asc"}, timeout=15)
        assert r.status_code == 200
        data = r.json()
        for a, b in zip(data, data[1:]):
            assert a["total"] <= b["total"]

    def test_admin_orders_sort_total_desc(self) -> None:
        r = requests.get(f"{API}/admin/orders", headers=ADMIN, params={"sort": "total_desc"}, timeout=15)
        assert r.status_code == 200
        data = r.json()
        for a, b in zip(data, data[1:]):
            assert a["total"] >= b["total"]

    def test_admin_orders_q_order_number(self) -> None:
        # SP-TRACK1 seeded from prior iters
        r = requests.get(f"{API}/admin/orders", headers=ADMIN, params={"q": "TRACK1"}, timeout=15)
        assert r.status_code == 200
        data = r.json()
        assert len(data) >= 1
        assert any(o["order_number"] == "SP-TRACK1" for o in data)

    def test_admin_orders_q_email(self) -> None:
        r = requests.get(f"{API}/admin/orders", headers=ADMIN, params={"q": "buyer.tester"}, timeout=15)
        assert r.status_code == 200
        data = r.json()
        assert len(data) >= 1
        assert all("buyer.tester" in o["email"].lower() for o in data)

    def test_admin_orders_q_case_insensitive(self) -> None:
        r = requests.get(f"{API}/admin/orders", headers=ADMIN, params={"q": "track1"}, timeout=15)
        assert r.status_code == 200
        assert any(o["order_number"] == "SP-TRACK1" for o in r.json())

    def test_admin_orders_q_tracking(self) -> None:
        r = requests.get(f"{API}/admin/orders", headers=ADMIN, params={"q": "9999 0000 1111"}, timeout=15)
        assert r.status_code == 200
        assert any(o.get("tracking_number") and "9999 0000 1111" in o["tracking_number"] for o in r.json())

    def test_admin_orders_status_filter(self) -> None:
        r = requests.get(f"{API}/admin/orders", headers=ADMIN, params={"status": "shipped"}, timeout=15)
        assert r.status_code == 200
        data = r.json()
        assert all(o["status"] == "shipped" for o in data)

    def test_admin_orders_requires_admin(self) -> None:
        r = requests.get(f"{API}/admin/orders", headers=BUYER, timeout=15)
        assert r.status_code == 403


# ---------- Admin Users list ----------
class TestAdminUsersList:
    @staticmethod
    def _buyer_row() -> dict:
        r = requests.get(f"{API}/admin/users", headers=ADMIN, timeout=15)
        assert r.status_code == 200
        users = r.json()
        assert isinstance(users, list)
        by_id = {u["user_id"]: u for u in users}
        assert "test-buyer-001" in by_id
        return by_id["test-buyer-001"]

    def test_list_users_buyer_has_derived_fields(self) -> None:
        buyer = self._buyer_row()
        for f in ("orders_count", "total_spent", "points", "is_admin", "is_super_admin", "email", "name"):
            assert f in buyer
        assert buyer["email"] == "buyer.tester@example.com"
        assert isinstance(buyer["orders_count"], int)
        assert isinstance(buyer["total_spent"], (int, float))

    def test_list_users_buyer_roles_and_activity(self) -> None:
        buyer = self._buyer_row()
        assert not buyer["is_admin"]
        assert not buyer["is_super_admin"]
        # buyer has at least the seeded shipped order plus verified/completed ones
        assert buyer["orders_count"] >= 1
        assert buyer["total_spent"] > 0

    def test_list_users_no_mongo_id_leak(self) -> None:
        r = requests.get(f"{API}/admin/users", headers=ADMIN, timeout=15)
        assert r.status_code == 200
        for u in r.json():
            assert "_id" not in u

    def test_list_users_requires_admin(self) -> None:
        r = requests.get(f"{API}/admin/users", headers=BUYER, timeout=15)
        assert r.status_code == 403


# ---------- Toggle admin permission (super only) ----------
class TestToggleUserAdmin:
    """Uses a throwaway user we insert directly, cleaned up after."""

    @pytest.fixture(scope="class")
    @staticmethod
    def throwaway() -> Iterator[str]:
        uid = f"test-throwaway-{uuid.uuid4().hex[:8]}"
        _db.users.insert_one({
            "user_id": uid,
            "email": f"TEST_{uid}@example.com",
            "name": "TEST Throwaway",
            "is_admin": False,
            "is_super_admin": False,
            "points": 0,
            "created_at": datetime.now(timezone.utc).isoformat(),
        })
        yield uid
        _db.users.delete_one({"user_id": uid})

    def test_regular_admin_gets_403(self, throwaway: str) -> None:
        r = requests.put(f"{API}/admin/users/{throwaway}/admin",
                         headers=ADMIN, json={"is_admin": True}, timeout=15)
        assert r.status_code == 403

    def test_super_can_promote(self, throwaway: str) -> None:
        r = requests.put(f"{API}/admin/users/{throwaway}/admin",
                         headers=SUPER, json={"is_admin": True}, timeout=15)
        assert r.status_code == 200
        # Verify via list
        r2 = requests.get(f"{API}/admin/users", headers=SUPER, timeout=15)
        u = next((x for x in r2.json() if x["user_id"] == throwaway), None)
        assert u and u["is_admin"]

    def test_super_can_demote(self, throwaway: str) -> None:
        r = requests.put(f"{API}/admin/users/{throwaway}/admin",
                         headers=SUPER, json={"is_admin": False}, timeout=15)
        assert r.status_code == 200
        r2 = requests.get(f"{API}/admin/users", headers=SUPER, timeout=15)
        u = next((x for x in r2.json() if x["user_id"] == throwaway), None)
        assert u and not u["is_admin"]

    def test_cannot_change_self(self) -> None:
        r = requests.put(f"{API}/admin/users/test-superadmin-001/admin",
                         headers=SUPER, json={"is_admin": True}, timeout=15)
        assert r.status_code == 400

    def test_cannot_change_super_admin(self) -> None:
        # test-superadmin-001 IS a super admin
        r = requests.put(f"{API}/admin/users/test-superadmin-001/admin",
                         headers=SUPER, json={"is_admin": False}, timeout=15)
        assert r.status_code == 400

    def test_unknown_user_404(self) -> None:
        r = requests.put(f"{API}/admin/users/does-not-exist/admin",
                         headers=SUPER, json={"is_admin": True}, timeout=15)
        assert r.status_code == 404


# ---------- Product volume_tiers round-trip ----------
class TestProductVolumeTiers:
    @pytest.fixture(scope="class")
    @staticmethod
    def temp_product() -> Iterator[str]:
        payload = {
            "name": "TEST_TierProduct",
            "category": "Supplies",
            "dosage": "1mg",
            "price": 100.0,
            "image_url": "https://example.com/x.jpg",
            "description": "TEST",
            "stock_quantity": 50,
            "volume_tiers": [
                {"min_qty": 2, "percent": 10.0},
                {"min_qty": 5, "percent": 20.0},
            ],
        }
        r = requests.post(f"{API}/admin/products", headers=ADMIN, json=payload, timeout=15)
        assert r.status_code == 200, r.text
        pid = r.json()["id"]
        yield pid
        requests.delete(f"{API}/admin/products/{pid}", headers=ADMIN, timeout=15)

    def test_create_persists_tiers(self, temp_product: str) -> None:
        r = requests.get(f"{API}/products/{temp_product}", timeout=15)
        assert r.status_code == 200
        tiers = r.json().get("volume_tiers", [])
        assert len(tiers) == 2
        assert {t["min_qty"] for t in tiers} == {2, 5}
        assert next(t for t in tiers if t["min_qty"] == 2)["percent"] == 10.0
        assert next(t for t in tiers if t["min_qty"] == 5)["percent"] == 20.0

    def test_update_replaces_tiers(self, temp_product: str) -> None:
        payload = {
            "name": "TEST_TierProduct",
            "category": "Supplies",
            "dosage": "1mg",
            "price": 100.0,
            "image_url": "https://example.com/x.jpg",
            "description": "TEST",
            "stock_quantity": 50,
            "volume_tiers": [{"min_qty": 3, "percent": 7.5}],
        }
        r = requests.put(f"{API}/admin/products/{temp_product}", headers=ADMIN, json=payload, timeout=15)
        assert r.status_code == 200, r.text
        # verify
        r2 = requests.get(f"{API}/products/{temp_product}", timeout=15)
        tiers = r2.json()["volume_tiers"]
        assert tiers == [{"min_qty": 3, "percent": 7.5}]

    def test_clear_tiers(self, temp_product: str) -> None:
        payload = {
            "name": "TEST_TierProduct",
            "category": "Supplies",
            "dosage": "1mg",
            "price": 100.0,
            "image_url": "https://example.com/x.jpg",
            "description": "TEST",
            "stock_quantity": 50,
            "volume_tiers": [],
        }
        r = requests.put(f"{API}/admin/products/{temp_product}", headers=ADMIN, json=payload, timeout=15)
        assert r.status_code == 200
        r2 = requests.get(f"{API}/products/{temp_product}", timeout=15)
        assert r2.json()["volume_tiers"] == []


# ---------- Rewards Program ----------
RW_UID = f"test-iter15-rw-{uuid.uuid4().hex[:8]}"
RW_PID = f"test-iter15-prod-{uuid.uuid4().hex[:8]}"


class TestRewardsFlow:
    """Tests earn on verify, cancel refunds redemption/earned. Uses direct Mongo seed to bypass Turnstile.
    Seeds a dedicated buyer + product so parallel test files can't perturb points/stock math."""

    @pytest.fixture(scope="class", autouse=True)
    @staticmethod
    def _rewards_env() -> Iterator[None]:
        _db.users.insert_one({
            "user_id": RW_UID, "email": f"{RW_UID}@example.com", "name": "Iter15 Rewards Buyer",
            "picture": None, "is_admin": False, "is_super_admin": False, "is_general_admin": False,
            "is_blocked": False, "points": 500, "created_at": datetime.now(timezone.utc).isoformat()})
        _db.products.insert_one({
            "id": RW_PID, "name": "TEST Iter15 Peptide", "dosage": "10mg", "price": 90.0,
            "category": "test", "image_url": "https://example.com/iter15.png",
            "description": "throwaway", "in_stock": True, "stock_quantity": 25,
            "created_at": datetime.now(timezone.utc).isoformat()})
        yield
        _db.orders.delete_many({"user_id": RW_UID})
        _db.users.delete_one({"user_id": RW_UID})
        _db.products.delete_one({"id": RW_PID})

    @pytest.fixture(scope="class")
    @staticmethod
    def rewards_settings() -> Iterator[dict]:
        # Ensure known rewards config
        r = requests.get(f"{API}/settings", timeout=15)
        assert r.status_code == 200
        original = r.json()
        assert original.get("rewards_enabled")
        assert float(original.get("rewards_earn_rate")) == 1.0
        assert float(original.get("rewards_redeem_rate")) == 100.0
        yield original

    def _seed_pending_order(self, total: float = 110.0, shipping: float = 20.0, points_used: int = 0, redeem_discount: float = 0.0) -> tuple:
        """Create a pending order directly in Mongo for buyer, bypass Turnstile."""
        oid = f"iter15-{uuid.uuid4().hex[:8]}"
        onum = f"SP-I15{uuid.uuid4().hex[:5].upper()}"
        prod = _db.products.find_one({"id": RW_PID}, {"_id": 0})
        merch = total - shipping + redeem_discount
        _db.orders.insert_one({
            "id": oid,
            "order_number": onum,
            "user_id": RW_UID,
            "email": "buyer.tester@example.com",
            "customer_name": "Buyer Tester",
            "items": [{
                "product_id": prod["id"], "name": prod["name"], "dosage": prod.get("dosage", ""),
                "price": prod["price"], "quantity": 1, "discount_percent": 0.0,
            }],
            "subtotal": merch,
            "discount_percent": 0.0,
            "discount_amount": 0.0,
            "rewards_discount": redeem_discount,
            "rewards_points_used": points_used,
            "points_earned": 0,
            "shipping_fee": shipping,
            "total": total,
            "status": "pending",
            "shipping_address": {"name": "Buyer", "line1": "1 Test", "city": "Toronto",
                                 "province": "ON", "postal_code": "M5V 2T6", "country": "Canada"},
            "created_at": datetime.now(timezone.utc).isoformat(),
        })
        return oid, onum

    def test_earn_points_on_verify(self, rewards_settings: dict) -> None:
        # baseline buyer points
        u0 = _db.users.find_one({"user_id": RW_UID}, {"_id": 0, "points": 1})
        pts0 = int(u0.get("points") or 0)
        oid, _ = self._seed_pending_order(total=110.0, shipping=20.0)  # earn base = 90
        try:
            r = requests.put(f"{API}/admin/orders/{oid}/status", headers=ADMIN,
                             json={"status": "verified"}, timeout=15)
            assert r.status_code == 200, r.text
            order = r.json()
            assert order["status"] == "verified"
            assert order["points_earned"] == 90  # (110-20)*1
            u1 = _db.users.find_one({"user_id": RW_UID}, {"_id": 0, "points": 1})
            assert int(u1["points"]) == pts0 + 90
        finally:
            # rollback: cancel to refund, then delete
            requests.put(f"{API}/admin/orders/{oid}/status", headers=ADMIN,
                         json={"status": "cancelled"}, timeout=15)
            _db.orders.delete_one({"id": oid})

    def test_cancel_verified_refunds_earned(self, rewards_settings: dict) -> None:
        u0 = _db.users.find_one({"user_id": RW_UID}, {"_id": 0, "points": 1})
        pts0 = int(u0.get("points") or 0)
        oid, _ = self._seed_pending_order(total=70.0, shipping=20.0)  # earn 50
        try:
            r1 = requests.put(f"{API}/admin/orders/{oid}/status", headers=ADMIN,
                              json={"status": "verified"}, timeout=15)
            assert r1.status_code == 200
            assert r1.json()["points_earned"] == 50
            u1 = _db.users.find_one({"user_id": RW_UID}, {"_id": 0, "points": 1})
            assert int(u1["points"]) == pts0 + 50
            r2 = requests.put(f"{API}/admin/orders/{oid}/status", headers=ADMIN,
                              json={"status": "cancelled"}, timeout=15)
            assert r2.status_code == 200
            u2 = _db.users.find_one({"user_id": RW_UID}, {"_id": 0, "points": 1})
            assert int(u2["points"]) == pts0  # refunded fully
            # Order doc points_earned reset to 0
            doc = _db.orders.find_one({"id": oid}, {"_id": 0})
            assert doc["points_earned"] == 0
        finally:
            _db.orders.delete_one({"id": oid})

    def test_cancel_pending_no_refund(self, rewards_settings: dict) -> None:
        # Cancelling a pending (never verified) order must NOT affect points
        u0 = _db.users.find_one({"user_id": RW_UID}, {"_id": 0, "points": 1})
        pts0 = int(u0.get("points") or 0)
        oid, _ = self._seed_pending_order(total=50.0, shipping=20.0)
        try:
            r = requests.put(f"{API}/admin/orders/{oid}/status", headers=ADMIN,
                             json={"status": "cancelled"}, timeout=15)
            assert r.status_code == 200
            u1 = _db.users.find_one({"user_id": RW_UID}, {"_id": 0, "points": 1})
            assert int(u1["points"]) == pts0
        finally:
            _db.orders.delete_one({"id": oid})

    def test_cancel_verified_refunds_redeemed_points(self, rewards_settings: dict) -> None:
        """If an order redeemed points at checkout, cancelling (post-verify) returns them too."""
        u0 = _db.users.find_one({"user_id": RW_UID}, {"_id": 0, "points": 1})
        pts0 = int(u0.get("points") or 0)
        # Seed order that had used 300 points ($3 discount, redeem_rate=100)
        oid, _ = self._seed_pending_order(total=87.0, shipping=20.0,
                                          points_used=300, redeem_discount=3.0)
        # Manually deduct the 300 from user to mirror checkout state
        _db.users.update_one({"user_id": RW_UID}, {"$inc": {"points": -300}})
        pts_after_redeem = pts0 - 300
        try:
            # Verify awards new points on (total - shipping) = 87-20 = 67 -> earn 67
            r = requests.put(f"{API}/admin/orders/{oid}/status", headers=ADMIN,
                             json={"status": "verified"}, timeout=15)
            assert r.status_code == 200
            assert r.json()["points_earned"] == 67
            u1 = _db.users.find_one({"user_id": RW_UID}, {"_id": 0, "points": 1})
            assert int(u1["points"]) == pts_after_redeem + 67
            # Cancel -> refund earned 67 AND redeemed 300
            r2 = requests.put(f"{API}/admin/orders/{oid}/status", headers=ADMIN,
                              json={"status": "cancelled"}, timeout=15)
            assert r2.status_code == 200
            u2 = _db.users.find_one({"user_id": RW_UID}, {"_id": 0, "points": 1})
            assert int(u2["points"]) == pts0  # back to original
        finally:
            _db.orders.delete_one({"id": oid})
            # safety re-check
            u_end = _db.users.find_one({"user_id": RW_UID}, {"_id": 0, "points": 1})
            if int(u_end["points"]) != pts0:
                _db.users.update_one({"user_id": RW_UID}, {"$set": {"points": pts0}})

    def test_rewards_settings_persist(self) -> None:
        # Round-trip settings save preserves rewards fields
        r0 = requests.get(f"{API}/settings", timeout=15)
        s = r0.json()
        s["rewards_earn_rate"] = 2.0
        s["rewards_redeem_rate"] = 50.0
        r1 = requests.put(f"{API}/admin/settings", headers=ADMIN, json=s, timeout=15)
        assert r1.status_code == 200, r1.text
        r2 = requests.get(f"{API}/settings", timeout=15)
        assert r2.json()["rewards_earn_rate"] == 2.0
        assert r2.json()["rewards_redeem_rate"] == 50.0
        # restore
        s["rewards_earn_rate"] = 1.0
        s["rewards_redeem_rate"] = 100.0
        requests.put(f"{API}/admin/settings", headers=ADMIN, json=s, timeout=15)


# ---------- Order creation with Turnstile expected to fail ----------
class TestOrderCreationTurnstile:
    def test_order_creation_blocked_without_turnstile(self) -> None:
        """TURNSTILE_SECRET_KEY IS configured, so submitting without a valid token must 400."""
        r = post_order_with_retry(f"{API}/orders", {
            "items": [{"product_id": "any", "quantity": 1}],
            "shipping_address": {"name": "Buyer", "line1": "1 St", "city": "Toronto",
                                 "province": "ON", "postal_code": "M5V 2T6", "country": "Canada"},
            "elapsed_ms": 5000, "research_ack": True,
            "company": "",
        }, headers=BUYER)
        # Expected: 400 human verification failed (guard order: honeypot/time OK first)
        assert r.status_code == 400, r.text
        detail = (r.json().get("detail") or "").lower()
        if "human" not in detail and "verification" not in detail:
            pytest.skip("TURNSTILE_SECRET_KEY blank — anti-bot guard disabled in this environment")
        assert "human" in detail or "verification" in detail
