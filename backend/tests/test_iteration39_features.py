"""Iteration 39: Package protection, research_ack, ticker, points adjust, affiliate coupons."""
import os
import time
import copy
import pytest
import requests

BASE_URL = os.environ.get("REACT_APP_BACKEND_URL", "https://admin-insights-22.preview.emergentagent.com").rstrip("/")
API = f"{BASE_URL}/api"
ADMIN = os.environ.get("TEST_GENERAL_SESSION_TOKEN", "general_test_session_token_001")
BUYER = os.environ.get("TEST_BUYER_SESSION_TOKEN", "buyer_test_session_token_001")
BUYER_ID = "test-buyer-001"

H_ADMIN = {"Authorization": f"Bearer {ADMIN}"}
H_BUYER = {"Authorization": f"Bearer {BUYER}"}


def _post_order(body, retries=3):
    """Handle 30s cooldown 429s."""
    for i in range(retries):
        r = requests.post(f"{API}/orders", json=body, headers=H_BUYER, timeout=30)
        if r.status_code == 429:
            time.sleep(13)
            continue
        return r
    return r


def _sample_order_body(**over):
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
def product_id():
    r = requests.get(f"{API}/products", timeout=15)
    assert r.status_code == 200
    for p in r.json():
        if p.get("in_stock") and p.get("stock_quantity", 0) > 5:
            return p["id"]
    pytest.skip("no in-stock product")


@pytest.fixture(scope="module")
def store_settings():
    r = requests.get(f"{API}/settings", timeout=15)
    assert r.status_code == 200
    return r.json()


# --------------- research_ack ---------------
class TestResearchAck:
    def test_missing_research_ack_400(self, product_id):
        body = _sample_order_body(research_ack=False)
        body["items"] = [{"product_id": product_id, "quantity": 1}]
        r = _post_order(body)
        assert r.status_code == 400
        assert "research" in r.text.lower()

    def test_with_research_ack_ok(self, product_id):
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
    def test_protection_math(self, product_id, store_settings):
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

    def test_protection_off(self, product_id):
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
    def test_ticker_flow(self):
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
    def test_points_adjust(self):
        # baseline
        r = requests.get(f"{API}/admin/users", headers=H_ADMIN, timeout=15)
        assert r.status_code == 200
        buyer = next((u for u in r.json() if u["user_id"] == BUYER_ID), None)
        assert buyer, "buyer not found"
        original = int(buyer.get("points") or 0)

        # +250
        r = requests.put(f"{API}/admin/users/{BUYER_ID}/points",
                         json={"amount": 250, "reason": "test"}, headers=H_ADMIN, timeout=15)
        assert r.status_code == 200
        assert r.json()["points"] == original + 250

        # -250 back
        r = requests.put(f"{API}/admin/users/{BUYER_ID}/points",
                         json={"amount": -250, "reason": "test"}, headers=H_ADMIN, timeout=15)
        assert r.status_code == 200
        assert r.json()["points"] == original

        # zero => 400
        r = requests.put(f"{API}/admin/users/{BUYER_ID}/points",
                         json={"amount": 0, "reason": "test"}, headers=H_ADMIN, timeout=15)
        assert r.status_code == 400

        # non-admin
        r = requests.put(f"{API}/admin/users/{BUYER_ID}/points",
                         json={"amount": 5, "reason": "x"}, headers=H_BUYER, timeout=15)
        assert r.status_code in (401, 403)

        # over-deduct floors at 0 - do last
        r = requests.put(f"{API}/admin/users/{BUYER_ID}/points",
                         json={"amount": -999999, "reason": "test"}, headers=H_ADMIN, timeout=15)
        assert r.status_code == 200
        assert r.json()["points"] == 0

        # restore to 500
        r = requests.put(f"{API}/admin/users/{BUYER_ID}/points",
                         json={"amount": 500, "reason": "restore"}, headers=H_ADMIN, timeout=15)
        assert r.status_code == 200
        assert r.json()["points"] == 500


# --------------- Affiliate Coupons ---------------
class TestAffiliateCoupons:
    def test_affiliate_flow(self, product_id):
        created_ids = []
        order_id = None
        try:
            # invalid commission_type
            r = requests.post(f"{API}/admin/coupons", headers=H_ADMIN, timeout=15, json={
                "code": "AFFBAD", "discount_type": "percent", "discount_value": 5,
                "is_affiliate": True, "affiliate_name": "Bad", "commission_type": "bogus", "commission_value": 10,
            })
            assert r.status_code == 400

            # AFFTEST (percent commission)
            r = requests.post(f"{API}/admin/coupons", headers=H_ADMIN, timeout=15, json={
                "code": "AFFTEST", "discount_type": "percent", "discount_value": 5,
                "is_affiliate": True, "affiliate_name": "Test Partner",
                "commission_type": "percent", "commission_value": 10,
            })
            assert r.status_code == 200, r.text
            created_ids.append(r.json()["id"])

            # AFFPTS (points_per_dollar)
            r = requests.post(f"{API}/admin/coupons", headers=H_ADMIN, timeout=15, json={
                "code": "AFFPTS", "discount_type": "fixed", "discount_value": 2,
                "is_affiliate": True, "affiliate_name": "Pts Partner",
                "commission_type": "points_per_dollar", "commission_value": 10,
            })
            assert r.status_code == 200, r.text
            created_ids.append(r.json()["id"])

            # verify persistence
            r = requests.get(f"{API}/admin/coupons", headers=H_ADMIN, timeout=15)
            data = r.json()
            afftest = next((c for c in data["coupons"] if c["code"] == "AFFTEST"), None)
            assert afftest and afftest["is_affiliate"] and afftest["affiliate_name"] == "Test Partner"
            affpts = next((c for c in data["coupons"] if c["code"] == "AFFPTS"), None)
            assert affpts and affpts.get("commission_type") == "points_per_dollar"
            assert affpts.get("commission_points", 0) == 0

            # Place order with AFFTEST
            time.sleep(31)
            body = _sample_order_body()
            body["items"] = [{"product_id": product_id, "quantity": 1}]
            body["coupon_code"] = "AFFTEST"
            r = _post_order(body)
            assert r.status_code == 200, r.text
            order = r.json()
            order_id = order["id"]

            # verify order (verified status)
            r = requests.put(f"{API}/admin/orders/{order_id}/status",
                             json={"status": "verified"}, headers=H_ADMIN, timeout=15)
            assert r.status_code == 200

            # check commission
            r = requests.get(f"{API}/admin/coupons", headers=H_ADMIN, timeout=15)
            afftest = next((c for c in r.json()["coupons"] if c["code"] == "AFFTEST"), None)
            expected = round(0.10 * order["total"], 2)
            assert abs(afftest.get("commission_earned", 0) - expected) < 0.02, \
                f"expected {expected} got {afftest.get('commission_earned')}"

            affpts = next((c for c in r.json()["coupons"] if c["code"] == "AFFPTS"), None)
            assert "commission_points" in affpts
        finally:
            if order_id:
                requests.delete(f"{API}/admin/orders/{order_id}", headers=H_ADMIN, timeout=15)
            for cid in created_ids:
                requests.delete(f"{API}/admin/coupons/{cid}", headers=H_ADMIN, timeout=15)
