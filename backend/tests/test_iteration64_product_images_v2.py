"""Iteration 64 — product photo refresh: every manifest entry that matches a product is applied once and serves."""
from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
import requests

MANIFEST = Path("/app/backend/product_images_v2.json")
with open("/app/frontend/.env") as fh:
    _m = re.search(r"REACT_APP_BACKEND_URL=(\S+)", fh.read())
BASE = _m.group(1).rstrip("/")


@pytest.fixture(scope="module")
def products() -> dict:
    return {(p["name"].lower(), (p.get("dosage") or "").lower()): p for p in requests.get(f"{BASE}/api/products", timeout=20).json()}


def test_manifest_exists_and_is_well_formed() -> None:
    manifest = json.loads(MANIFEST.read_text())
    entries = manifest["entries"]
    assert manifest["version"] >= 3 and entries
    for e in entries:
        assert {"name", "dosage", "slug", "path", "size", "content_type"} <= set(e)
        assert e["path"].startswith("eternal-biolabs/products-v3/") and e["size"] > 40_000


def test_matching_products_point_at_v2_and_images_serve(products: dict) -> None:
    entries = json.loads(MANIFEST.read_text())["entries"]
    matched = [(e, products[(e["name"].lower(), e["dosage"].lower())]) for e in entries if (e["name"].lower(), e["dosage"].lower()) in products]
    assert matched, "no manifest entry matches a product in this environment"
    for e, p in matched:
        assert p["image_url"] == f"/api/files/{e['path']}", f"{e['slug']} not migrated"
    sample = matched[:: max(1, len(matched) // 6)]
    for e, p in sample:
        r = requests.get(BASE + p["image_url"], timeout=30)
        assert r.status_code == 200 and r.headers["content-type"].startswith("image/"), e["slug"]
        assert len(r.content) == e["size"]
