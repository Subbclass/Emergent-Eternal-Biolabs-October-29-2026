"""Iteration 51: Peptide research guides (public/admin/AEO surfaces, dosing screen) + affiliate accounts & point payouts."""
import os
import sys
import uuid
from datetime import datetime, timezone
from typing import Iterator

import pymongo
import pytest
import requests
from dotenv import load_dotenv

sys.path.insert(0, "/app/backend")
load_dotenv("/app/frontend/.env")
load_dotenv("/app/backend/.env")

API = os.environ["REACT_APP_BACKEND_URL"].rstrip("/") + "/api"
H_ADMIN = {"Authorization": f"Bearer {os.environ['TEST_ADMIN_SESSION_TOKEN']}"}
H_BUYER = {"Authorization": f"Bearer {os.environ['TEST_BUYER_SESSION_TOKEN']}"}
BUYER_ID = "test-buyer-001"
db = pymongo.MongoClient(os.environ["MONGO_URL"])[os.environ["DB_NAME"]]

CLEAN_TEXT = "A synthetic peptide studied in preclinical models of tissue repair [1]. Human data remain limited [2]."
REFS = [{"n": 1, "title": "Study one", "url": "https://pubmed.ncbi.nlm.nih.gov/12345/", "source": "PubMed"},
        {"n": 2, "title": "Study two", "url": "https://doi.org/10.1000/xyz", "source": "Journal"},
        {"n": 3, "title": "Study three", "url": "https://clinicaltrials.gov/study/NCT000", "source": "ClinicalTrials.gov"}]


def _guide_doc(peptide: str, status: str = "published") -> dict:
    now = datetime.now(timezone.utc).isoformat()
    return {"id": str(uuid.uuid4()), "peptide": peptide, "category": "Test", "slug": peptide.lower().replace(" ", "-"),
            "quick_answer": f"{peptide} is a test peptide used only by the regression suite.", "what_it_is": CLEAN_TEXT,
            "mechanism": CLEAN_TEXT, "evidence": CLEAN_TEXT,
            "research_areas": [{"title": "Tendon repair", "body": CLEAN_TEXT}],
            "faqs": [{"q": f"What is {peptide}?", "a": "A research compound."}],
            "glossary": [{"term": "Peptide", "definition": "A short chain of amino acids."}],
            "references": [dict(r) for r in REFS], "status": status, "dosing_flags": [], "source_flags": [], "edited": False,
            "generated_at": now, "last_reviewed": now[:10], "updated_at": now, "created_at": now,
            "published_at": now if status == "published" else None}


# ---------- unit: screens ----------
class TestScreensUnit:
    def setup_method(self) -> None:
        from routes.guides import dosing_screen, source_screen, _is_reputable, normalize_guide_content, slugify
        self.dosing, self.source, self.reputable, self.normalize, self.slugify = dosing_screen, source_screen, _is_reputable, normalize_guide_content, slugify

    def test_clean_guide_has_no_flags(self) -> None:
        assert self.dosing(_guide_doc("X")) == []

    @pytest.mark.parametrize("phrase", ["administered at 250 mcg daily", "a typical dose of 5mg", "reconstituted with bacteriostatic water",
                                        "injected subcutaneously", "twice daily for 4 weeks", "stacked with TB-500", "a 6-week cycle"])
    def test_dosing_language_is_flagged(self, phrase: str) -> None:
        g = _guide_doc("X")
        g["evidence"] = f"In one report the peptide was {phrase} [1]."
        flags = self.dosing(g)
        assert flags and flags[0]["field"] == "evidence" and phrase.split()[0].lower() in flags[0]["context"].lower()

    def test_flags_found_inside_nested_lists(self) -> None:
        g = _guide_doc("X")
        g["faqs"] = [{"q": "How much?", "a": "Studies used 10 mg per day."}]
        assert any(f["field"].startswith("faqs[") for f in self.dosing(g))

    @pytest.mark.parametrize("url,ok", [("https://pubmed.ncbi.nlm.nih.gov/1/", True), ("https://doi.org/10.1/x", True),
                                        ("https://annales.sum.edu.pl/paper", True), ("https://www.ox.ac.uk/paper", True),
                                        ("https://www.canada.ca/en", True), ("https://someblog.com/peptides", False),
                                        ("https://reddit.com/r/peptides", False), ("not a url", False)])
    def test_reputable_hosts(self, url: str, ok: bool) -> None:
        assert self.reputable(url) == ok

    def test_source_screen_lists_bad_refs_only(self) -> None:
        bad = self.source(REFS + [{"n": 4, "title": "Blog", "url": "https://peptideblog.net/x"}])
        assert bad == ["[4] https://peptideblog.net/x"]

    def test_normalize_drops_non_http_refs_and_caps(self) -> None:
        raw = {"quick_answer": " qa ", "what_it_is": "w", "references": [{"n": "1", "title": "t", "url": "ftp://x"}, {"n": 2, "title": "t2", "url": "https://ok"}],
               "faqs": "not-a-list", "glossary": [{"term": "a"}, "junk"]}
        c = self.normalize(raw)
        assert c["quick_answer"] == "qa" and c["faqs"] == [] and len(c["references"]) == 1 and c["references"][0]["n"] == 2
        assert c["glossary"] == [{"term": "a", "definition": ""}]

    def test_slugify(self) -> None:
        assert self.slugify("PT-141 (Bremelanotide)") == "pt-141-bremelanotide"
        assert self.slugify("Wolverine (BPC-157 + TB-500)") == "wolverine-bpc-157-tb-500"


