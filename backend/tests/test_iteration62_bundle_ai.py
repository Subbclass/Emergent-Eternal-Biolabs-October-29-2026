"""Iteration 62 — AI Stack Kit endpoint (POST /api/admin/bundles/generate) guard rails. The real generation
   (Gemini image + GPT blurb, ~12s, spends credits) was smoke-tested manually; these cover auth + validation only."""
from __future__ import annotations

import re

import requests

with open("/app/frontend/.env") as fh:
    _m = re.search(r"REACT_APP_BACKEND_URL=(\S+)", fh.read())
API = f"{_m.group(1).rstrip('/')}/api"
ADMIN_H = {"Authorization": "Bearer general_test_session_token_001"}
BUYER_H = {"Authorization": "Bearer buyer_test_session_token_001"}
BODY = {"name": "Test Stack", "components": [{"product_id": "nope", "quantity": 1}]}


def test_requires_admin() -> None:
    assert requests.post(f"{API}/admin/bundles/generate", json=BODY, timeout=15).status_code == 401
    assert requests.post(f"{API}/admin/bundles/generate", json=BODY, headers=BUYER_H, timeout=15).status_code == 403


def test_name_and_components_required() -> None:
    r = requests.post(f"{API}/admin/bundles/generate", json={"name": "  ", "components": BODY["components"]}, headers=ADMIN_H, timeout=15)
    assert r.status_code == 400 and "name" in r.json()["detail"].lower()
    r = requests.post(f"{API}/admin/bundles/generate", json={"name": "X", "components": []}, headers=ADMIN_H, timeout=15)
    assert r.status_code == 400


def test_unknown_products_rejected_before_any_generation() -> None:
    r = requests.post(f"{API}/admin/bundles/generate", json=BODY, headers=ADMIN_H, timeout=15)
    assert r.status_code == 400
    assert r.json()["detail"] == "None of the selected products were found"


def test_bulk_status_is_admin_only_and_reports_missing_count() -> None:
    assert requests.get(f"{API}/admin/bundles/generate-missing", timeout=15).status_code == 401
    assert requests.get(f"{API}/admin/bundles/generate-missing", headers=BUYER_H, timeout=15).status_code == 403
    s = requests.get(f"{API}/admin/bundles/generate-missing", headers=ADMIN_H, timeout=15).json()
    assert {"running", "total", "done", "results", "missing"} <= set(s)
    assert isinstance(s["results"], list) and s["missing"] >= 0


def test_bulk_start_with_nothing_missing_is_a_noop() -> None:
    """Preview bundles all have images, so the job must finish immediately without spending any credits."""
    s = requests.get(f"{API}/admin/bundles/generate-missing", headers=ADMIN_H, timeout=15).json()
    if s["missing"] or s["running"]:
        return
    r = requests.post(f"{API}/admin/bundles/generate-missing", headers=ADMIN_H, timeout=15)
    assert r.status_code == 200
    assert not r.json()["running"] and r.json()["total"] == 0
    assert requests.post(f"{API}/admin/bundles/generate-missing", headers=BUYER_H, timeout=15).status_code == 403
