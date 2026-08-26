"""Iteration 37 — post-refactor regression for /app/backend/routes/orders.py.

Verifies that the split of `_price_order` / `_resolve_coupons` into small
helpers is behaviour-preserving: multi-coupon stacking, non-stackable
enforcement, dedupe, legacy string coupon path, and pending<->verified
transitions all still work.
"""

import os
import time
import uuid

import pytest
import requests

BASE_URL = os.environ.get("REACT_APP_BACKEND_URL", "").rstrip("/")
API = f"{BASE_URL}/api"
ADMIN = {"Authorization": "Bearer general_test_session_token_001"}
BUYER = {"Authorization": "Bearer buyer_test_session_token_001"}
BUYER_ID = "test-buyer-001"

# Product priced >= $50 (from live catalog) — used everywhere below.
PRODUCT_ID = "8eb1ae6b-9519-4c1a-bc23-40ce14b2b10b"  # Retatrutide $100

SHIP_ADDR = {
    "name": "Buyer Tester",
    "line1": "123 Test Ave",
    "city": "Victoria",
    "province": "BC",
    "postal_code": "V1Y 9X2",
    "country": "Canada",
}

created_orders: list[str] = []
created_coupons: dict[str, str] = {}  # code -> id


def _wait_cooldown():
    """Backend enforces 30s per-user cooldown between order creations."""
    time.sleep(31)


def _place_order(coupon_codes=None, coupon_code=None, expect_status=200):
    body = {
        "items": [{"product_id": PRODUCT_ID, "quantity": 1}],
        "shipping_address": SHIP_ADDR,
        "payment_method": "etransfer",
        "elapsed_ms": 9999, "research_ack": True,
    }
    if coupon_codes is not None:
        body["coupon_codes"] = coupon_codes
    if coupon_code is not None:
        body["coupon_code"] = coupon_code
    r = requests.post(f"{API}/orders", json=body, headers=BUYER, timeout=30)
    for _ in range(6):  # ride out 429 cooldown collisions with other xdist workers
        if r.status_code != 429:
            break
        time.sleep(12)
        r = requests.post(f"{API}/orders", json=body, headers=BUYER, timeout=30)
    assert r.status_code == expect_status, f"expected {expect_status}, got {r.status_code}: {r.text[:400]}"
    return r


def _create_coupon(code, discount_type, discount_value, stackable):
    body = {
        "code": code,
        "discount_type": discount_type,
        "discount_value": discount_value,
        "stackable": stackable,
        "once_per_user": False,
    }
    r = requests.post(f"{API}/admin/coupons", json=body, headers=ADMIN, timeout=15)
    assert r.status_code == 200, f"coupon create failed: {r.status_code} {r.text[:300]}"
    j = r.json()
    created_coupons[code] = j["id"]
    return j


def _get_buyer_points() -> int:
    r = requests.get(f"{API}/auth/me", headers=BUYER, timeout=10)
    assert r.status_code == 200, r.text
    return int(r.json().get("points") or 0)


@pytest.fixture(scope="module", autouse=True)
def setup_and_cleanup():
    # Cleanup any leftovers from a previous run.
    for code in ("CRPRIM", "CRSTACK", "CRPRIM2"):
        r = requests.get(f"{API}/admin/coupons", headers=ADMIN, timeout=10)
        if r.status_code == 200:
            payload = r.json()
            entries = payload.get("coupons", payload) if isinstance(payload, dict) else payload
            for c in entries:
                if isinstance(c, dict) and c.get("code") == code:
                    requests.delete(f"{API}/admin/coupons/{c['id']}", headers=ADMIN, timeout=10)
    yield
    # Teardown: delete every order + coupon created during the run.
    for oid in created_orders:
        requests.delete(f"{API}/admin/orders/{oid}", headers=ADMIN, timeout=15)
    for cid in created_coupons.values():
        requests.delete(f"{API}/admin/coupons/{cid}", headers=ADMIN, timeout=15)


# ---------- Sanity ---------- #

def test_00_baseline_buyer_points_and_health():
    assert _get_buyer_points() == 500, "buyer should start at 500 points"


# ---------- Coupon lifecycle ---------- #

def test_01_create_coupons():
    _create_coupon("CRPRIM", "percent", 10, stackable=False)
    _create_coupon("CRSTACK", "fixed", 5, stackable=True)
    _create_coupon("CRPRIM2", "fixed", 2, stackable=False)
    assert set(created_coupons.keys()) == {"CRPRIM", "CRSTACK", "CRPRIM2"}


# ---------- Pricing / stacking regressions ---------- #

