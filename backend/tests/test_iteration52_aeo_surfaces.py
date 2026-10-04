"""Iteration 52: AEO surfaces — plain-HTML about/product/study/lab-results pages, structured data, llms indexes, sitemap."""
import json
import os
import re
import uuid
from datetime import datetime, timezone

import pymongo
import pytest
import requests
from dotenv import load_dotenv

load_dotenv("/app/frontend/.env")
load_dotenv("/app/backend/.env")

API = os.environ["REACT_APP_BACKEND_URL"].rstrip("/") + "/api"
ORIGIN = API[: -len("/api")]
db = pymongo.MongoClient(os.environ["MONGO_URL"])[os.environ["DB_NAME"]]
BOT = {"User-Agent": "Mozilla/5.0 (compatible; GPTBot/1.2; +https://openai.com/gptbot)"}


def _ld(body: str) -> list[dict]:
    """All JSON-LD nodes on a page (flattening @graph) — also proves the blocks parse."""
    nodes = []
    for s in re.findall(r'<script type="application/ld\+json">(.*?)</script>', body, re.S):
        assert "<" not in s  # escaped for the script context
        d = json.loads(s)
        nodes += d.get("@graph", [d])
    return nodes


def _types(body: str) -> list[str]:
    return [n.get("@type") for n in _ld(body)]


def _peptide_product() -> dict:
    return db.products.find_one({"category": {"$not": re.compile("suppl", re.I)}}, {"_id": 0, "id": 1, "name": 1, "dosage": 1, "price": 1})


ABOUT_NEEDLES = ("About Eternal Biolabs", "At a glance", "Catalog", "Frequently asked questions",
                 "Canada only", "Interac e-Transfer", "Cite this page")


def _assert_contains(body: str, needles: tuple[str, ...]) -> None:
    missing = [n for n in needles if n not in body]
    assert not missing, f"missing from page: {missing}"


class TestAboutPage:
    def test_renders_facts_catalog_faq(self) -> None:
        r = requests.get(f"{API}/g/about", headers=BOT)
        assert r.status_code == 200
        assert "text/html" in r.headers["content-type"]
        _assert_contains(r.text, ABOUT_NEEDLES + (f"/api/g/product/{_peptide_product()['id']}",))

    def test_structured_data(self) -> None:
        b = requests.get(f"{API}/g/about").text
        types = _types(b)
        assert {"WebSite", "AboutPage", "ItemList", "FAQPage", "Organization"} <= set(types)
        org = next(n for n in _ld(b) if n.get("@type") == "Organization")
        assert org["name"] == "Eternal Biolabs" and org["@id"].endswith("/#organization")
        assert f'<link rel="canonical" href="{ORIGIN}/api/g/about">' in b


class TestProductPage:
    def test_product_page_content(self) -> None:
        prod = _peptide_product()
        r = requests.get(f"{API}/g/product/{prod['id']}", headers=BOT)
        assert r.status_code == 200
        b = r.text
        assert prod["name"] in b and "CAD" in b and "View in store" in b and f"/product/{prod['id']}" in b
        assert "Frequently asked questions" in b and "laboratory research use only" in b.lower()
        assert f'<link rel="canonical" href="{ORIGIN}/api/g/product/{prod["id"]}">' in b
        assert f"rel='alternate' type='text/html' href='{ORIGIN}/product/{prod['id']}'" in b

    @staticmethod
    def _product_ld() -> tuple[dict, dict, str]:
        prod = _peptide_product()
        b = requests.get(f"{API}/g/product/{prod['id']}").text
        return prod, next(n for n in _ld(b) if n.get("@type") == "Product"), b

    def test_product_offer_schema(self) -> None:
        prod, product, _ = self._product_ld()
        offer = product["offers"]
        assert offer["priceCurrency"] == "CAD"
        assert float(offer["price"]) == float(prod["price"])
        assert offer["availability"].startswith("https://schema.org/")
        assert offer["seller"]["@id"].endswith("/#organization")

    def test_product_identity_schema(self) -> None:
        prod, product, b = self._product_ld()
        assert product["brand"]["@id"].endswith("/#organization")
        assert product["sku"] == prod["id"]
        assert any(p["name"] == "Intended use" for p in product["additionalProperty"])
        assert "BreadcrumbList" in _types(b)

    def test_product_links_guide_and_studies_when_available(self) -> None:
        g = db.guides.find_one({"status": "published"}, {"_id": 0, "peptide": 1, "slug": 1})
        if not g:
            return
        prod = db.products.find_one({"name": g["peptide"]}, {"_id": 0, "id": 1})
        b = requests.get(f"{API}/g/product/{prod['id']}").text
        assert f"/api/g/{g['slug']}" in b and "Research guide" in b
        product = next(n for n in _ld(b) if n.get("@type") == "Product")
        assert product["subjectOf"]["url"].endswith(f"/api/g/{g['slug']}")

    def test_unknown_product_404(self) -> None:
        assert requests.get(f"{API}/g/product/does-not-exist").status_code == 404


class TestStudyPage:
    def test_study_page_and_schema(self) -> None:
        posts = requests.get(f"{API}/bulletin?limit=5").json()
        if not posts:
            return
        s = posts[0]
        r = requests.get(f"{API}/g/study/{s['id']}", headers=BOT)
        assert r.status_code == 200
        b = r.text
        assert s["title"][:40].replace("&", "&amp;") in b and "Plain-language summary" in b and "Cite this page" in b
        types = _types(b)
        assert {"Article", "ScholarlyArticle", "BreadcrumbList", "Organization"} <= set(types)
        if s.get("source_url"):
            assert s["source_url"] in b
        assert f'<link rel="canonical" href="{ORIGIN}/api/g/study/{s["id"]}">' in b

    def test_bulletin_listing_links_to_study_pages(self) -> None:
        posts = requests.get(f"{API}/bulletin?limit=5").json()
        if not posts:
            return
        b = requests.get(f"{API}/g/bulletin").text
        assert f"/api/g/study/{posts[0]['id']}" in b

    def test_unknown_or_unpublished_study_404(self) -> None:
        assert requests.get(f"{API}/g/study/nope").status_code == 404
        draft = db.bulletin_posts.find_one({"status": {"$ne": "published"}}, {"_id": 0, "id": 1})
        if draft:
            assert requests.get(f"{API}/g/study/{draft['id']}").status_code == 404


