"""Independent functional verification (curl-style) for iteration 40.
Covers coupon refactor, stackable/non-stackable rules, affiliate coupon creation,
research_ack guard, package_protection fee, admin points adjustment.

Runs against the live preview backend; avoids `pytest` (a background suite is running).
Handles 429 order cooldown with adaptive sleep. Cleans up created coupons/orders.
"""
import os, sys, time, json, uuid, requests

BASE = os.environ.get("REACT_APP_BACKEND_URL", "https://admin-insights-22.preview.emergentagent.com").rstrip("/")
API = f"{BASE}/api"
ADMIN = {"Authorization": "Bearer general_test_session_token_001"}
BUYER = {"Authorization": "Bearer buyer_test_session_token_001"}
PID = "8eb1ae6b-9519-4c1a-bc23-40ce14b2b10b"  # Retatrutide $100

results = []
def rec(name, ok, detail=""):
    results.append((name, ok, detail))
    print(f"[{'PASS' if ok else 'FAIL'}] {name} {('- '+detail) if detail else ''}")

def _order_body(items, coupons=None, protection=False, ack=True, extra=None):
    b = {
        "items": items,
        "shipping_address": {"name": "T Buyer", "line1": "1 Main", "city": "Ottawa",
                             "province": "ON", "postal_code": "K1A 0B1", "country": "Canada",
                             "phone": "6135551234"},
        "coupon_codes": coupons or [],
        "package_protection": protection,
        "research_ack": ack,
        "payment_method": "etransfer",
        "elapsed_ms": 9000,
        "company": "",
    }
    if extra: b.update(extra)
    return b

def post_order(body, auth=BUYER, max_wait=180):
    """POST /api/orders with adaptive 429 cooldown handling."""
    deadline = time.time() + max_wait
    while True:
        r = requests.post(f"{API}/orders", json=body, headers=auth, timeout=30)
        if r.status_code != 429:
            return r
        if time.time() > deadline:
            return r
        # parse "wait Xs" from detail
        try:
            det = r.json().get("detail", "")
        except Exception:
            det = ""
        wait = 6
        import re
        m = re.search(r"wait\s+(\d+)s", det)
        if m:
            wait = int(m.group(1)) + 2
        else:
            wait = 32
        print(f"    429 cooldown: sleeping {wait}s ({det})")
        time.sleep(wait)

created_coupon_ids = []
created_order_ids = []

def make_coupon(payload):
    r = requests.post(f"{API}/admin/coupons", json=payload, headers=ADMIN, timeout=15)
    if r.status_code == 200:
        created_coupon_ids.append(r.json()["id"])
    return r

# ---------- 1. Coupon validation basic + refactor sanity ----------
code_valid = f"TESTV{uuid.uuid4().hex[:6].upper()}"
r = make_coupon({"code": code_valid, "discount_type": "percent", "discount_value": 10,
                 "stackable": False, "is_affiliate": False, "commission_type": "percent",
                 "commission_value": 0})
rec("Create valid 10% coupon", r.status_code == 200, f"{r.status_code} {r.text[:120]}")

# Invalid discount_type
r = make_coupon({"code": f"BAD{uuid.uuid4().hex[:4].upper()}", "discount_type": "weird",
                 "discount_value": 5})
rec("Reject bad discount_type", r.status_code == 400, f"{r.status_code} {r.text[:120]}")

# Zero discount value
r = make_coupon({"code": f"BAD{uuid.uuid4().hex[:4].upper()}", "discount_type": "percent",
                 "discount_value": 0})
rec("Reject discount_value<=0", r.status_code == 400, f"{r.status_code} {r.text[:120]}")

# Percent over 100
r = make_coupon({"code": f"BAD{uuid.uuid4().hex[:4].upper()}", "discount_type": "percent",
                 "discount_value": 150})
rec("Reject percent > 100", r.status_code == 400, f"{r.status_code} {r.text[:120]}")

# Expired past date
r = make_coupon({"code": f"BAD{uuid.uuid4().hex[:4].upper()}", "discount_type": "percent",
                 "discount_value": 10, "expires_at": "2000-01-01T00:00:00Z"})
rec("Reject past expiry", r.status_code == 400, f"{r.status_code} {r.text[:120]}")

