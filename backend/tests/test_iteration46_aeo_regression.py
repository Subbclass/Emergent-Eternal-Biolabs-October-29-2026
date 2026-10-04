"""Deep AEO regression - iteration 46.
Iterate over ALL guides, products, studies; validate JSON-LD; test 404s.
"""
import os
import re
import json
import html
import pytest
import requests
from xml.etree import ElementTree as ET

BASE = os.environ.get("REACT_APP_BACKEND_URL", "https://checkout-fix-50.preview.emergentagent.com").rstrip("/")

JSONLD_RE = re.compile(
    r'<script[^>]*type=["\']application/ld\+json["\'][^>]*>(.*?)</script>',
    re.DOTALL | re.IGNORECASE,
)


def _extract_jsonld_blocks(html_text):
    return [m.group(1).strip() for m in JSONLD_RE.finditer(html_text)]


def _assert_jsonld_valid(html_text, min_blocks=1, context=""):
    blocks = _extract_jsonld_blocks(html_text)
    assert len(blocks) >= min_blocks, f"[{context}] expected >= {min_blocks} JSON-LD blocks, got {len(blocks)}"
    parsed = []
    for i, b in enumerate(blocks):
        try:
            parsed.append(json.loads(b))
        except json.JSONDecodeError as e:
            raise AssertionError(f"[{context}] JSON-LD block {i} invalid: {e}\n---\n{b[:500]}")
    return parsed


def _iter_types(block):
    """Yield @type values from a JSON-LD block, including @graph entries."""
    def walk(x):
        if isinstance(x, list):
            for i in x:
                yield from walk(i)
        elif isinstance(x, dict):
            t = x.get("@type")
            if t:
                if isinstance(t, list):
                    for tt in t:
                        yield tt, x
                else:
                    yield t, x
            if "@graph" in x:
                yield from walk(x["@graph"])
    yield from walk(block)




@pytest.fixture(scope="module")
def published_guide_slugs():
    r = requests.get(f"{BASE}/api/guides", timeout=30)
    assert r.status_code == 200, f"/api/guides -> {r.status_code}"
    data = r.json()
    items = data if isinstance(data, list) else data.get("items", data.get("guides", []))
    slugs = [g.get("slug") for g in items if g.get("slug")]
    assert slugs, "No published guides found"
    return slugs


def test_api_guides_json(published_guide_slugs):
    assert len(published_guide_slugs) >= 1


def test_all_guide_pages_render(published_guide_slugs):
    failed = []
    for slug in published_guide_slugs:
        url = f"{BASE}/api/g/{slug}"
        r = requests.get(url, timeout=30)
        if r.status_code != 200:
            failed.append((slug, r.status_code))
            continue
        text = r.text
        if "{studies_section}" in text or "{related_section}" in text or "{extras}" in text:
            failed.append((slug, "unformatted placeholder in output"))
            continue
        # Required sections
        required = ["<h1", 'class="qa"', "What it is being researched for", "How it is thought to work",
                    "Where the evidence stands", "FAQ", "Glossary", "References",
                    "<ol class=\"refs\"", "research use only", "cite"]
        missing = [s for s in required if s not in text]
        if missing:
            failed.append((slug, f"missing: {missing}"))
            continue
        # Canonical + alternate
        if f'rel="canonical"' not in text or f"/api/g/{slug}" not in text:
            failed.append((slug, "canonical missing"))
            continue
        if f"/guides/{slug}" not in text:
            failed.append((slug, "alternate /guides link missing"))
            continue
        # JSON-LD: expect >=2 blocks parseable
        try:
            _assert_jsonld_valid(text, min_blocks=2, context=f"guide:{slug}")
        except AssertionError as e:
            failed.append((slug, str(e)[:200]))
            continue
        # Cache-Control
        if "cache-control" not in {k.lower() for k in r.headers.keys()}:
            failed.append((slug, "no cache-control header"))
    assert not failed, f"Guide failures: {failed}"


def test_guide_unknown_slug_404():
    r = requests.get(f"{BASE}/api/g/this-slug-does-not-exist-xyz-123", timeout=30)
    assert r.status_code == 404


# ---------- About ----------

def test_g_about():
    r = requests.get(f"{BASE}/api/g/about", timeout=30)
    assert r.status_code == 200
    text = r.text
    assert "<h1" in text
    _assert_jsonld_valid(text, min_blocks=1, context="about")


# ---------- Products ----------

@pytest.fixture(scope="module")
def product_ids():
    r = requests.get(f"{BASE}/api/products", timeout=30)
    assert r.status_code == 200
    data = r.json()
    items = data if isinstance(data, list) else data.get("items", data.get("products", []))
    ids = [p.get("id") or p.get("_id") or p.get("product_id") for p in items]
    ids = [i for i in ids if i]
    assert ids, "no product ids"
    return ids