class TestLabResultsPage:
    def test_table_and_schema(self) -> None:
        r = requests.get(f"{API}/g/lab-results", headers=BOT)
        assert r.status_code == 200
        b = r.text
        assert "Certificates of analysis" in b and "<table>" in b and 'class="scroll"' in b
        nodes = _ld(b)
        lst = next(n for n in nodes if n.get("@type") == "ItemList")
        assert lst["numberOfItems"] == len(lst["itemListElement"]) and lst["numberOfItems"] >= 1
        assert lst["itemListElement"][0]["item"]["@type"] == "Product"


@pytest.fixture(scope="class")
def guide_page() -> tuple[dict, str]:
    g = db.guides.find_one({"status": "published"}, {"_id": 0, "slug": 1, "peptide": 1, "category": 1})
    if not g:
        pytest.skip("no published guide")
    return g, requests.get(f"{API}/g/{g['slug']}").text


class TestGuideEnrichment:
    def test_guide_page_has_cite_block_and_article_schema(self, guide_page: tuple[dict, str]) -> None:
        g, b = guide_page
        _assert_contains(b, ("Cite this page", f"{g['peptide']} — Research Guide"))
        article = next(n for n in _ld(b) if n.get("@type") == "Article")
        assert article["publisher"]["@id"].endswith("/#organization")
        assert "speakable" in article

    def test_guide_page_lists_published_studies(self, guide_page: tuple[dict, str]) -> None:
        g, b = guide_page
        if not db.bulletin_posts.count_documents({"status": "published", "peptide": g["peptide"]}):
            pytest.skip("no published studies for this peptide")
        _assert_contains(b, (f"Published studies on {g['peptide']}", "/api/g/study/"))

    def test_guide_page_lists_related_guides(self, guide_page: tuple[dict, str]) -> None:
        g, b = guide_page
        if not db.guides.count_documents({"status": "published", "category": g["category"], "slug": {"$ne": g["slug"]}}):
            pytest.skip("no other published guide in this category")
        assert f"Other guides in {g['category'].replace('&', '&amp;')}" in b


class TestIndexes:
    def test_llms_txt_sections(self) -> None:
        t = requests.get(f"{API}/llms.txt").text
        for section in ("## About", "## Peptide research guides", "## Products", "## Published studies", "## Policy"):
            assert section in t
        assert f"{ORIGIN}/api/g/about" in t and f"{ORIGIN}/api/g/lab-results" in t and f"{ORIGIN}/api/g/product/" in t
        assert "Supplies" not in t.split("## Products")[1].split("## Published")[0]  # products section lists peptides only

    def test_llms_full_has_store_facts_and_faq(self) -> None:
        t = requests.get(f"{API}/llms-full.txt").text
        assert "## About Eternal Biolabs" in t and "## Store FAQ" in t and "**Q: " in t
        if db.guides.count_documents({"status": "published"}):
            assert "— Research Guide" in t and "## References" in t

    def test_sitemap_lists_all_plain_pages(self) -> None:
        xml = requests.get(f"{API}/sitemap.xml").text
        n_products = db.products.count_documents({})
        n_studies = db.bulletin_posts.count_documents({"status": "published"})
        assert xml.count("/api/g/product/") == n_products and xml.count("/api/g/study/") == n_studies
        assert "/api/g/about</loc>" in xml and "/api/g/lab-results</loc>" in xml and "/api/g/bulletin</loc>" in xml

    def test_static_llms_and_robots(self) -> None:
        t = requests.get(f"{ORIGIN}/llms.txt").text
        assert "/api/llms.txt" in t and "/api/g/about" in t and "/api/llms-full.txt" in t
        r = requests.get(f"{ORIGIN}/robots.txt").text
        for bot in ("GPTBot", "ClaudeBot", "PerplexityBot", "Google-Extended", "OAI-SearchBot"):
            assert f"User-agent: {bot}" in r
        assert "Disallow: /api" not in r

    def test_homepage_noscript_and_org_schema_readable_without_js(self) -> None:
        b = requests.get(f"{ORIGIN}/", headers=BOT).text
        assert "<noscript>" in b and "/api/g/about" in b and '"@type":"Organization"' in b and "/api/llms.txt" in b


class TestEscaping:
    def test_product_page_escapes_user_visible_text(self) -> None:
        pid = f"it52-{uuid.uuid4().hex[:8]}"
        db.products.insert_one({"id": pid, "name": "ZZ <b>Esc</b> & Co", "category": "ZZ Test", "dosage": "1mg", "price": 1.0, "in_stock": True,
                                "description": "Desc </script><img src=x onerror=alert(1)>", "long_description": "", "purity": "99%", "image_url": None,
                                "created_at": datetime.now(timezone.utc).isoformat()})
        try:
            b = requests.get(f"{API}/g/product/{pid}").text
            assert "<img src=x" not in b and "</script><img" not in b and "&lt;b&gt;Esc&lt;/b&gt; &amp; Co" in b
            assert _ld(b)  # JSON-LD still parses with the hostile strings escaped
        finally:
            db.products.delete_one({"id": pid})