# Coupon validation endpoint
r = requests.post(f"{API}/coupons/validate", json={"code": code_valid}, headers=BUYER, timeout=15)
rec("Validate valid coupon", r.status_code == 200 and r.json().get("valid"), f"{r.status_code} {r.text[:120]}")

r = requests.post(f"{API}/coupons/validate", json={"code": "NOPE_" + uuid.uuid4().hex[:6]}, headers=BUYER, timeout=15)
rec("Reject non-existent coupon on validate", r.status_code >= 400, f"{r.status_code}")

# ---------- 2. Stackable coupons ----------
code_stack1 = f"STK1{uuid.uuid4().hex[:4].upper()}"
code_stack2 = f"STK2{uuid.uuid4().hex[:4].upper()}"
code_non2 = f"NSK{uuid.uuid4().hex[:4].upper()}"
r = make_coupon({"code": code_stack1, "discount_type": "percent", "discount_value": 5,
                 "stackable": True})
rec("Create stackable #1 (5%)", r.status_code == 200)
r = make_coupon({"code": code_stack2, "discount_type": "fixed", "discount_value": 3,
                 "stackable": True})
rec("Create stackable #2 ($3 fixed)", r.status_code == 200)
r = make_coupon({"code": code_non2, "discount_type": "percent", "discount_value": 20,
                 "stackable": False})
rec("Create non-stackable #2 (20%)", r.status_code == 200)

# ---------- 3. Affiliate coupon creation ----------
code_aff = f"AFF{uuid.uuid4().hex[:4].upper()}"
r = make_coupon({"code": code_aff, "discount_type": "percent", "discount_value": 10,
                 "is_affiliate": True, "affiliate_name": "TestAff",
                 "commission_type": "percent", "commission_value": 15})
rec("Affiliate coupon percent commission", r.status_code == 200, f"{r.status_code} {r.text[:120]}")

code_aff_pts = f"AFP{uuid.uuid4().hex[:4].upper()}"
r = make_coupon({"code": code_aff_pts, "discount_type": "percent", "discount_value": 10,
                 "is_affiliate": True, "affiliate_name": "TestAff2",
                 "commission_type": "points_per_dollar", "commission_value": 5})
rec("Affiliate coupon points_per_dollar", r.status_code == 200, f"{r.status_code} {r.text[:120]}")

r = requests.post(f"{API}/admin/coupons", headers=ADMIN, timeout=15,
                  json={"code": f"AFX{uuid.uuid4().hex[:4].upper()}", "discount_type": "percent",
                        "discount_value": 10, "is_affiliate": True, "affiliate_name": "X",
                        "commission_type": "banana", "commission_value": 5})
rec("Affiliate reject invalid commission_type", r.status_code == 400, f"{r.status_code} {r.text[:120]}")

# ---------- 4. Checkout guardrails: research_ack ----------
body = _order_body([{"product_id": PID, "quantity": 1}], ack=False)
r = post_order(body)
ok = r.status_code == 400 and "research" in (r.text or "").lower()
rec("Reject order without research_ack", ok, f"{r.status_code} {r.text[:160]}")

# ---------- 5. Successful order + coupon applied + package_protection ----------
# Use protection=True & valid 10% coupon.  Product $100 x 2 = 200 subtotal.
body = _order_body([{"product_id": PID, "quantity": 2}], coupons=[code_valid],
                   protection=True, ack=True)
r = post_order(body)
if r.status_code == 200:
    d = r.json()
    created_order_ids.append(d["id"])
    subtotal = d["subtotal"]
    coupon_disc = d["coupon_discount"]
    shipping = d["shipping_fee"]
    pp = d["package_protection"]
    # after 10% off $200 = $180, +shipping (0 since >=300? no 180<300 so shipping=20). protection_base = 200 (after_coupon 180-rewards0+ship20)
    expected_pp = round((180 + shipping) * 0.02, 2)
    ok = abs(pp - expected_pp) < 0.02 and abs(coupon_disc - 20.0) < 0.02 and d.get("research_ack") is True
    rec("Order success: 10% coupon + 2% protection + research_ack",
        ok, f"total={d['total']} sub={subtotal} coupon={coupon_disc} pp={pp} exp_pp={expected_pp} ship={shipping} ack={d.get('research_ack')}")
else:
    rec("Order success: 10% coupon + 2% protection", False, f"{r.status_code} {r.text[:200]}")

