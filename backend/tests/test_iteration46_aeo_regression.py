"""Deep AEO regression (iteration 46): every published guide/product/study plain page renders, JSON-LD parses, 404s, indexes."""
import json
import os
import re
from collections.abc import Callable, Iterator
from xml.etree import ElementTree as ET

import pytest
import requests
from dotenv import load_dotenv

load_dotenv("/app/frontend/.env")

BASE = os.environ["REACT_APP_BACKEND_URL"].rstrip("/")
JSONLD_RE = re.compile(r'<script[^>]*type=["\']application/ld\+json["\'][^>]*>(.*?)</script>', re.DOTALL | re.IGNORECASE)
PLACEHOLDERS = ("{studies_section}", "{related_section}", "{extras}", "{shop}")
GUIDE_SECTIONS = ("<h1", 'class="qa"', "What it is being researched for", "How it is thought to work", "Where the evidence stands",
                  "FAQ", "Glossary", "References", '<ol class="refs"', "research use only", "cite")
ALLOWED_BOTS = ("GPTBot", "OAI-SearchBot", "ChatGPT-User")
DISALLOWED_PATHS = ("/admin", "/checkout", "/cart", "/my-orders", "/order/", "/login")

Problems = list[str]


def _get(path: str, timeout: int = 30) -> requests.Response:
    return requests.get(f"{BASE}{path}", timeout=timeout)


def _items(path: str, *keys: str) -> list[dict]:
    r = _get(path)
    assert r.status_code == 200, f"{path} -> {r.status_code}"
    data = r.json()
    if isinstance(data, list):
        return data
    return next((data[k] for k in keys if k in data), [])


def _parse_jsonld(text: str) -> tuple[list[dict], Problems]:
    blocks, problems = [], []
    for i, raw in enumerate(JSONLD_RE.findall(text)):
        try:
            blocks.append(json.loads(raw.strip()))
        except json.JSONDecodeError as e:
            problems.append(f"JSON-LD block {i} invalid: {e}")
    return blocks, problems


def _jsonld(text: str, min_blocks: int = 1) -> list[dict]:
    blocks, problems = _parse_jsonld(text)
    assert not problems, problems
    assert len(blocks) >= min_blocks, f"expected >= {min_blocks} JSON-LD blocks, got {len(blocks)}"
    return blocks


def _nodes(x: object) -> Iterator[dict]:
    if isinstance(x, list):
        for item in x:
            yield from _nodes(item)
    elif isinstance(x, dict):
        yield x
        yield from _nodes(x.get("@graph", []))


def _types(blocks: list[dict]) -> set[str]:
    found: set[str] = set()
    for node in _nodes(blocks):
        t = node.get("@type")
        found.update(t if isinstance(t, list) else [t] if t else [])
    return found


def _offer(product: dict) -> dict:
    offers = product.get("offers") or {}
    return offers[0] if isinstance(offers, list) else offers


def _sweep(ids: list[str], check: Callable[[str], Problems]) -> dict[str, Problems]:
    return {i: p for i in ids if (p := check(i))}


def _guide_text_problems(text: str, slug: str) -> Problems:
    needles = {"canonical": 'rel="canonical"', "plain url": f"/api/g/{slug}", "alternate": f"/guides/{slug}"}
    problems = [f"missing section {s!r}" for s in GUIDE_SECTIONS if s not in text]
    problems += [f"leaked placeholder {p}" for p in PLACEHOLDERS if p in text]
    return problems + [f"missing {name}" for name, needle in needles.items() if needle not in text]


def _guide_problems(slug: str) -> Problems:
    r = _get(f"/api/g/{slug}")
    if r.status_code != 200:
        return [f"status {r.status_code}"]
    problems = _guide_text_problems(r.text, slug)
    if "cache-control" not in r.headers:
        problems.append("no cache-control header")
    blocks, ld_problems = _parse_jsonld(r.text)
    if len(blocks) < 2:
        ld_problems.append(f"expected >= 2 JSON-LD blocks, got {len(blocks)}")
    return problems + ld_problems


def _product_problems(pid: str) -> Problems:
    r = _get(f"/api/g/product/{pid}")
    if r.status_code != 200:
        return [f"status {r.status_code}"]
    blocks, problems = _parse_jsonld(r.text)
    products = [n for n in _nodes(blocks) if n.get("@type") == "Product"]
    if not products:
        return problems + ["no Product JSON-LD"]
    currencies = {_offer(p).get("priceCurrency") for p in products} - {None, "CAD"}
    return problems + [f"wrong currency {c}" for c in sorted(currencies)]


