"""
Iteration 12 - Shipping-address checkout tests
Verifies POST /api/orders with the newly-added shipping_address validation.
Assumes TURNSTILE_SECRET_KEY is temporarily blanked (verify_turnstile returns True).
"""
import os
import time
import pytest
import requests

BASE_URL = os.environ.get("REACT_APP_BACKEND_URL", "https://biolabs-preview.preview.emergentagent.com").rstrip("/")
API = f"{BASE_URL}/api"

from dotenv import load_dotenv
load_dotenv("/app/backend/.env")
BUYER_TOKEN = os.environ["TEST_BUYER_SESSION_TOKEN"]
ADMIN_TOKEN = os.environ["TEST_ADMIN_SESSION_TOKEN"]

BUYER_HEADERS = {"Authorization": f"Bearer {BUYER_TOKEN}", "Content-Type": "application/json"}
ADMIN_HEADERS = {"Authorization": f"Bearer {ADMIN_TOKEN}", "Content-Type": "application/json"}


@pytest.fixture(scope="module")
def product_id():
    """Pick a product priced under threshold so shipping_fee=20 applies."""
    r = requests.get(f"{API}/products", timeout=10)
    assert r.status_code == 200, r.text
    products = r.json()
    assert products, "No products seeded"
    # pick first in_stock product
    for p in products:
        if p.get("in_stock", True) and p.get("stock_quantity", 1) > 0:
            return p
    return products[0]


@pytest.fixture(scope="module", autouse=True)
def cleanup_created_orders():
    created_ids = []
    yield created_ids
    # Cancel any orders we created
    for oid in created_ids:
        try:
            requests.put(
                f"{API}/admin/orders/{oid}/status",
                headers=ADMIN_HEADERS,
                json={"status": "cancelled"},
                timeout=10,
            )
        except Exception:
            pass


VALID_ADDRESS = {
    "name": "Buyer Tester",
    "line1": "123 Main St",
    "line2": "Unit 4",
    "city": "Toronto",
    "province": "Ontario",
    "postal_code": "M5V 2T6",
    "country": "Canada",
    "phone": "416-555-0123",
}


def _payload(product, address=None, elapsed_ms=3000):
    return {
        "items": [{"product_id": product["id"], "quantity": 1}],
        "shipping_address": address if address is not None else dict(VALID_ADDRESS),
        "turnstile_token": None,
        "elapsed_ms": elapsed_ms,
        "company": "",
    }


class TestShippingAddressValidation:
    """Empty-field + postal-format validation should return HTTP 400 with specific messages."""

    def test_empty_city_returns_400(self, product_id):
        addr = dict(VALID_ADDRESS)
        addr["city"] = ""
        r = requests.post(f"{API}/orders", headers=BUYER_HEADERS, json=_payload(product_id, addr), timeout=15)
        assert r.status_code == 400, f"Expected 400, got {r.status_code}: {r.text}"
        detail = r.json().get("detail", "")
        assert "complete your shipping address" in detail.lower(), f"Unexpected detail: {detail}"

    def test_invalid_postal_12345_returns_400(self, product_id):
        addr = dict(VALID_ADDRESS)
        addr["postal_code"] = "12345"
        r = requests.post(f"{API}/orders", headers=BUYER_HEADERS, json=_payload(product_id, addr), timeout=15)
        assert r.status_code == 400, f"Expected 400, got {r.status_code}: {r.text}"
        detail = r.json().get("detail", "")
        assert "valid canadian postal code" in detail.lower(), f"Unexpected detail: {detail}"

    def test_missing_shipping_address_returns_422(self, product_id):
        body = _payload(product_id)
        body.pop("shipping_address")
        r = requests.post(f"{API}/orders", headers=BUYER_HEADERS, json=body, timeout=15)
        assert r.status_code == 422, f"Expected 422, got {r.status_code}: {r.text}"

    def test_empty_name_returns_400(self, product_id):
        addr = dict(VALID_ADDRESS)
        addr["name"] = ""
        r = requests.post(f"{API}/orders", headers=BUYER_HEADERS, json=_payload(product_id, addr), timeout=15)
        assert r.status_code == 400
        assert "complete your shipping address" in r.json().get("detail", "").lower()


class TestValidOrderCreation:
    """Valid order with lowercase postal 'm5v 2t6' should be created + normalized."""

    def test_valid_order_normalizes_postal_and_totals(self, product_id, cleanup_created_orders):
        addr = dict(VALID_ADDRESS)
        addr["postal_code"] = "m5v 2t6"  # lowercase - should be normalized
        payload = _payload(product_id, addr)

        r = requests.post(f"{API}/orders", headers=BUYER_HEADERS, json=payload, timeout=15)
        assert r.status_code == 200, f"Expected 200, got {r.status_code}: {r.text}"
        order = r.json()
        cleanup_created_orders.append(order["id"])

        # Verify postal normalization
        assert order["shipping_address"]["postal_code"] == "M5V 2T6", \
            f"Postal not normalized: {order['shipping_address']['postal_code']}"
        assert order["shipping_address"]["city"] == "Toronto"
        assert order["shipping_address"]["province"] == "Ontario"
        assert order["shipping_address"]["country"] == "Canada"
        assert order["shipping_address"]["line1"] == "123 Main St"

        # Verify totals math (shipping under $300 -> 20)
        price = product_id["price"]
        expected_subtotal = round(price * 1, 2)
        assert order["subtotal"] == expected_subtotal, f"Subtotal mismatch: {order['subtotal']} vs {expected_subtotal}"
        # merch_total = subtotal - discount_amount
        merch_total = round(order["subtotal"] - order["discount_amount"], 2)
        if merch_total < 300:
            assert order["shipping_fee"] == 20.0, f"Shipping fee should be 20 under $300 threshold, got {order['shipping_fee']}"
        else:
            assert order["shipping_fee"] == 0.0
        expected_total = round(merch_total + order["shipping_fee"], 2)
        assert order["total"] == expected_total, f"Total mismatch: {order['total']} vs {expected_total}"

        # Verify persistence via GET
        get_r = requests.get(f"{API}/orders/{order['id']}", headers=BUYER_HEADERS, timeout=15)
        assert get_r.status_code == 200
        fetched = get_r.json()
        assert fetched["shipping_address"]["postal_code"] == "M5V 2T6"
        assert fetched["id"] == order["id"]


class TestReadSideAddress:
    """Seeded SP-TRACK1 order should have its shipping_address readable."""

    def test_seeded_order_has_shipping_address(self):
        r = requests.get(f"{API}/orders/test-track-order-001", headers=BUYER_HEADERS, timeout=10)
        assert r.status_code == 200, r.text
        order = r.json()
        # shipping_address may be null for legacy orders; if present must contain city
        if order.get("shipping_address"):
            assert order["shipping_address"].get("city") == "Toronto"
            assert order["shipping_address"].get("province") == "Ontario"
            assert order["shipping_address"].get("postal_code") == "M5V 2T6"
