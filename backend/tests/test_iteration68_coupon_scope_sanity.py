# Iteration 68 sanity: coupon scope/points validate payload, scope validation, product PUT keeps CoA fields
import os
import re

import pymongo
import pytest
import requests

with open("/app/frontend/.env") as fh:
    _m = re.search(r"REACT_APP_BACKEND_URL=(\S+)", fh.read())
API = f"{_m.group(1).rstrip('/')}/api"
ADMIN_H = {"Authorization": "Bearer general_test_session_token_001"}
BUYER_H = {"Authorization": "Bearer buyer_test_session_token_001"}


@pytest.fixture(scope="module")
def db():
    return pymongo.MongoClient(os.environ["MONGO_URL"])[os.environ["DB_NAME"]]


# Coupon scope: validate exposes terms for an existing QASCOPE10 (created via UI)
def test_validate_qascope10(db):
    c = db.coupons.find_one({"code": "QASCOPE10"})
    if not c:
        pytest.skip("QASCOPE10 not present")
    v = requests.post(f"{API}/coupons/validate", headers=BUYER_H, json={"code": "QASCOPE10"}, timeout=15).json()
    assert v["valid"] is True
    assert v["allow_points"] is False
    assert v["excluded_product_ids"] == c["excluded_product_ids"] and len(v["excluded_product_ids"]) == 1
    assert v["applies_to_bundles"] is True


# Coupon scope: unknown product id rejected
def test_ghost_product_rejected():
    r = requests.post(f"{API}/admin/coupons", headers=ADMIN_H, json={"code": "TEST_GHOST1", "discount_type": "percent", "discount_value": 5, "excluded_product_ids": ["ghost"]}, timeout=15)
    assert r.status_code == 400 and "no longer exists" in r.text


# Coupon scope: everything off + no bundles rejected (create)
def test_apply_to_nothing_rejected(db):
    every = [p["id"] for p in db.products.find({}, {"id": 1})]
    r = requests.post(f"{API}/admin/coupons", headers=ADMIN_H, json={"code": "TESTNOTHING1", "discount_type": "percent", "discount_value": 5, "excluded_product_ids": every, "applies_to_bundles": False}, timeout=15)
    if r.status_code == 200:
        db.coupons.delete_one({"id": r.json()["id"]})
    assert r.status_code == 400, r.text


# Coupon scope: everything off + no bundles rejected (update)
def test_apply_to_nothing_rejected_on_update(db):
    r = requests.post(f"{API}/admin/coupons", headers=ADMIN_H, json={"code": "TESTUPD1", "discount_type": "percent", "discount_value": 5}, timeout=15)
    assert r.status_code == 200, r.text
    cid = r.json()["id"]
    try:
        every = [p["id"] for p in db.products.find({}, {"id": 1})]
        u = requests.put(f"{API}/admin/coupons/{cid}", headers=ADMIN_H, json={"discount_type": "percent", "discount_value": 5, "excluded_product_ids": every, "applies_to_bundles": False}, timeout=15)
        assert u.status_code == 400, u.text
    finally:
        db.coupons.delete_one({"id": cid})


# Products: PUT without CoA fields leaves CoA intact
def test_product_put_keeps_coa(db):
    pid = "8eb1ae6b-9519-4c1a-bc23-40ce14b2b10b"
    before = db.products.find_one({"id": pid}, {"_id": 0})
    if not before or not before.get("lab_result_url"):
        pytest.skip("product with CoA missing")
    body = {k: before[k] for k in ("name", "category", "dosage", "price", "description") if k in before}
    body["price"] = before["price"] + 1
    body.update({k: before[k] for k in ("stock", "image_url", "long_description", "featured") if k in before})
    try:
        r = requests.put(f"{API}/admin/products/{pid}", headers=ADMIN_H, json=body, timeout=20)
        assert r.status_code == 200, r.text
        after = db.products.find_one({"id": pid}, {"_id": 0})
        assert after["price"] == before["price"] + 1
        for k in ("lab_result_url", "purity", "lot_number"):
            assert after.get(k) == before.get(k), k
    finally:
        db.products.update_one({"id": pid}, {"$set": {"price": before["price"]}})