class TestSelfCorrectionUnit:
    def setup_method(self) -> None:
        from routes.guides import _flagged_paths, _apply_rewrites, _drop_flagged_sources, source_screen
        self.paths, self.apply, self.drop, self.source = _flagged_paths, _apply_rewrites, _drop_flagged_sources, source_screen

    def test_flagged_paths_pinpoints_subfields(self) -> None:
        g = _guide_doc("X")
        g["evidence"] = "Participants received 10 mg daily [1]."
        g["faqs"] = [{"q": "Clean?", "a": "Yes."}, {"q": "Route?", "a": "It was given intravenously in that trial."}]
        g["research_areas"] = [{"title": "Clean area", "body": "Preclinical only [2]."}]
        paths = self.paths(g)
        assert set(paths) == {"evidence", "faqs[1].a"}
        assert paths["evidence"]["must_remove"] == ["10 mg"] and paths["faqs[1].a"]["must_remove"] == ["intravenously"]
        assert paths["evidence"]["text"] == g["evidence"]

    def test_apply_rewrites_only_touches_valid_paths(self) -> None:
        g = _guide_doc("X")
        applied = self.apply(g, {"evidence": "Rewritten [1].", "faqs[0].a": "Rewritten answer.", "faqs[9].a": "nope",
                                 "bogus": "x", "quick_answer": "", "references[0].url": "https://evil"})
        assert applied == ["evidence", "faqs[0].a"]
        assert g["evidence"] == "Rewritten [1]." and g["faqs"][0]["a"] == "Rewritten answer."
        assert g["references"][0]["url"] == REFS[0]["url"] and g["quick_answer"].startswith("X is a test")

    def test_drop_flagged_sources_removes_refs_and_markers(self) -> None:
        g = _guide_doc("X")
        g["references"] = REFS + [{"n": 4, "title": "Wiki", "url": "https://en.wikipedia.org/wiki/X", "source": ""}]
        g["evidence"] = "Claim A [4]. Claim B [1]. Claim C [4][2]."
        g["faqs"] = [{"q": "Q", "a": "Answer [4]."}]
        dropped = self.drop(g, self.source(g["references"]))
        assert dropped == [4] and [r["n"] for r in g["references"]] == [1, 2, 3]
        assert g["evidence"] == "Claim A. Claim B [1]. Claim C[2]." and g["faqs"][0]["a"] == "Answer."
        assert self.source(g["references"]) == []

    def test_self_correct_keeps_sources_when_too_few_reputable(self) -> None:
        import asyncio
        from routes.guides import self_correct
        g = _guide_doc("X")
        g["references"] = [REFS[0], {"n": 2, "title": "Blog", "url": "https://blog.example/x", "source": ""}]
        flags = self.source(g["references"])
        content, log = asyncio.run(self_correct(g, [], flags))
        assert log["dropped_sources"] == [] and log["rewritten_fields"] == [] and len(content["references"]) == 2