def test_02_stacked_coupons_apply_in_order():
    """CRPRIM (10% of subtotal) + CRSTACK ($5 on remainder). Order gets 2 coupons applied."""
    _wait_cooldown()
    r = _place_order(coupon_codes=["CRPRIM", "CRSTACK"])
    o = r.json()
    created_orders.append(o["id"])
    subtotal = o["subtotal"]
    coupons_applied = o["coupons_applied"]
    assert len(coupons_applied) == 2, f"expected 2 coupons, got {coupons_applied}"
    codes = [c["code"] for c in coupons_applied]
    assert codes == ["CRPRIM", "CRSTACK"], codes
    assert coupons_applied[0]["discount"] == round(subtotal * 0.10, 2)
    assert coupons_applied[1]["discount"] == 5.0
    expected_coupon_discount = round(coupons_applied[0]["discount"] + 5.0, 2)
    assert o["coupon_discount"] == expected_coupon_discount
    # total = subtotal - coupon_discount + shipping (no rewards, etransfer no card_fee)
    expected_total = round(subtotal - expected_coupon_discount + o["shipping_fee"], 2)
    assert o["total"] == expected_total, (o["total"], expected_total)


def test_03_two_non_stackable_rejected():
    _wait_cooldown()
    r = _place_order(coupon_codes=["CRPRIM", "CRPRIM2"], expect_status=400)
    detail = r.json().get("detail", "").lower()
    assert "non-stackable" in detail or "only one" in detail, detail


def test_04_duplicate_codes_deduped():
    _wait_cooldown()
    r = _place_order(coupon_codes=["CRSTACK", "CRSTACK"])
    o = r.json()
    created_orders.append(o["id"])
    assert len(o["coupons_applied"]) == 1
    assert o["coupons_applied"][0]["code"] == "CRSTACK"
    assert o["coupons_applied"][0]["discount"] == 5.0


def test_05_legacy_single_coupon_field_still_works():
    _wait_cooldown()
    r = _place_order(coupon_code="CRPRIM")
    o = r.json()
    created_orders.append(o["id"])
    # exactly one applied coupon, either the primary or the bulk depending on bigger-wins.
    # Since we have 1 unit priced $100 (no volume discount tier), primary should win.
    assert len(o["coupons_applied"]) == 1
    assert o["coupons_applied"][0]["code"] == "CRPRIM"
    assert o["coupons_applied"][0]["discount"] == round(o["subtotal"] * 0.10, 2)


# ---------- Status transitions (points + stock) ---------- #

def test_06_status_transitions_pending_verified_roundtrip():
    order_id = created_orders[0]  # from test_02
    # Fetch initial state
    r = requests.get(f"{API}/admin/orders", headers=ADMIN, timeout=15)
    assert r.status_code == 200
    orders = {o["id"]: o for o in r.json()}
    order = orders[order_id]
    assert order["status"] == "pending"

    # points baseline (should still be 500 since orders in pending haven't awarded)
    pts_before = _get_buyer_points()

    # pending -> verified
    r = requests.put(
        f"{API}/admin/orders/{order_id}/status",
        json={"status": "verified"},
        headers=ADMIN,
        timeout=15,
    )
    assert r.status_code == 200, r.text
    verified = r.json()
    assert verified["status"] == "verified"
    pts_earned = int(verified.get("points_earned") or 0)
    assert pts_earned > 0, f"expected points awarded on verify, got {verified}"

    pts_after_verify = _get_buyer_points()
    assert pts_after_verify == pts_before + pts_earned, (pts_before, pts_after_verify, pts_earned)

    # verified -> pending (claw back)
    r = requests.put(
        f"{API}/admin/orders/{order_id}/status",
        json={"status": "pending"},
        headers=ADMIN,
        timeout=15,
    )
    assert r.status_code == 200, r.text
    back = r.json()
    assert back["status"] == "pending"
    assert int(back.get("points_earned") or 0) == 0

    pts_after_unverify = _get_buyer_points()
    assert pts_after_unverify == pts_before, (pts_before, pts_after_unverify)

    # re-verify to prove idempotence of transitions
    r = requests.put(
        f"{API}/admin/orders/{order_id}/status",
        json={"status": "verified"},
        headers=ADMIN,
        timeout=15,
    )
    assert r.status_code == 200, r.text
    reverified = r.json()
    assert reverified["status"] == "verified"
    assert int(reverified.get("points_earned") or 0) > 0
    # Send back to pending so cleanup returns points to baseline.
    r = requests.put(
        f"{API}/admin/orders/{order_id}/status",
        json={"status": "pending"},
        headers=ADMIN,
        timeout=15,
    )
    assert r.status_code == 200


# ---------- Cleanup verification ---------- #

def test_99_cleanup_restores_baseline():
    # explicit deletions (module fixture also does this, but do it now so we can assert points)
    for oid in list(created_orders):
        r = requests.delete(f"{API}/admin/orders/{oid}", headers=ADMIN, timeout=15)
        assert r.status_code in (200, 204, 404), r.text
    created_orders.clear()
    for code, cid in list(created_coupons.items()):
        r = requests.delete(f"{API}/admin/coupons/{cid}", headers=ADMIN, timeout=15)
        assert r.status_code in (200, 204, 404), r.text
    created_coupons.clear()
    assert _get_buyer_points() == 500, "buyer points should return to 500 baseline"
