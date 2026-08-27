"""Iteration 39: Package protection, research_ack, ticker, points adjust, affiliate coupons."""
import os
import re
import time
from collections.abc import Iterator

import pytest
import requests

BASE_URL = os.environ.get("REACT_APP_BACKEND_URL", "https://admin-insights-22.preview.emergentagent.com").rstrip("/")
API = f"{BASE_URL}/api"
ADMIN = os.environ.get("TEST_GENERAL_SESSION_TOKEN", "general_test_session_token_001")
BUYER = os.environ.get("TEST_BUYER_SESSION_TOKEN", "buyer_test_session_token_001")
BUYER_ID = "test-buyer-001"

H_ADMIN = {"Authorization": f"Bearer {ADMIN}"}
H_BUYER = {"Authorization": f"Bearer {BUYER}"}


def _post_order(body: dict, retries: int = 8) -> requests.Response:
    """POST an order, riding out 30s-cooldown / rate-limit 429s (parallel workers share the buyer)."""
    r = requests.post(f"{API}/orders", json=body, headers=H_BUYER, timeout=30)
    for _ in range(retries):
        if r.status_code != 429:
            break
        m = re.search(r"(\d+)s", r.text)
        time.sleep(int(m.group(1)) + 2 if m else 45)
        r = requests.post(f"{API}/orders", json=body, headers=H_BUYER, timeout=30)
    return r


def _sample_order_body(**over: object) -> dict:
    body = {
        "items": [{"product_id": None, "quantity": 1}],  # filled later
        "shipping_address": {
            "name": "Test Buyer", "line1": "711 Seventh Ave", "line2": "#106",
            "city": "Vancouver", "province": "BC", "postal_code": "V6Z 1B8",
            "country": "Canada", "phone": "6045551234"
        },
        "payment_method": "etransfer",
        "elapsed_ms": 5000,
        "research_ack": True,
        "package_protection": False,
    }
    body.update(over)
    return body


@pytest.fixture(scope="module")
def product_id() -> str:
    r = requests.get(f"{API}/products", timeout=15)
    assert r.status_code == 200
    for p in r.json():
        if p.get("in_stock") and p.get("stock_quantity", 0) > 5:
            return p["id"]
    pytest.skip("no in-stock product")


@pytest.fixture(scope="module")
def store_settings() -> dict:
    r = requests.get(f"{API}/settings", timeout=15)
    assert r.status_code == 200
    return r.json()


# --------------- research_ack ---------------
class TestResearchAck:
    def test_missing_research_ack_400(self, product_id: str) -> None:
        body = _sample_order_body(research_ack=False)
        body["items"] = [{"product_id": product_id, "quantity": 1}]
        r = _post_order(body)
        assert r.status_code == 400
        assert "research" in r.text.lower()

    def test_with_research_ack_ok(self, product_id: str) -> None:
        body = _sample_order_body(research_ack=True)
        body["items"] = [{"product_id": product_id, "quantity": 1}]
        r = _post_order(body)
        assert r.status_code == 200, r.text
        data = r.json()
        assert data["research_ack"] is True
        # cleanup
        requests.delete(f"{API}/admin/orders/{data['id']}", headers=H_ADMIN)


# --------------- Package Protection ---------------
class TestPackageProtection:
    def test_protection_math(self, product_id: str, store_settings: dict) -> None:
        time.sleep(31)  # cooldown
        body = _sample_order_body(package_protection=True)
        body["items"] = [{"product_id": product_id, "quantity": 1}]
        r = _post_order(body)
        assert r.status_code == 200, r.text
        o = r.json()
        subtotal = o["subtotal"]
        base = subtotal - o.get("discount_amount", 0) - o.get("coupon_discount", 0) - o.get("rewards_discount", 0) + o["shipping_fee"]
        expected = round(0.02 * base, 2)
        assert abs(o["package_protection"] - expected) < 0.02, f"got {o['package_protection']} expected {expected}"
        assert o["package_protection"] > 0
        # cleanup
        requests.delete(f"{API}/admin/orders/{o['id']}", headers=H_ADMIN)

    def test_protection_off(self, product_id: str) -> None:
        time.sleep(31)
        body = _sample_order_body(package_protection=False)
        body["items"] = [{"product_id": product_id, "quantity": 1}]
        r = _post_order(body)
        assert r.status_code == 200, r.text
        o = r.json()
        assert o["package_protection"] == 0.0
        requests.delete(f"{API}/admin/orders/{o['id']}", headers=H_ADMIN)


# --------------- Ticker ---------------
class TestTicker:
    def test_ticker_flow(self) -> None:
        # snapshot
        original = requests.get(f"{API}/admin/ticker", headers=H_ADMIN, timeout=15).json()
        try:
            payload = {"messages": [
                {"text": "TEST active msg", "active": True},
                {"text": "TEST inactive msg", "active": False},
            ]}
            r = requests.put(f"{API}/admin/ticker", json=payload, headers=H_ADMIN, timeout=15)
            assert r.status_code == 200
            saved = r.json()["messages"]
            assert len(saved) == 2

            # public GET returns only active
            pub = requests.get(f"{API}/ticker", timeout=15).json()
            assert len(pub["messages"]) == 1
            assert pub["messages"][0]["text"] == "TEST active msg"

            # admin GET returns both
            adm = requests.get(f"{API}/admin/ticker", headers=H_ADMIN, timeout=15).json()
            assert len(adm["messages"]) == 2

            # > 20 messages => 400
            big = {"messages": [{"text": f"m{i}", "active": True} for i in range(25)]}
            r = requests.put(f"{API}/admin/ticker", json=big, headers=H_ADMIN, timeout=15)
            assert r.status_code == 400

            # non-admin
            r = requests.put(f"{API}/admin/ticker", json=payload, headers=H_BUYER, timeout=15)
            assert r.status_code in (401, 403)
        finally:
            # restore
            restore = {"messages": [{"id": m.get("id"), "text": m["text"], "active": m.get("active", True)} for m in original.get("messages", [])]}
            requests.put(f"{API}/admin/ticker", json=restore, headers=H_ADMIN, timeout=15)