# ---------- API: guides ----------
@pytest.fixture(scope="module")
def seeded_guides() -> Iterator[dict]:
    tag = uuid.uuid4().hex[:6]  # unique per xdist worker — the module fixture runs once per worker process
    pub, draft = _guide_doc(f"ZZ Test Pub {tag}"), _guide_doc(f"ZZ Test Draft {tag}", status="draft")
    db.guides.delete_many({"peptide": {"$in": [pub["peptide"], draft["peptide"]]}})
    db.guides.insert_many([dict(pub), dict(draft)])
    pub.pop("_id", None)
    draft.pop("_id", None)
    yield {"pub": pub, "draft": draft}
    db.guides.delete_many({"peptide": {"$in": [pub["peptide"], draft["peptide"]]}})


class TestGuidesPublic:
    def test_list_shows_only_published(self, seeded_guides: dict) -> None:
        slugs = [g["slug"] for g in requests.get(f"{API}/guides").json()]
        assert seeded_guides["pub"]["slug"] in slugs and seeded_guides["draft"]["slug"] not in slugs

    def test_list_entries_are_summaries(self, seeded_guides: dict) -> None:
        g = next(x for x in requests.get(f"{API}/guides").json() if x["slug"] == seeded_guides["pub"]["slug"])
        assert set(g) >= {"slug", "peptide", "category", "quick_answer", "last_reviewed", "product_count"} and "faqs" not in g

    def test_get_published_guide_full_payload(self, seeded_guides: dict) -> None:
        r = requests.get(f"{API}/guides/{seeded_guides['pub']['slug']}")
        assert r.status_code == 200
        g = r.json()
        assert g["faqs"] and g["references"] and g["notice"] and g["attribution"] == "Eternal Biolabs Research Desk"
        assert "dosing_flags" not in g and "source_flags" not in g and isinstance(g["products"], list)

    def test_draft_and_unknown_are_404(self, seeded_guides: dict) -> None:
        assert requests.get(f"{API}/guides/{seeded_guides['draft']['slug']}").status_code == 404
        assert requests.get(f"{API}/guides/does-not-exist").status_code == 404
        assert requests.get(f"{API}/g/does-not-exist").status_code == 404

    def test_plain_html_version(self, seeded_guides: dict) -> None:
        r = requests.get(f"{API}/g/{seeded_guides['pub']['slug']}")
        assert r.status_code == 200 and "text/html" in r.headers["content-type"]
        body = r.text
        assert "application/ld+json" in body and "FAQPage" in body and "<link rel=\"canonical\"" in body
        assert f"{seeded_guides['pub']['peptide']} — Research Guide" in body and "laboratory research use only" in body.lower()
        assert "Quick answer</p>" in body and "id='ref-1'" in body  # readable without JavaScript

    def test_store_faq_html_and_json(self) -> None:
        r = requests.get(f"{API}/g/store-faq")
        assert r.status_code == 200 and "FAQPage" in r.text and "e-Transfer" in r.text
        items = requests.get(f"{API}/faq").json()["items"]
        assert len(items) >= 6 and any("dosing" in i["q"].lower() for i in items)

    def test_llms_txt_lists_published_only(self, seeded_guides: dict) -> None:
        r = requests.get(f"{API}/llms.txt")
        assert r.status_code == 200 and r.text.startswith("# Eternal Biolabs")
        assert f"/api/g/{seeded_guides['pub']['slug']}" in r.text and seeded_guides["draft"]["slug"] not in r.text

    def test_sitemap_lists_crawlable_guide_pages(self, seeded_guides: dict) -> None:
        xml = requests.get(f"{API}/sitemap.xml").text
        assert f"/api/g/{seeded_guides['pub']['slug']}</loc>" in xml and seeded_guides["draft"]["slug"] not in xml
        assert "/api/g/bulletin</loc>" in xml and "/api/g/store-faq</loc>" in xml

    def test_plain_page_is_self_canonical_with_interactive_alternate(self, seeded_guides: dict) -> None:
        slug = seeded_guides["pub"]["slug"]
        body = requests.get(f"{API}/g/{slug}").text
        assert f'<link rel="canonical" href="{API}/g/{slug}">' in body
        assert f"rel='alternate' type='text/html' href='{API.rsplit('/api', 1)[0]}/guides/{slug}'" in body
        assert "Open interactive version" in body and "Shop" in body

    def test_bulletin_plain_html(self) -> None:
        r = requests.get(f"{API}/g/bulletin")
        assert r.status_code == 200 and "text/html" in r.headers["content-type"]
        assert "ItemList" in r.text and "Published peptide studies" in r.text
        posts = requests.get(f"{API}/bulletin?limit=100").json()
        if posts:
            assert posts[0]["title"][:40].replace("&", "&amp;") in r.text

    def test_llms_full_txt(self, seeded_guides: dict) -> None:
        r = requests.get(f"{API}/llms-full.txt")
        assert r.status_code == 200 and r.text.startswith("# Eternal Biolabs")
        assert f"# {seeded_guides['pub']['peptide']} — Research Guide" in r.text and "## References" in r.text
        assert seeded_guides["draft"]["peptide"] not in r.text

    def test_for_product_lookup(self) -> None:
        covered = db.guides.distinct("peptide")
        prod = db.products.find_one({"category": {"$ne": "Supplies"}, "name": {"$nin": covered}}, {"_id": 0, "id": 1, "name": 1})
        if not prod:
            pytest.skip("every peptide already has a guide")
        g = _guide_doc(prod["name"])
        g["slug"] = "zz-tmp-" + g["slug"]
        db.guides.insert_one(g)
        try:
            r = requests.get(f"{API}/guides/for-product/{prod['id']}")
            assert r.status_code == 200 and r.json()["slug"] == g["slug"]
            full = requests.get(f"{API}/guides/{g['slug']}").json()
            assert any(p["id"] == prod["id"] for p in full["products"])
        finally:
            db.guides.delete_one({"id": g["id"]})
        assert requests.get(f"{API}/guides/for-product/{prod['id']}").status_code == 404
        assert requests.get(f"{API}/guides/for-product/nope").status_code == 404