# ---------- 6. Non-stackable + stackable combined ----------
body = _order_body([{"product_id": PID, "quantity": 2}],
                   coupons=[code_valid, code_stack1, code_stack2], protection=False, ack=True)
r = post_order(body)
if r.status_code == 200:
    d = r.json()
    created_order_ids.append(d["id"])
    codes = [c["code"] for c in d.get("coupons_applied", [])]
    ok = code_valid in codes and code_stack1 in codes and code_stack2 in codes
    rec("Stack 1 non-stackable + 2 stackable coupons", ok, f"codes={codes} total={d['total']} pp={d['package_protection']}")
    ok_pp = d["package_protection"] == 0.0
    rec("package_protection=false yields 0 fee", ok_pp, f"pp={d['package_protection']}")
else:
    rec("Stack 1 non-stackable + 2 stackable coupons", False, f"{r.status_code} {r.text[:200]}")

# ---------- 7. Two non-stackable coupons rejected ----------
body = _order_body([{"product_id": PID, "quantity": 1}], coupons=[code_valid, code_non2], ack=True)
r = post_order(body)
ok = r.status_code == 400 and "combined" in (r.text or "").lower()
rec("Reject 2 non-stackable coupons on one order", ok, f"{r.status_code} {r.text[:160]}")

# ---------- 8. Invalid / expired coupon rejected at checkout ----------
body = _order_body([{"product_id": PID, "quantity": 1}], coupons=["NOSUCH" + uuid.uuid4().hex[:4].upper()], ack=True)
r = post_order(body)
rec("Reject unknown coupon at checkout", r.status_code == 400, f"{r.status_code} {r.text[:160]}")

# ---------- 9. Admin points adjustments ----------
r = requests.get(f"{API}/admin/users", headers=ADMIN, timeout=15)
# get current buyer points
r = requests.put(f"{API}/admin/users/test-buyer-001/points",
                 json={"amount": 50, "reason": "test grant"}, headers=ADMIN, timeout=15)
before = None
if r.status_code == 200:
    before = r.json()["points"]
rec("Admin grant +50 points", r.status_code == 200, f"{r.status_code} {r.text[:160]}")

r = requests.put(f"{API}/admin/users/test-buyer-001/points",
                 json={"amount": -20, "reason": "test deduct"}, headers=ADMIN, timeout=15)
ok = r.status_code == 200 and (before is None or r.json()["points"] == before - 20)
rec("Admin deduct -20 points", ok, f"{r.status_code} {r.text[:160]}")

r = requests.put(f"{API}/admin/users/test-buyer-001/points",
                 json={"amount": 0}, headers=ADMIN, timeout=15)
rec("Reject 0-amount points adjust", r.status_code == 400, f"{r.status_code} {r.text[:160]}")

r = requests.put(f"{API}/admin/users/test-buyer-001/points",
                 json={"amount": 10}, headers=BUYER, timeout=15)
rec("Non-admin blocked on points adjust", r.status_code in (401, 403), f"{r.status_code} {r.text[:160]}")

# Deduction floors at zero: deduct a huge amount
r = requests.put(f"{API}/admin/users/test-buyer-001/points",
                 json={"amount": -999999}, headers=ADMIN, timeout=15)
ok = r.status_code == 200 and r.json()["points"] == 0
rec("Deduction floors at zero", ok, f"{r.status_code} {r.text[:160]}")

# Restore some points for future tests
requests.put(f"{API}/admin/users/test-buyer-001/points",
             json={"amount": 500, "reason": "restore"}, headers=ADMIN, timeout=15)

# ---------- Cleanup ----------
print("\nCleanup...")
for oid in created_order_ids:
    rr = requests.delete(f"{API}/admin/orders/{oid}", headers=ADMIN, timeout=15)
    print(f"  del order {oid}: {rr.status_code}")
for cid in created_coupon_ids:
    rr = requests.delete(f"{API}/admin/coupons/{cid}", headers=ADMIN, timeout=15)
    print(f"  del coupon {cid}: {rr.status_code}")

# ---------- Summary ----------
passed = sum(1 for _, ok, _ in results if ok)
total = len(results)
print(f"\n===== {passed}/{total} passed =====")
for n, ok, d in results:
    if not ok:
        print(f"  FAIL: {n} :: {d}")
sys.exit(0 if passed == total else 1)