def _study_problems(sid: str) -> Problems:
    r = _get(f"/api/g/study/{sid}")
    if r.status_code != 200:
        return [f"status {r.status_code}"]
    blocks, problems = _parse_jsonld(r.text)
    if not _types(blocks) & {"ScholarlyArticle", "Article"}:
        problems.append("no ScholarlyArticle schema")
    return problems


@pytest.fixture(scope="module")
def published_guide_slugs() -> list[str]:
    slugs = [g["slug"] for g in _items("/api/guides", "items", "guides") if g.get("slug")]
    assert slugs, "No published guides found"
    return slugs


@pytest.fixture(scope="module")
def product_ids() -> list[str]:
    ids = [p.get("id") or p.get("product_id") for p in _items("/api/products", "items", "products")]
    assert any(ids), "no product ids"
    return [i for i in ids if i]


@pytest.fixture(scope="module")
def study_ids() -> list[str]:
    return [s["id"] for s in _items("/api/bulletin", "items", "posts") if s.get("id")]


# ---------- Guides ----------

def test_api_guides_json(published_guide_slugs: list[str]) -> None:
    assert len(published_guide_slugs) >= 1


def test_all_guide_pages_render(published_guide_slugs: list[str]) -> None:
    assert not _sweep(published_guide_slugs, _guide_problems)


def test_guide_unknown_slug_404() -> None:
    assert _get("/api/g/this-slug-does-not-exist-xyz-123").status_code == 404


# ---------- About ----------

def test_g_about() -> None:
    r = _get("/api/g/about")
    assert r.status_code == 200
    assert "<h1" in r.text
    _jsonld(r.text)


# ---------- Products ----------

def test_all_product_pages(product_ids: list[str]) -> None:
    assert not _sweep(product_ids, _product_problems)


def test_product_unknown_404() -> None:
    assert _get("/api/g/product/nonexistent-xyz-999").status_code == 404


# ---------- Studies / Bulletin ----------

def test_bulletin_list_page() -> None:
    r = _get("/api/g/bulletin")
    assert r.status_code == 200
    assert "/api/g/study/" in r.text or "study" in r.text.lower()


def test_all_study_pages(study_ids: list[str]) -> None:
    if not study_ids:
        pytest.skip("No bulletin studies published")
    assert not _sweep(study_ids, _study_problems)


def test_study_unknown_404() -> None:
    assert _get("/api/g/study/nonexistent-study-xyz-999").status_code == 404


# ---------- Lab Results / FAQ ----------

def test_lab_results() -> None:
    r = _get("/api/g/lab-results")
    assert r.status_code == 200
    assert "<table" in r.text.lower()
    _jsonld(r.text)


def test_store_faq() -> None:
    r = _get("/api/g/store-faq")
    assert r.status_code == 200
    assert "FAQPage" in _types(_jsonld(r.text)), "FAQPage schema not found in store-faq"


# ---------- llms.txt ----------

def test_llms_api() -> None:
    r = _get("/api/llms.txt")
    assert r.status_code == 200
    assert len(r.text) > 100


def test_llms_static() -> None:
    assert _get("/llms.txt").status_code == 200


def test_llms_full() -> None:
    r = _get("/api/llms-full.txt", timeout=60)
    assert r.status_code == 200
    assert len(r.text) > 500


# ---------- Sitemap / robots ----------

def test_sitemap() -> None:
    r = _get("/api/sitemap.xml")
    assert r.status_code == 200
    locs = [el.text or "" for el in ET.fromstring(r.text).iter() if el.tag.endswith("loc")]
    assert any("/api/g/" in loc for loc in locs), "sitemap missing /api/g/ URLs"


def test_robots() -> None:
    r = _get("/robots.txt")
    assert r.status_code == 200
    missing = [s for s in ALLOWED_BOTS + DISALLOWED_PATHS if s not in r.text]
    assert not missing, f"robots.txt missing: {missing}"


# ---------- SPA sanity ----------

@pytest.mark.parametrize("path", ["/api/guides", "/api/bulletin", "/api/products"])
def test_spa_sanity(path: str) -> None:
    assert _get(path).status_code == 200, path