class TestGuidesAdmin:
    def test_requires_admin(self) -> None:
        assert requests.get(f"{API}/admin/guides").status_code == 401
        assert requests.get(f"{API}/admin/guides", headers=H_BUYER).status_code == 403
        assert requests.post(f"{API}/admin/guides/generate", headers=H_BUYER, json={"all_missing": True}).status_code == 403

    def test_admin_list_counts_and_missing(self, seeded_guides: dict) -> None:
        d = requests.get(f"{API}/admin/guides", headers=H_ADMIN).json()
        assert {"guides", "counts", "missing", "progress"} <= set(d)
        assert d["counts"]["published"] >= 1 and d["counts"]["draft"] >= 1
        assert all("peptide" in m and "category" in m for m in d["missing"])
        assert not any("suppl" in m["category"].lower() for m in d["missing"])

    def test_draft_count(self, seeded_guides: dict) -> None:
        assert requests.get(f"{API}/admin/guides/draft-count", headers=H_ADMIN).json()["count"] >= 1

    def test_publish_unpublish_cycle(self, seeded_guides: dict) -> None:
        gid, slug = seeded_guides["draft"]["id"], seeded_guides["draft"]["slug"]
        assert requests.post(f"{API}/admin/guides/{gid}/publish", headers=H_ADMIN).json()["status"] == "published"
        assert requests.get(f"{API}/guides/{slug}").status_code == 200
        assert requests.post(f"{API}/admin/guides/{gid}/unpublish", headers=H_ADMIN).json()["status"] == "draft"
        assert requests.get(f"{API}/guides/{slug}").status_code == 404

    def test_edit_rescreens_and_marks_edited(self, seeded_guides: dict) -> None:
        g = seeded_guides["draft"]
        body = {k: g[k] for k in ("quick_answer", "what_it_is", "mechanism", "evidence", "research_areas", "faqs", "glossary", "references")}
        body["evidence"] = "Participants received 10 mg daily in that trial [1]."
        r = requests.put(f"{API}/admin/guides/{g['id']}", headers=H_ADMIN, json=body)
        assert r.status_code == 200 and r.json()["edited"] and r.json()["dosing_flags"]
        body["evidence"] = CLEAN_TEXT
        r = requests.put(f"{API}/admin/guides/{g['id']}", headers=H_ADMIN, json=body)
        assert r.json()["dosing_flags"] == [] and r.json()["source_flags"] == []

    def test_edit_that_introduces_flags_moves_published_guide_to_draft(self) -> None:
        g = _guide_doc("ZZ Demote Me")
        db.guides.insert_one(dict(g))
        try:
            body = {k: g[k] for k in ("quick_answer", "what_it_is", "mechanism", "evidence", "research_areas", "faqs", "glossary", "references")}
            body["mechanism"] = "It is injected subcutaneously in most studies [1]."
            r = requests.put(f"{API}/admin/guides/{g['id']}", headers=H_ADMIN, json=body)
            assert r.status_code == 200 and r.json()["status"] == "draft" and r.json()["dosing_flags"]
            assert requests.get(f"{API}/guides/{g['slug']}").status_code == 404  # no longer live
            assert requests.post(f"{API}/admin/guides/{g['id']}/publish", headers=H_ADMIN).json()["status"] == "published"  # explicit override
        finally:
            db.guides.delete_one({"id": g["id"]})

    def test_plain_html_escapes_json_ld_and_markup(self) -> None:
        g = _guide_doc("ZZ Escape Me")
        g["references"][0]["title"] = "Trial </script><img src=x onerror=alert(1)> & more"
        g["quick_answer"] = "Answer with <b>markup</b> & ampersand."
        db.guides.insert_one(dict(g))
        try:
            body = requests.get(f"{API}/g/{g['slug']}").text
            assert "</script><img" not in body and "<img src=x" not in body
            assert "\\u003c/script\\u003e" in body  # escaped inside JSON-LD
            assert "&lt;b&gt;markup&lt;/b&gt; &amp; ampersand" in body
        finally:
            db.guides.delete_one({"id": g["id"]})

    def test_plain_html_ignores_hostile_forwarded_host(self, seeded_guides: dict) -> None:
        slug = seeded_guides["pub"]["slug"]
        try:  # the ingress rewrites X-Forwarded-Host, so exercise the backend directly
            r = requests.get(f"http://localhost:8001/api/g/{slug}", headers={"X-Forwarded-Host": 'evil.com"><script>alert(1)</script>'}, timeout=10)
        except requests.ConnectionError:
            pytest.skip("backend not reachable on localhost:8001")
        assert "alert(1)" not in r.text and 'href="https://eternalbiolabs.ca/api/g/' in r.text

    def test_unique_indexes_block_duplicate_guides(self) -> None:
        g = _guide_doc("ZZ Unique Me")
        db.guides.insert_one(dict(g))
        try:
            dup = _guide_doc("ZZ Unique Me")
            with pytest.raises(pymongo.errors.DuplicateKeyError):
                db.guides.insert_one(dict(dup))
        finally:
            db.guides.delete_many({"peptide": "ZZ Unique Me"})

    def test_generate_validation(self) -> None:
        r = requests.post(f"{API}/admin/guides/generate", headers=H_ADMIN, json={"peptides": ["Not A Real Peptide"]})
        assert r.status_code == 400

    def test_self_correct_endpoint_guards(self, seeded_guides: dict) -> None:
        gid = seeded_guides["pub"]["id"]
        assert requests.post(f"{API}/admin/guides/{gid}/self-correct").status_code == 401
        assert requests.post(f"{API}/admin/guides/{gid}/self-correct", headers=H_BUYER).status_code == 403
        assert requests.post(f"{API}/admin/guides/nope/self-correct", headers=H_ADMIN).status_code == 404
        r = requests.post(f"{API}/admin/guides/{gid}/self-correct", headers=H_ADMIN)  # clean guide → nothing to do
        assert r.status_code == 400 and "no flags" in r.text

    def test_delete(self) -> None:
        g = _guide_doc("ZZ Delete Me")
        db.guides.insert_one(dict(g))
        assert requests.delete(f"{API}/admin/guides/{g['id']}", headers=H_ADMIN).json()["deleted"]
        assert not db.guides.find_one({"id": g["id"]})
        assert requests.delete(f"{API}/admin/guides/{g['id']}", headers=H_ADMIN).status_code == 404


