"""Iteration 48 — shop-by-goal regression.

Verifies the sitemap now surfaces /shop and all seven /shop/{slug} URLs, and
that /api/products contains at least one family per goal category (so the
front-end goal pages are not empty).
"""
from __future__ import annotations

import os
from collections import defaultdict
from typing import Dict, Set

import pytest
import requests

BASE_URL: str = (os.environ.get("REACT_APP_BACKEND_URL") or "").rstrip("/")

GOAL_SLUGS: tuple[str, ...] = (
    "weight-management",
    "repair-recovery",
    "performance-growth",
    "anti-aging-longevity",
    "focus-sleep-energy",
    "libido-vitality",
    "research-supplies",
)

GOAL_TO_CATEGORY: Dict[str, str] = {
    "weight-management": "Weight Loss",
    "repair-recovery": "Recovery & Healing",
    "performance-growth": "Growth Hormone",
    "anti-aging-longevity": "Skin & Anti-Aging",
    "focus-sleep-energy": "Cognitive & Energy",
    "libido-vitality": "Hormone & Libido",
    "research-supplies": "Supplies",
}

EXPECTED_FAMILY_COUNTS: Dict[str, int] = {
    "weight-management": 4,
    "repair-recovery": 5,
    "performance-growth": 5,
    "anti-aging-longevity": 6,
    "focus-sleep-energy": 5,
    "libido-vitality": 3,
    "research-supplies": 1,
}


@pytest.fixture(scope="module")
def sitemap_xml() -> str:
    r = requests.get(f"{BASE_URL}/api/sitemap.xml", timeout=20)
    assert r.status_code == 200, r.text[:200]
    return r.text


@pytest.fixture(scope="module")
def family_counts() -> Dict[str, int]:
    r = requests.get(f"{BASE_URL}/api/products", timeout=20)
    assert r.status_code == 200
    products = r.json()
    families: Dict[str, Set[str]] = defaultdict(set)
    for product in products:
        families[product["category"]].add(product["name"])
    return {goal: len(families.get(cat, set())) for goal, cat in GOAL_TO_CATEGORY.items()}


def test_sitemap_includes_shop_all(sitemap_xml: str) -> None:
    assert "/shop</loc>" in sitemap_xml


@pytest.mark.parametrize("slug", GOAL_SLUGS)
def test_sitemap_includes_goal_url(sitemap_xml: str, slug: str) -> None:
    assert f"/shop/{slug}</loc>" in sitemap_xml, f"missing /shop/{slug} in sitemap"


@pytest.mark.parametrize("slug,expected", list(EXPECTED_FAMILY_COUNTS.items()))
def test_products_families_per_goal(family_counts: Dict[str, int], slug: str, expected: int) -> None:
    actual = family_counts[slug]
    assert actual == expected, f"{slug}: expected {expected} families, got {actual}"


def test_products_endpoint_has_no_mongo_id() -> None:
    r = requests.get(f"{BASE_URL}/api/products", timeout=20)
    assert r.status_code == 200
    for product in r.json()[:5]:
        assert "_id" not in product