# --------------- Points Adjust ---------------
class TestPointsAdjust:
    @staticmethod
    def _buyer_points() -> int:
        r = requests.get(f"{API}/admin/users", headers=H_ADMIN, timeout=15)
        assert r.status_code == 200
        buyer = next((u for u in r.json() if u["user_id"] == BUYER_ID), None)
        assert buyer, "buyer not found"
        return int(buyer.get("points") or 0)

    @staticmethod
    def _adjust(amount: int, headers: dict = H_ADMIN) -> requests.Response:
        return requests.put(f"{API}/admin/users/{BUYER_ID}/points",
                            json={"amount": amount, "reason": "test"}, headers=headers, timeout=15)

    def test_grant_and_deduct_roundtrip(self) -> None:
        original = self._buyer_points()
        r = self._adjust(250)
        assert r.status_code == 200
        assert r.json()["points"] == original + 250
        r = self._adjust(-250)
        assert r.status_code == 200
        assert r.json()["points"] == original

    def test_zero_amount_rejected(self) -> None:
        assert self._adjust(0).status_code == 400

    def test_non_admin_blocked(self) -> None:
        assert self._adjust(5, headers=H_BUYER).status_code in (401, 403)

    def test_over_deduct_floors_at_zero_then_restore(self) -> None:
        r = self._adjust(-999999)
        assert r.status_code == 200
        assert r.json()["points"] == 0
        r = self._adjust(500)
        assert r.status_code == 200
        assert r.json()["points"] == 500


# --------------- Affiliate Coupons ---------------
AFF_PAYLOADS = [
    {"code": "AFFTEST", "discount_type": "percent", "discount_value": 5,
     "is_affiliate": True, "affiliate_name": "Test Partner",
     "commission_type": "percent", "commission_value": 10},
    {"code": "AFFPTS", "discount_type": "fixed", "discount_value": 2,
     "is_affiliate": True, "affiliate_name": "Pts Partner",
     "commission_type": "points_per_dollar", "commission_value": 10},
]


class TestAffiliateCoupons:
    @staticmethod
    def _coupon(code: str) -> dict | None:
        r = requests.get(f"{API}/admin/coupons", headers=H_ADMIN, timeout=15)
        assert r.status_code == 200
        return next((c for c in r.json()["coupons"] if c["code"] == code), None)

    @pytest.fixture(scope="class")
    def affiliate_coupons(self) -> Iterator[dict]:
        created = {}
        for payload in AFF_PAYLOADS:
            stale = self._coupon(payload["code"])
            if stale:
                requests.delete(f"{API}/admin/coupons/{stale['id']}", headers=H_ADMIN, timeout=15)
            r = requests.post(f"{API}/admin/coupons", headers=H_ADMIN, timeout=15, json=payload)
            assert r.status_code == 200, r.text
            created[payload["code"]] = r.json()["id"]
        yield created
        for cid in created.values():
            requests.delete(f"{API}/admin/coupons/{cid}", headers=H_ADMIN, timeout=15)

    def test_invalid_commission_type_rejected(self) -> None:
        r = requests.post(f"{API}/admin/coupons", headers=H_ADMIN, timeout=15, json={
            "code": "AFFBAD", "discount_type": "percent", "discount_value": 5,
            "is_affiliate": True, "affiliate_name": "Bad", "commission_type": "bogus", "commission_value": 10,
        })
        assert r.status_code == 400

    def test_affiliate_fields_persisted(self, affiliate_coupons: dict) -> None:
        afftest = self._coupon("AFFTEST")
        assert afftest and afftest["is_affiliate"] and afftest["affiliate_name"] == "Test Partner"
        affpts = self._coupon("AFFPTS")
        assert affpts and affpts.get("commission_type") == "points_per_dollar"
        assert affpts.get("commission_points", 0) == 0

    def test_commission_accrues_on_paid_order(self, affiliate_coupons: dict, product_id: str) -> None:
        time.sleep(31)  # order cooldown
        body = _sample_order_body(coupon_code="AFFTEST")
        body["items"] = [{"product_id": product_id, "quantity": 1}]
        r = _post_order(body)
        assert r.status_code == 200, r.text
        order = r.json()
        try:
            r = requests.put(f"{API}/admin/orders/{order['id']}/status",
                             json={"status": "verified"}, headers=H_ADMIN, timeout=15)
            assert r.status_code == 200
            afftest = self._coupon("AFFTEST")
            expected = round(0.10 * order["total"], 2)
            assert abs(afftest.get("commission_earned", 0) - expected) < 0.02, \
                f"expected {expected} got {afftest.get('commission_earned')}"
            assert "commission_points" in self._coupon("AFFPTS")
        finally:
            requests.delete(f"{API}/admin/orders/{order['id']}", headers=H_ADMIN, timeout=15)