# ---------- API: affiliate accounts + payouts ----------
def _seed_order(code: str, total: float, status: str) -> str:
    oid = f"it51-{code}-{status}-{uuid.uuid4().hex[:6]}"
    db.orders.insert_one({"id": oid, "order_number": f"SP-{oid[-6:].upper()}", "user_id": "someone-else", "email": "x@example.com",
                          "items": [], "subtotal": total, "total": total, "status": status, "coupon_code": code,
                          "coupon_discount": 5.0, "shipping_fee": 0, "created_at": "2026-06-01T00:00:00+00:00"})
    return oid


def _temp_customer() -> dict:
    """Throwaway customer + session so parallel xdist workers never share a points balance."""
    uid = f"it51-user-{uuid.uuid4().hex[:8]}"
    token = f"it51_session_{uuid.uuid4().hex}"
    now = datetime.now(timezone.utc)
    db.users.insert_one({"user_id": uid, "email": f"{uid}@example.com", "name": "Temp Affiliate", "picture": None, "is_admin": False,
                         "is_super_admin": False, "is_general_admin": False, "is_blocked": False, "points": 0, "created_at": now.isoformat()})
    db.user_sessions.insert_one({"session_token": token, "user_id": uid, "is_test": True, "created_at": now.isoformat(),
                                 "expires_at": datetime.fromtimestamp(now.timestamp() + 3600, tz=timezone.utc).isoformat()})
    return {"user_id": uid, "email": f"{uid}@example.com", "headers": {"Authorization": f"Bearer {token}"}}