def test_all_product_pages(product_ids):
    failed = []
    for pid in product_ids:
        r = requests.get(f"{BASE}/api/g/product/{pid}", timeout=30)
        if r.status_code != 200:
            failed.append((pid, r.status_code))
            continue
        text = r.text
        try:
            blocks = _assert_jsonld_valid(text, min_blocks=1, context=f"product:{pid}")
        except AssertionError as e:
            failed.append((pid, str(e)[:200]))
            continue
        # Expect a Product schema with offers (may be nested in @graph)
        found_product = False
        for b in blocks:
            for t, obj in _iter_types(b):
                if t == "Product":
                    found_product = True
                    offers = obj.get("offers")
                    if offers:
                        off = offers[0] if isinstance(offers, list) else offers
                        cur = off.get("priceCurrency")
                        if cur and cur != "CAD":
                            failed.append((pid, f"wrong currency {cur}"))
        if not found_product:
            failed.append((pid, "no Product JSON-LD"))
    assert not failed, f"Product failures: {failed}"


def test_product_unknown_404():
    r = requests.get(f"{BASE}/api/g/product/nonexistent-xyz-999", timeout=30)
    assert r.status_code == 404


# ---------- Studies / Bulletin ----------

@pytest.fixture(scope="module")
def study_ids():
    r = requests.get(f"{BASE}/api/bulletin", timeout=30)
    assert r.status_code == 200
    data = r.json()
    items = data if isinstance(data, list) else data.get("items", data.get("posts", []))
    ids = [s.get("id") or s.get("_id") for s in items]
    return [i for i in ids if i]


def test_bulletin_list_page():
    r = requests.get(f"{BASE}/api/g/bulletin", timeout=30)
    assert r.status_code == 200
    # Should contain study links
    assert "/api/g/study/" in r.text or "study" in r.text.lower()


def test_all_study_pages(study_ids):
    if not study_ids:
        pytest.skip("No bulletin studies published")
    failed = []
    for sid in study_ids:
        r = requests.get(f"{BASE}/api/g/study/{sid}", timeout=30)
        if r.status_code != 200:
            failed.append((sid, r.status_code))
            continue
        try:
            blocks = _assert_jsonld_valid(r.text, min_blocks=1, context=f"study:{sid}")
        except AssertionError as e:
            failed.append((sid, str(e)[:200]))
            continue
        found = False
        for b in blocks:
            for t, _ in _iter_types(b):
                if t in ("ScholarlyArticle", "Article"):
                    found = True
        if not found:
            failed.append((sid, "no ScholarlyArticle schema"))
    assert not failed, f"Study failures: {failed}"


def test_study_unknown_404():
    r = requests.get(f"{BASE}/api/g/study/nonexistent-study-xyz-999", timeout=30)
    assert r.status_code == 404


# ---------- Lab Results ----------

def test_lab_results():
    r = requests.get(f"{BASE}/api/g/lab-results", timeout=30)
    assert r.status_code == 200
    assert "<table" in r.text.lower()
    _assert_jsonld_valid(r.text, min_blocks=1, context="lab-results")


# ---------- Store FAQ ----------

def test_store_faq():
    r = requests.get(f"{BASE}/api/g/store-faq", timeout=30)
    assert r.status_code == 200
    blocks = _assert_jsonld_valid(r.text, min_blocks=1, context="store-faq")
    found = False
    for b in blocks:
        for t, _ in _iter_types(b):
            if t == "FAQPage":
                found = True
    assert found, "FAQPage schema not found in store-faq"


# ---------- llms.txt ----------

def test_llms_api():
    r = requests.get(f"{BASE}/api/llms.txt", timeout=30)
    assert r.status_code == 200
    assert len(r.text) > 100


def test_llms_static():
    r = requests.get(f"{BASE}/llms.txt", timeout=30)
    assert r.status_code == 200


def test_llms_full():
    r = requests.get(f"{BASE}/api/llms-full.txt", timeout=60)
    assert r.status_code == 200
    assert len(r.text) > 500


# ---------- Sitemap ----------

def test_sitemap():
    r = requests.get(f"{BASE}/api/sitemap.xml", timeout=30)
    assert r.status_code == 200
    # parse XML
    try:
        root = ET.fromstring(r.text)
    except ET.ParseError as e:
        raise AssertionError(f"sitemap invalid XML: {e}")
    text = r.text
    assert "/api/g/" in text, "sitemap missing /api/g/ URLs"


# ---------- robots.txt ----------

def test_robots():
    r = requests.get(f"{BASE}/robots.txt", timeout=30)
    assert r.status_code == 200
    t = r.text
    for allowed_bot in ["GPTBot", "OAI-SearchBot", "ChatGPT-User"]:
        assert allowed_bot in t, f"{allowed_bot} not in robots"
    for path in ["/admin", "/checkout", "/cart", "/my-orders", "/order/", "/login"]:
        assert path in t, f"disallow {path} missing"


# ---------- SPA sanity ----------

def test_spa_sanity():
    for path in ["/api/guides", "/api/bulletin", "/api/products"]:
        r = requests.get(f"{BASE}{path}", timeout=30)
        assert r.status_code == 200, f"{path} -> {r.status_code}"
