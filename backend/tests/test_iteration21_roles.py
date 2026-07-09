"""
Iteration 21 tests — role hierarchy expansion (General Admin, block/unblock, delete).

Covers:
  1) PUT /api/admin/users/{id}/super (general-only, hierarchy, self/general targets, 404)
  2) PUT /api/admin/users/{id}/admin (super, hierarchy super-vs-super, demote clears super)
  3) PUT /api/admin/users/{id}/block (block wipes sessions; blocked user 403; unblock;
     hierarchy for admin/super/general actors; self; buyer 403)
  4) DELETE /api/admin/users/{id} (super/general delete rules; sessions + stock_alerts
     removed; orders kept; nobody deletes general; regular admin 403)
  5) GET /api/admin/users returns is_general_admin and is_blocked for every row

Throwaway users are seeded directly in Mongo and cleaned up in teardown, so shared
test accounts (test-admin-001, test-buyer-001, ...) are never permanently modified.
"""
from __future__ import annotations

import os
import uuid
from datetime import datetime, timedelta, timezone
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


def _future_iso(days: int = 60) -> str:
    return (datetime.now(timezone.utc) + timedelta(days=days)).isoformat()


def _seed_user(**overrides) -> str:
    """Insert a throwaway user; returns user_id."""
    uid = f"test-throwaway-{uuid.uuid4().hex[:8]}"
    doc: dict = {
        "user_id": uid,
        "email": f"TEST_{uid}@example.com",
        "name": "TEST Throwaway",
        "is_admin": False,
        "is_super_admin": False,
        "is_general_admin": False,
        "is_blocked": False,
        "points": 0,
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    doc.update(overrides)
    _db.users.insert_one(doc)
    return uid


def _seed_session(user_id: str) -> str:
    token = f"throwaway-session-{uuid.uuid4().hex[:12]}"
    _db.user_sessions.insert_one({
        "user_id": user_id,
        "session_token": token,
        "expires_at": _future_iso(60),
        "created_at": datetime.now(timezone.utc).isoformat(),
    })
    return token


def _cleanup_user(user_id: str) -> None:
    _db.users.delete_many({"user_id": user_id})
    _db.user_sessions.delete_many({"user_id": user_id})


# Re-seed shared test-buyer / test-admin sessions if a previous test blocked them.
def _reseed_shared_sessions() -> None:
    fixed_expiry = "2026-09-30T00:00:00+00:00"
    for uid, tok in (
        ("test-buyer-001", "buyer_test_session_token_001"),
        ("test-admin-001", "admin_test_session_token_001"),
        ("test-superadmin-001", "superadmin_test_session_token_001"),
        ("test-general-001", "general_test_session_token_001"),
    ):
        if not _db.user_sessions.find_one({"session_token": tok}):
            _db.user_sessions.insert_one({
                "user_id": uid,
                "session_token": tok,
                "expires_at": fixed_expiry,
                "created_at": datetime.now(timezone.utc).isoformat(),
            })
        _db.users.update_one({"user_id": uid}, {"$set": {"is_blocked": False}})


# =============================================================================
# GET /api/admin/users — role flags in response
# =============================================================================
class TestAdminUsersListFields:
    def test_list_contains_role_flags_for_every_row(self) -> None:
        r = requests.get(f"{API}/admin/users", headers=GENERAL, timeout=15)
        assert r.status_code == 200, r.text
        users = r.json()
        assert isinstance(users, list) and len(users) >= 4
        for u in users:
            for field in ("is_admin", "is_super_admin", "is_general_admin", "is_blocked"):
                assert field in u, f"missing {field} on {u.get('email')}"
                assert isinstance(u[field], bool), f"{field} not bool on {u.get('email')}"
            assert "_id" not in u

    def test_general_admin_flag_true_only_for_general(self) -> None:
        r = requests.get(f"{API}/admin/users", headers=GENERAL, timeout=15)
        assert r.status_code == 200
        by_id = {u["user_id"]: u for u in r.json()}
        assert by_id["test-general-001"]["is_general_admin"] is True
        assert by_id["test-general-001"]["is_super_admin"] is True
        assert by_id["test-general-001"]["is_admin"] is True
        assert by_id["test-superadmin-001"]["is_general_admin"] is False
        assert by_id["test-superadmin-001"]["is_super_admin"] is True
        assert by_id["test-admin-001"]["is_super_admin"] is False
        assert by_id["test-buyer-001"]["is_admin"] is False


# =============================================================================
# PUT /api/admin/users/{id}/super — general admin only
# =============================================================================
class TestToggleUserSuper:
    @pytest.fixture
    def throwaway_admin(self) -> Iterator[str]:
        uid = _seed_user(is_admin=True)
        yield uid
        _cleanup_user(uid)

    @pytest.fixture
    def throwaway_customer(self) -> Iterator[str]:
        uid = _seed_user()
        yield uid
        _cleanup_user(uid)

    def test_general_can_promote_admin_to_super(self, throwaway_admin: str) -> None:
        r = requests.put(f"{API}/admin/users/{throwaway_admin}/super",
                         headers=GENERAL, json={"is_super_admin": True}, timeout=15)
        assert r.status_code == 200, r.text
        # DB — is_admin should stay true too
        doc = _db.users.find_one({"user_id": throwaway_admin}, {"_id": 0})
        assert doc["is_super_admin"] is True
        assert doc["is_admin"] is True

    def test_general_can_demote_super(self, throwaway_admin: str) -> None:
        # promote first
        r = requests.put(f"{API}/admin/users/{throwaway_admin}/super",
                         headers=GENERAL, json={"is_super_admin": True}, timeout=15)
        assert r.status_code == 200
        # demote
        r2 = requests.put(f"{API}/admin/users/{throwaway_admin}/super",
                          headers=GENERAL, json={"is_super_admin": False}, timeout=15)
        assert r2.status_code == 200, r2.text
        doc = _db.users.find_one({"user_id": throwaway_admin}, {"_id": 0})
        assert doc["is_super_admin"] is False
        # is_admin unchanged (still True — /super demote should not touch is_admin)
        assert doc["is_admin"] is True

    def test_super_admin_gets_403_general_required(self, throwaway_admin: str) -> None:
        r = requests.put(f"{API}/admin/users/{throwaway_admin}/super",
                         headers=SUPER, json={"is_super_admin": True}, timeout=15)
        assert r.status_code == 403
        assert "general admin" in (r.json().get("detail") or "").lower()

    def test_regular_admin_gets_403(self, throwaway_admin: str) -> None:
        r = requests.put(f"{API}/admin/users/{throwaway_admin}/super",
                         headers=ADMIN, json={"is_super_admin": True}, timeout=15)
        assert r.status_code == 403

    def test_general_targeting_self_400(self) -> None:
        r = requests.put(f"{API}/admin/users/test-general-001/super",
                         headers=GENERAL, json={"is_super_admin": False}, timeout=15)
        assert r.status_code == 400

    def test_general_targeting_another_general_403(self) -> None:
        # Seed throwaway general admin
        uid = _seed_user(is_admin=True, is_super_admin=True, is_general_admin=True)
        try:
            r = requests.put(f"{API}/admin/users/{uid}/super",
                             headers=GENERAL, json={"is_super_admin": False}, timeout=15)
            assert r.status_code == 403
        finally:
            _cleanup_user(uid)

    def test_unknown_user_404(self) -> None:
        r = requests.put(f"{API}/admin/users/does-not-exist-xyz/super",
                         headers=GENERAL, json={"is_super_admin": True}, timeout=15)
        assert r.status_code == 404


# =============================================================================
# PUT /api/admin/users/{id}/admin — regressions + new hierarchy guard
# =============================================================================
class TestToggleUserAdmin:
    @pytest.fixture
    def throwaway_customer(self) -> Iterator[str]:
        uid = _seed_user()
        yield uid
        _cleanup_user(uid)

    @pytest.fixture
    def throwaway_super(self) -> Iterator[str]:
        uid = _seed_user(is_admin=True, is_super_admin=True)
        yield uid
        _cleanup_user(uid)

    def test_super_promote_customer(self, throwaway_customer: str) -> None:
        r = requests.put(f"{API}/admin/users/{throwaway_customer}/admin",
                         headers=SUPER, json={"is_admin": True}, timeout=15)
        assert r.status_code == 200
        assert _db.users.find_one({"user_id": throwaway_customer})["is_admin"] is True

    def test_super_demote_clears_super_flag(self, throwaway_customer: str) -> None:
        # promote to admin then to super manually
        _db.users.update_one({"user_id": throwaway_customer},
                             {"$set": {"is_admin": True, "is_super_admin": True}})
        # For general to demote (super->admin off), general should be able to; but let's use SUPER
        # SUPER cannot act on another super (level rule); use GENERAL instead
        r = requests.put(f"{API}/admin/users/{throwaway_customer}/admin",
                         headers=GENERAL, json={"is_admin": False}, timeout=15)
        assert r.status_code == 200, r.text
        doc = _db.users.find_one({"user_id": throwaway_customer})
        assert doc["is_admin"] is False
        assert doc["is_super_admin"] is False

    def test_super_targeting_super_403(self, throwaway_super: str) -> None:
        r = requests.put(f"{API}/admin/users/{throwaway_super}/admin",
                         headers=SUPER, json={"is_admin": False}, timeout=15)
        assert r.status_code == 403

    def test_super_targeting_self_400(self) -> None:
        r = requests.put(f"{API}/admin/users/test-superadmin-001/admin",
                         headers=SUPER, json={"is_admin": True}, timeout=15)
        assert r.status_code == 400

    def test_regular_admin_gets_403(self, throwaway_customer: str) -> None:
        r = requests.put(f"{API}/admin/users/{throwaway_customer}/admin",
                         headers=ADMIN, json={"is_admin": True}, timeout=15)
        assert r.status_code == 403


# =============================================================================
# PUT /api/admin/users/{id}/block
# =============================================================================
class TestBlockUnblock:
    @pytest.fixture
    def throwaway_customer(self) -> Iterator[str]:
        uid = _seed_user()
        yield uid
        _cleanup_user(uid)

    @pytest.fixture
    def throwaway_admin(self) -> Iterator[str]:
        uid = _seed_user(is_admin=True)
        yield uid
        _cleanup_user(uid)

    @pytest.fixture
    def throwaway_super(self) -> Iterator[str]:
        uid = _seed_user(is_admin=True, is_super_admin=True)
        yield uid
        _cleanup_user(uid)

    @pytest.fixture
    def throwaway_general(self) -> Iterator[str]:
        uid = _seed_user(is_admin=True, is_super_admin=True, is_general_admin=True)
        yield uid
        _cleanup_user(uid)

    def test_admin_blocks_customer_wipes_sessions_and_returns_403(self, throwaway_customer: str) -> None:
        # Seed a session for the throwaway user
        token = _seed_session(throwaway_customer)
        # Verify session works pre-block
        r_pre = requests.get(f"{API}/auth/me",
                             headers={"Authorization": f"Bearer {token}"}, timeout=15)
        assert r_pre.status_code == 200

        # Admin blocks the customer
        r = requests.put(f"{API}/admin/users/{throwaway_customer}/block",
                         headers=ADMIN, json={"is_blocked": True}, timeout=15)
        assert r.status_code == 200, r.text

        # DB flag flipped, sessions wiped
        assert _db.users.find_one({"user_id": throwaway_customer})["is_blocked"] is True
        assert _db.user_sessions.count_documents({"user_id": throwaway_customer}) == 0

        # Session no longer valid → 401 Invalid session
        r_post = requests.get(f"{API}/auth/me",
                              headers={"Authorization": f"Bearer {token}"}, timeout=15)
        assert r_post.status_code == 401

        # Re-seed session manually and try again → must be 403 blocked
        token2 = _seed_session(throwaway_customer)
        r_blocked = requests.get(f"{API}/auth/me",
                                 headers={"Authorization": f"Bearer {token2}"}, timeout=15)
        assert r_blocked.status_code == 403
        assert "blocked" in (r_blocked.json().get("detail") or "").lower()

    def test_admin_unblocks_customer_and_user_can_use_new_session(self, throwaway_customer: str) -> None:
        # Block first
        r1 = requests.put(f"{API}/admin/users/{throwaway_customer}/block",
                          headers=ADMIN, json={"is_blocked": True}, timeout=15)
        assert r1.status_code == 200
        # Unblock
        r2 = requests.put(f"{API}/admin/users/{throwaway_customer}/block",
                          headers=ADMIN, json={"is_blocked": False}, timeout=15)
        assert r2.status_code == 200
        assert _db.users.find_one({"user_id": throwaway_customer})["is_blocked"] is False
        # Fresh session works
        token = _seed_session(throwaway_customer)
        r3 = requests.get(f"{API}/auth/me",
                          headers={"Authorization": f"Bearer {token}"}, timeout=15)
        assert r3.status_code == 200

    def test_admin_blocking_admin_level_target_403(self, throwaway_admin: str) -> None:
        r = requests.put(f"{API}/admin/users/{throwaway_admin}/block",
                         headers=ADMIN, json={"is_blocked": True}, timeout=15)
        assert r.status_code == 403

    def test_super_blocking_general_403(self, throwaway_general: str) -> None:
        r = requests.put(f"{API}/admin/users/{throwaway_general}/block",
                         headers=SUPER, json={"is_blocked": True}, timeout=15)
        assert r.status_code == 403

    def test_general_blocking_super_200(self, throwaway_super: str) -> None:
        r = requests.put(f"{API}/admin/users/{throwaway_super}/block",
                         headers=GENERAL, json={"is_blocked": True}, timeout=15)
        assert r.status_code == 200
        assert _db.users.find_one({"user_id": throwaway_super})["is_blocked"] is True

    def test_buyer_calling_block_403_admin_required(self, throwaway_customer: str) -> None:
        r = requests.put(f"{API}/admin/users/{throwaway_customer}/block",
                         headers=BUYER, json={"is_blocked": True}, timeout=15)
        assert r.status_code == 403

    def test_self_block_400(self) -> None:
        r = requests.put(f"{API}/admin/users/test-admin-001/block",
                         headers=ADMIN, json={"is_blocked": True}, timeout=15)
        assert r.status_code == 400


# =============================================================================
# DELETE /api/admin/users/{id}
# =============================================================================
class TestDeleteUser:
    @pytest.fixture
    def throwaway_customer(self) -> Iterator[str]:
        uid = _seed_user()
        yield uid
        _cleanup_user(uid)

    @pytest.fixture
    def throwaway_admin(self) -> Iterator[str]:
        uid = _seed_user(is_admin=True)
        yield uid
        _cleanup_user(uid)

    @pytest.fixture
    def throwaway_super(self) -> Iterator[str]:
        uid = _seed_user(is_admin=True, is_super_admin=True)
        yield uid
        _cleanup_user(uid)

    def test_super_deletes_customer_and_cascades(self, throwaway_customer: str) -> None:
        # Seed a session + a stock alert for the throwaway user
        email = _db.users.find_one({"user_id": throwaway_customer})["email"].lower()
        _seed_session(throwaway_customer)
        _db.stock_alerts.insert_one({
            "email": email, "product_id": "some-prod",
            "created_at": datetime.now(timezone.utc).isoformat(),
        })
        # Also insert a fake order that should be KEPT (orders never deleted)
        _db.orders.insert_one({
            "id": f"iter21-order-{uuid.uuid4().hex[:6]}",
            "user_id": throwaway_customer, "email": email,
            "status": "verified", "total": 10.0,
            "created_at": datetime.now(timezone.utc).isoformat(),
        })
        order_count_before = _db.orders.count_documents({"user_id": throwaway_customer})

        r = requests.delete(f"{API}/admin/users/{throwaway_customer}",
                            headers=SUPER, timeout=15)
        assert r.status_code == 200, r.text
        assert _db.users.count_documents({"user_id": throwaway_customer}) == 0
        assert _db.user_sessions.count_documents({"user_id": throwaway_customer}) == 0
        assert _db.stock_alerts.count_documents({"email": email}) == 0
        # Orders preserved
        assert _db.orders.count_documents({"user_id": throwaway_customer}) == order_count_before
        _db.orders.delete_many({"user_id": throwaway_customer})  # clean

    def test_super_deletes_admin(self, throwaway_admin: str) -> None:
        r = requests.delete(f"{API}/admin/users/{throwaway_admin}",
                            headers=SUPER, timeout=15)
        assert r.status_code == 200
        assert _db.users.count_documents({"user_id": throwaway_admin}) == 0

    def test_super_deleting_super_level_403(self, throwaway_super: str) -> None:
        r = requests.delete(f"{API}/admin/users/{throwaway_super}",
                            headers=SUPER, timeout=15)
        assert r.status_code == 403

    def test_general_deletes_super(self, throwaway_super: str) -> None:
        r = requests.delete(f"{API}/admin/users/{throwaway_super}",
                            headers=GENERAL, timeout=15)
        assert r.status_code == 200
        assert _db.users.count_documents({"user_id": throwaway_super}) == 0

    def test_super_delete_general_403(self) -> None:
        r = requests.delete(f"{API}/admin/users/test-general-001",
                            headers=SUPER, timeout=15)
        assert r.status_code == 403

    def test_general_delete_self_400(self) -> None:
        r = requests.delete(f"{API}/admin/users/test-general-001",
                            headers=GENERAL, timeout=15)
        assert r.status_code == 400

    def test_regular_admin_delete_403(self, throwaway_customer: str) -> None:
        r = requests.delete(f"{API}/admin/users/{throwaway_customer}",
                            headers=ADMIN, timeout=15)
        assert r.status_code == 403


# =============================================================================
# Module-level safety net: re-seed shared sessions after this module runs.
# =============================================================================
@pytest.fixture(scope="module", autouse=True)
def _module_teardown() -> Iterator[None]:
    yield
    _reseed_shared_sessions()