def _drop_temp_customer(c: dict) -> None:
    db.users.delete_one({"user_id": c["user_id"]})
    db.user_sessions.delete_many({"user_id": c["user_id"]})


def _points(uid: str) -> int:
    return db.users.find_one({"user_id": uid})["points"]


@pytest.fixture(scope="class")
def affiliate_env(request: pytest.FixtureRequest) -> Iterator[dict]:
    cust = _temp_customer()
    code = "IT51" + uuid.uuid4().hex[:4].upper()
    r = requests.post(f"{API}/admin/coupons", headers=H_ADMIN, json={"code": code, "discount_type": "percent", "discount_value": 5,
                                                                     "is_affiliate": True, "affiliate_name": "", "commission_type": "percent", "commission_value": 10})
    assert r.status_code == 200, r.text
    env = {"coupon": r.json(), "code": code, "cust": cust,
           "orders": [_seed_order(code, 100.0, "verified"), _seed_order(code, 999.0, "pending")]}
    request.cls.env = env
    yield env
    requests.delete(f"{API}/admin/coupons/{env['coupon']['id']}", headers=H_ADMIN)
    db.affiliate_payouts.delete_many({"coupon_id": env["coupon"]["id"]})
    db.orders.delete_many({"id": {"$in": env["orders"]}})
    _drop_temp_customer(cust)


def _row(cid: str) -> dict:
    return next(c for c in requests.get(f"{API}/admin/coupons", headers=H_ADMIN).json()["coupons"] if c["id"] == cid)


@pytest.mark.usefixtures("affiliate_env")
class TestAffiliatePayouts:
    env: dict

    def test_01_points_payout_needs_linked_account(self) -> None:
        r = requests.post(f"{API}/admin/coupons/{self.env['coupon']['id']}/payouts", headers=H_ADMIN, json={"method": "points"})
        assert r.status_code == 400 and "Link a customer" in r.text

    def test_02_link_account(self) -> None:
        cid, cust = self.env["coupon"]["id"], self.env["cust"]
        assert requests.put(f"{API}/admin/coupons/{cid}/affiliate-account", headers=H_ADMIN, json={"user_id": "nope"}).status_code == 404
        r = requests.put(f"{API}/admin/coupons/{cid}/affiliate-account", headers=H_ADMIN, json={"user_id": cust["user_id"]})
        assert r.status_code == 200
        assert r.json()["affiliate_user_id"] == cust["user_id"] and r.json()["affiliate_user_email"] == cust["email"]
        assert r.json()["affiliate_name"] == "Temp Affiliate"  # blank name backfilled from the account

    def test_03_outstanding_from_paid_orders_only(self) -> None:
        row = _row(self.env["coupon"]["id"])
        assert row["commission_unit"] == "CAD" and row["commission_earned"] == 10.0 and row["commission_outstanding"] == 10.0

    def test_04_validation(self) -> None:
        cid = self.env["coupon"]["id"]
        assert requests.post(f"{API}/admin/coupons/{cid}/payouts", headers=H_ADMIN, json={"method": "bogus"}).status_code == 400
        r = requests.post(f"{API}/admin/coupons/{cid}/payouts", headers=H_ADMIN, json={"method": "cash", "amount": 50})
        assert r.status_code == 400 and "Only $10.00" in r.text
        assert requests.post(f"{API}/admin/coupons/{cid}/payouts", headers=H_ADMIN, json={"method": "cash", "amount": 0}).status_code == 400

    def test_05_partial_points_payout_converts_at_redeem_rate(self) -> None:
        rate = requests.get(f"{API}/settings").json()["rewards_redeem_rate"]
        r = requests.post(f"{API}/admin/coupons/{self.env['coupon']['id']}/payouts", headers=H_ADMIN, json={"method": "points", "amount": 4, "note": "Q2"})
        assert r.status_code == 200
        assert r.json()["points_credited"] == round(4 * rate) and r.json()["commission_outstanding"] == 6.0
        assert r.json()["payout"]["seq"] == 0 and r.json()["payout"]["points_credited"] == round(4 * rate)
        assert _points(self.env["cust"]["user_id"]) == round(4 * rate)

    def test_06_cash_payout_records_only(self) -> None:
        uid = self.env["cust"]["user_id"]
        pts_before = _points(uid)
        r = requests.post(f"{API}/admin/coupons/{self.env['coupon']['id']}/payouts", headers=H_ADMIN, json={"method": "cash", "note": "e-transfer"})
        assert r.status_code == 200 and r.json()["payout"]["amount"] == 6.0 and r.json()["points_credited"] == 0
        assert r.json()["commission_outstanding"] == 0 and r.json()["payout"]["seq"] == 1
        assert _points(uid) == pts_before
        r = requests.post(f"{API}/admin/coupons/{self.env['coupon']['id']}/payouts", headers=H_ADMIN, json={"method": "cash"})
        assert r.status_code == 400 and "Nothing outstanding" in r.text

    def test_07_payout_log(self) -> None:
        log = requests.get(f"{API}/admin/coupons/{self.env['coupon']['id']}/payouts", headers=H_ADMIN).json()["payouts"]
        assert len(log) == 2 and {p["method"] for p in log} == {"points", "cash"} and all("points_credited" in p for p in log)

    def test_08_customer_dashboard_requires_auth(self) -> None:
        assert requests.get(f"{API}/affiliates/my").status_code == 401

    def test_08_customer_dashboard_numbers(self) -> None:
        d = requests.get(f"{API}/affiliates/my", headers=self.env["cust"]["headers"]).json()
        assert "redeem_rate" in d
        a = next(x for x in d["affiliates"] if x["code"] == self.env["code"])
        assert (a["paid_orders"], a["revenue"], a["commission_earned"]) == (1, 100.0, 10.0)
        assert (a["commission_settled"], a["commission_outstanding"]) == (10.0, 0)

    def test_08_customer_dashboard_payout_history(self) -> None:
        d = requests.get(f"{API}/affiliates/my", headers=self.env["cust"]["headers"]).json()
        a = next(x for x in d["affiliates"] if x["code"] == self.env["code"])
        assert len(a["payouts"]) == 2 and {p["method"] for p in a["payouts"]} == {"points", "cash"}

    def test_08_customer_dashboard_empty_for_unlinked_account(self) -> None:
        assert requests.get(f"{API}/affiliates/my", headers=H_ADMIN).json()["affiliates"] == []

    def test_09_unlink(self) -> None:
        r = requests.put(f"{API}/admin/coupons/{self.env['coupon']['id']}/affiliate-account", headers=H_ADMIN, json={"user_id": None})
        assert r.status_code == 200
        assert not r.json()["affiliate_user_id"]
        codes = [x["code"] for x in requests.get(f"{API}/affiliates/my", headers=self.env["cust"]["headers"]).json()["affiliates"]]
        assert self.env["code"] not in codes


class TestConcurrentPayouts:
    def test_parallel_settlements_never_over_credit(self) -> None:
        from concurrent.futures import ThreadPoolExecutor
        cust = _temp_customer()
        code = "IT51C" + uuid.uuid4().hex[:3].upper()
        r = requests.post(f"{API}/admin/coupons", headers=H_ADMIN, json={"code": code, "discount_type": "percent", "discount_value": 5, "is_affiliate": True,
                                                                         "affiliate_name": "Race", "commission_type": "percent", "commission_value": 10})
        cid = r.json()["id"]
        oid = _seed_order(code, 100.0, "verified")
        try:
            requests.put(f"{API}/admin/coupons/{cid}/affiliate-account", headers=H_ADMIN, json={"user_id": cust["user_id"]})
            rate = requests.get(f"{API}/settings").json()["rewards_redeem_rate"]
            fire = lambda _: requests.post(f"{API}/admin/coupons/{cid}/payouts", headers=H_ADMIN, json={"method": "points"})  # noqa: E731
            with ThreadPoolExecutor(max_workers=6) as ex:
                results = list(ex.map(fire, range(6)))
            codes = sorted(x.status_code for x in results)
            assert codes.count(200) == 1 and all(c in (200, 400, 409) for c in codes), codes
            assert _points(cust["user_id"]) == round(10 * rate)  # $10 credited exactly once
            log = requests.get(f"{API}/admin/coupons/{cid}/payouts", headers=H_ADMIN).json()["payouts"]
            assert len(log) == 1 and log[0]["seq"] == 0 and log[0]["points_credited"] == round(10 * rate)
        finally:
            requests.delete(f"{API}/admin/coupons/{cid}", headers=H_ADMIN)
            db.affiliate_payouts.delete_many({"coupon_id": cid})
            db.orders.delete_one({"id": oid})
            _drop_temp_customer(cust)


class TestPointsPerDollarAffiliate:
    def test_points_mode_settles_in_points(self) -> None:
        cust = _temp_customer()
        code = "IT51P" + uuid.uuid4().hex[:3].upper()
        r = requests.post(f"{API}/admin/coupons", headers=H_ADMIN, json={"code": code, "discount_type": "fixed", "discount_value": 5, "is_affiliate": True,
                                                                         "affiliate_name": "Pts Partner", "commission_type": "points_per_dollar", "commission_value": 2})
        cid = r.json()["id"]
        oid = _seed_order(code, 50.0, "completed")
        try:
            requests.put(f"{API}/admin/coupons/{cid}/affiliate-account", headers=H_ADMIN, json={"user_id": cust["user_id"]})
            row = _row(cid)
            assert row["commission_unit"] == "points" and row["commission_outstanding"] == 100
            r = requests.post(f"{API}/admin/coupons/{cid}/payouts", headers=H_ADMIN, json={"method": "points", "amount": 100})
            assert r.status_code == 200 and r.json()["points_credited"] == 100
            assert _points(cust["user_id"]) == 100
        finally:
            requests.delete(f"{API}/admin/coupons/{cid}", headers=H_ADMIN)
            db.affiliate_payouts.delete_many({"coupon_id": cid})
            db.orders.delete_one({"id": oid})
            _drop_temp_customer(cust)

    def test_non_affiliate_coupon_rejected(self) -> None:
        r = requests.post(f"{API}/admin/coupons", headers=H_ADMIN, json={"code": "IT51PLAIN", "discount_type": "percent", "discount_value": 5})
        cid = r.json()["id"]
        try:
            assert requests.put(f"{API}/admin/coupons/{cid}/affiliate-account", headers=H_ADMIN, json={"user_id": BUYER_ID}).status_code == 400
            assert requests.post(f"{API}/admin/coupons/{cid}/payouts", headers=H_ADMIN, json={"method": "cash"}).status_code == 400
        finally:
            requests.delete(f"{API}/admin/coupons/{cid}", headers=H_ADMIN)
