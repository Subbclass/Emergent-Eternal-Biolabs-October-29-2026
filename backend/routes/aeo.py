"""Answer-engine surfaces: plain-HTML (no JavaScript) pages with structured data for every public content type,
plus the llms.txt / llms-full.txt indexes. Guides themselves live in routes/guides.py."""
import html
import logging
from collections import defaultdict
from typing import Optional

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse, PlainTextResponse

from core import db
from routes.bulletin import public_bulletin
from routes.guides import (_page_shell, _base_from, _paras, cite_block, org_ref, store_faq_items,
                           RESEARCH_DESK, RUO_NOTICE, PUBLIC_LIST_FIELDS)

logger = logging.getLogger(__name__)
router = APIRouter()
CACHE = {"Cache-Control": "public, max-age=3600"}
PRODUCT_FIELDS = {"_id": 0, "id": 1, "name": 1, "dosage": 1, "category": 1, "price": 1, "in_stock": 1, "image_url": 1,
                  "description": 1, "long_description": 1, "purity": 1, "lot_number": 1, "coa_lab": 1, "coa_test_date": 1,
                  "lab_result_url": 1, "rating_avg": 1, "rating_count": 1, "references": 1}


def _esc(v: object) -> str:
    return html.escape(str(v or ""))


def _money(v: object) -> str:
    return f"${float(v or 0):,.2f} CAD"


def _is_supply(p: dict) -> bool:
    return "suppl" in (p.get("category") or "").lower()


async def _products() -> list[dict]:
    return await db.products.find({}, PRODUCT_FIELDS).sort([("category", 1), ("name", 1), ("price", 1)]).to_list(500)


async def _guide_map() -> dict[str, dict]:
    docs = await db.guides.find({"status": "published"}, PUBLIC_LIST_FIELDS).to_list(300)
    return {g["peptide"]: g for g in docs}


async def _store_facts() -> list[tuple[str, str]]:
    s = await db.settings.find_one({"key": "store_settings"}, {"_id": 0}) or {}
    manual = s.get("shipping_mode", "automatic") == "manual"
    shipping = f"Canada Post, ${float(s.get('shipping_fee', 20)):.2f} standard ({s.get('standard_shipping_eta') or '2–8 business days'})"
    if not manual:
        shipping += f"; free over ${float(s.get('free_shipping_threshold', 300)):.0f}"
    facts = [("What we sell", "Research-grade peptides and lab supplies, third-party tested"),
             ("Who it is for", "Laboratory researchers — research use only, not for human or veterinary use"),
             ("Where we ship", "Canada only"), ("Shipping", shipping),
             ("Payment", "Interac e-Transfer" + (", debit card or crypto (USDC/USDT)" if s.get("card_payments_enabled") else "")),
             ("Quality", "Independent certificates of analysis (purity, lot, test date) per product"),
             ("Guidance policy", "No dosing, protocols or usage guidance — literature summaries only")]
    if s.get("ship_from"):
        facts.append(("Ships from", str(s["ship_from"])))
    return facts


# ---------- /g/about : the entity page ----------
def _catalog_html(products: list[dict], guides: dict, base: str) -> str:
    by_cat: dict[str, list[dict]] = defaultdict(list)
    for p in products:
        by_cat[p.get("category") or "Other"].append(p)
    out = []
    for cat, items in by_cat.items():
        rows = "".join(
            f"<li><a href='{base}/api/g/product/{_esc(p['id'])}'>{_esc(p['name'])}{(' · ' + _esc(p['dosage'])) if p.get('dosage') else ''}</a> — {_money(p['price'])}"
            f"{'' if p.get('in_stock') else ' (out of stock)'}"
            + (f" · <a href='{base}/api/g/{_esc(guides[p['name']]['slug'])}'>research guide</a>" if p["name"] in guides else "") + "</li>"
            for p in items)
        out.append(f"<h3>{_esc(cat)}</h3><ul class='links'>{rows}</ul>")
    return "".join(out)


def _about_json_ld(products: list[dict], guides: dict, faqs: list[dict], base: str) -> dict:
    return {"@context": "https://schema.org", "@graph": [
        {"@type": "WebSite", "@id": f"{base}/#website", "url": f"{base}/", "name": "Eternal Biolabs", "publisher": org_ref(base),
         "inLanguage": "en-CA", "about": {"@type": "Thing", "name": "research peptides"}},
        {"@type": "AboutPage", "@id": f"{base}/api/g/about", "url": f"{base}/api/g/about", "name": "About Eternal Biolabs",
         "isPartOf": {"@id": f"{base}/#website"}, "about": org_ref(base)},
        {"@type": "ItemList", "name": "Eternal Biolabs catalog", "numberOfItems": len(products), "itemListElement": [
            {"@type": "ListItem", "position": i + 1, "url": f"{base}/api/g/product/{p['id']}", "name": f"{p['name']} {p.get('dosage') or ''}".strip()}
            for i, p in enumerate(products)]},
        {"@type": "ItemList", "name": "Peptide research guides", "itemListElement": [
            {"@type": "ListItem", "position": i + 1, "url": f"{base}/api/g/{g['slug']}", "name": f"{g['peptide']} — Research Guide"}
            for i, g in enumerate(sorted(guides.values(), key=lambda x: x["peptide"]))]},
        {"@type": "FAQPage", "mainEntity": [{"@type": "Question", "name": f["q"], "acceptedAnswer": {"@type": "Answer", "text": f["a"]}} for f in faqs]},
    ]}


@router.get("/g/about", response_class=HTMLResponse)
async def about_html(request: Request) -> HTMLResponse:
    base = _base_from(request)
    products, guides, faqs, facts = await _products(), await _guide_map(), await store_faq_items(), await _store_facts()
    studies = await db.bulletin_posts.count_documents({"status": "published"})
    facts_html = "".join(f"<div><b>{_esc(k)}</b>{_esc(v)}</div>" for k, v in facts)
    faq_html = "".join(f"<h3>{_esc(f['q'])}</h3><p>{_esc(f['a'])}</p>" for f in faqs)
    body = f"""<article><p class="eyebrow">About</p><h1>Eternal Biolabs</h1>
<p class="meta">Canadian supplier of third-party-tested research peptides · Publisher of the {RESEARCH_DESK}</p>
<section class="qa"><p class="eyebrow">In one paragraph</p><p>Eternal Biolabs is a Canadian supplier of research-grade peptides for laboratory research use only.
Every product is independently tested and ships within Canada with a published certificate of analysis. The {RESEARCH_DESK} maintains
{len(guides)} citation-backed peptide research guides and {studies} plain-language summaries of published studies — written for researchers,
with no dosing, protocol or usage guidance.</p></section>
<section><h2>At a glance</h2><div class="facts">{facts_html}</div></section>
<section><h2>Catalog</h2><p class="meta">Each product page lists purity, lot, testing lab and price; peptides link to their research guide.</p>{_catalog_html(products, guides, base)}</section>
<section><h2>Research Desk</h2><ul class="links">
<li><a href="{base}/api/llms.txt">Index of all research guides</a> (llms.txt)</li>
<li><a href="{base}/api/g/bulletin">Research Bulletin — published studies</a></li>
<li><a href="{base}/api/g/lab-results">Lab results — certificates of analysis</a></li>
<li><a href="{base}/api/g/store-faq">Store FAQ</a></li></ul></section>
<section><h2>Frequently asked questions</h2>{faq_html}</section>
{cite_block("About Eternal Biolabs", f"{base}/api/g/about", "")}
<p class="notice">{RUO_NOTICE}</p></article>"""
    page = _page_shell(title="About Eternal Biolabs — research peptides, Canada", description=f"Canadian supplier of third-party-tested research peptides (research use only). {len(guides)} citation-backed research guides, {studies} study summaries, published COAs, Interac e-Transfer, ships within Canada.",
                       canonical=f"{base}/api/g/about", json_ld=_about_json_ld(products, guides, faqs, base), body=body, base=base, interactive_url=f"{base}/")
    return HTMLResponse(page, headers=CACHE)


# ---------- /g/product/{id} ----------
def _product_props(p: dict) -> list[dict]:
    pairs = (("Purity", p.get("purity")), ("Amount per vial", p.get("dosage")), ("Lot number", p.get("lot_number")),
             ("Testing lab", p.get("coa_lab")), ("Test date", p.get("coa_test_date")), ("Intended use", "Laboratory research use only"))
    return [{"@type": "PropertyValue", "name": n, "value": v} for n, v in pairs if v]


def _product_offer(p: dict, url: str, base: str) -> dict:
    return {"@type": "Offer", "url": url, "price": f"{float(p.get('price') or 0):.2f}", "priceCurrency": "CAD",
            "availability": "https://schema.org/InStock" if p.get("in_stock") else "https://schema.org/OutOfStock",
            "itemCondition": "https://schema.org/NewCondition", "seller": org_ref(base),
            "areaServed": {"@type": "Country", "name": "Canada"}}


def _product_name(p: dict) -> str:
    return f"{p['name']} {p.get('dosage') or ''}".strip()


def _product_extras(p: dict, variants: list[dict], guide: Optional[dict], base: str) -> dict:
    extras = {}
    if p.get("image_url"):
        extras["image"] = p["image_url"]
    if (p.get("rating_count") or 0) > 0:
        extras["aggregateRating"] = {"@type": "AggregateRating", "ratingValue": p.get("rating_avg"), "reviewCount": p.get("rating_count")}
    if p.get("lab_result_url"):
        extras["hasCertification"] = {"@type": "Certification", "name": f"Certificate of analysis — {p.get('coa_lab') or 'independent lab'}", "url": p["lab_result_url"]}
    if guide:
        extras["subjectOf"] = {"@type": "Article", "@id": f"{base}/api/g/{guide['slug']}#article", "headline": f"{guide['peptide']} — Research Guide", "url": f"{base}/api/g/{guide['slug']}"}
    if variants:
        extras["isVariantOf"] = {"@type": "ProductGroup", "name": p["name"], "hasVariant": [
            {"@type": "Product", "name": _product_name(v), "url": f"{base}/api/g/product/{v['id']}"} for v in variants]}
    return extras


def _product_json_ld(p: dict, variants: list[dict], guide: Optional[dict], base: str) -> dict:
    url = f"{base}/api/g/product/{p['id']}"
    product = {"@type": "Product", "@id": f"{url}#product", "name": _product_name(p), "url": url,
               "description": p.get("long_description") or p.get("description") or "", "category": p.get("category"),
               "brand": org_ref(base), "sku": p["id"], "additionalProperty": _product_props(p),
               "audience": {"@type": "Audience", "audienceType": "Laboratory researchers"},
               "offers": _product_offer(p, url, base), **_product_extras(p, variants, guide, base)}
    return {"@context": "https://schema.org", "@graph": [product,
            {"@type": "BreadcrumbList", "itemListElement": [
                {"@type": "ListItem", "position": 1, "name": "Shop", "item": f"{base}/"},
                {"@type": "ListItem", "position": 2, "name": p.get("category") or "Products", "item": f"{base}/#products"},
                {"@type": "ListItem", "position": 3, "name": product["name"], "item": url}]}]}


def _quality_html(p: dict) -> str:
    rows = [("Purity", p.get("purity")), ("Lot number", p.get("lot_number")), ("Testing lab", p.get("coa_lab")), ("Test date", p.get("coa_test_date"))]
    cells = "".join(f"<div><b>{k}</b>{_esc(v)}</div>" for k, v in rows if v)
    coa = f"<p><a class='btn' href='{_esc(p['lab_result_url'])}' rel='noopener'>View certificate of analysis</a></p>" if p.get("lab_result_url") else ""
    return f"<section><h2>Quality &amp; testing</h2><div class='facts'>{cells}</div>{coa}</section>" if cells or coa else ""


def _study_links_html(studies: list[dict], base: str) -> str:
    return "".join(f"<li><a href='{base}/api/g/study/{_esc(s['id'])}'>{_esc(s['title'])}</a>"
                   f"<span class='meta'> — {_esc(s.get('journal'))}{(' · ' + str(s['year'])) if s.get('year') else ''}</span></li>" for s in studies)


def _product_sections(p: dict, guide: Optional[dict], studies: list[dict], variants: list[dict], base: str) -> str:
    out = [_quality_html(p)]
    if guide:
        out.append(f"<section><h2>Research guide</h2><section class='qa'><p>{_esc(guide['quick_answer'])}</p></section>"
                   f"<p><a class='btn' href='{base}/api/g/{_esc(guide['slug'])}'>Read the full {_esc(p['name'])} research guide</a></p></section>")
    if studies:
        out.append(f"<section><h2>Published studies</h2><ul class='links'>{_study_links_html(studies, base)}</ul></section>")
    if variants:
        rows = "".join(f"<li><a href='{base}/api/g/product/{_esc(v['id'])}'>{_esc(_product_name(v))}</a> — {_money(v['price'])}</li>" for v in variants)
        out.append(f"<section><h2>Other sizes</h2><ul class='links'>{rows}</ul></section>")
    return "".join(out)


async def _product_context(p: dict) -> tuple[list[dict], Optional[dict], list[dict]]:
    variants = await db.products.find({"name": p["name"], "id": {"$ne": p["id"]}}, PRODUCT_FIELDS).sort("price", 1).to_list(20)
    if _is_supply(p):
        return variants, None, []
    guide = await db.guides.find_one({"peptide": p["name"], "status": "published"}, PUBLIC_LIST_FIELDS)
    studies = await db.bulletin_posts.find({"status": "published", "peptide": p["name"]},
                                           {"_id": 0, "id": 1, "title": 1, "journal": 1, "year": 1}).sort("published_at", -1).to_list(5)
    return variants, guide, studies


def _availability_line(p: dict) -> str:
    stock = "<span class='stock'>In stock</span>" if p.get("in_stock") else "<span class='stock out'>Out of stock</span>"
    purity = f" · Purity {_esc(p['purity'])}" if p.get("purity") else ""
    return f"<p>{stock}{purity} · Ships within Canada · Interac e-Transfer</p>"


@router.get("/g/product/{product_id}", response_class=HTMLResponse)
async def product_html(product_id: str, request: Request) -> HTMLResponse:
    base = _base_from(request)
    p = await db.products.find_one({"id": product_id}, PRODUCT_FIELDS)
    if not p:
        raise HTTPException(status_code=404, detail="Product not found")
    variants, guide, studies = await _product_context(p)
    faq_html = "".join(f"<h3>{_esc(f['q'])}</h3><p>{_esc(f['a'])}</p>" for f in (await store_faq_items())[:3])
    title, url, store_url = _product_name(p), f"{base}/api/g/product/{p['id']}", f"{base}/product/{p['id']}"
    body = f"""<article><nav class="meta"><a href="{base}/">Shop</a> › {_esc(p.get('category'))} › {_esc(title)}</nav>
<p class="eyebrow" style="margin-top:18px">{_esc(p.get('category'))}</p><h1>{_esc(title)}</h1>
<p class="meta">{_esc(p.get('description'))}</p>
<section class="shop"><p class="price">{_money(p['price'])}</p>{_availability_line(p)}
<p><a class="btn solid" href="{store_url}">View in store &amp; add to cart</a></p></section>
<section><h2>Description</h2>{_paras(p.get('long_description') or p.get('description') or '')}</section>
{_product_sections(p, guide, studies, variants, base)}
<section><h2>Frequently asked questions</h2>{faq_html}</section>
{cite_block(title, url, p.get('coa_test_date') or '')}
<p class="notice">{RUO_NOTICE}</p></article>"""
    desc = f"{title} — {_money(p['price'])}, {'in stock' if p.get('in_stock') else 'out of stock'}. {p.get('description') or ''}"
    page = _page_shell(title=f"{title} — Research Peptide | Eternal Biolabs", description=desc, canonical=url,
                       json_ld=_product_json_ld(p, variants, guide, base), body=body, base=base, interactive_url=store_url)
    return HTMLResponse(page, headers=CACHE)


# ---------- /g/study/{id} ----------
async def _study_or_404(study_id: str) -> dict:
    posts = {p["id"]: p for p in await public_bulletin(limit=100)}
    if study_id not in posts:
        raise HTTPException(status_code=404, detail="Study not found")
    return posts[study_id]


def _study_json_ld(s: dict, base: str) -> dict:
    url = f"{base}/api/g/study/{s['id']}"
    article = {"@type": "ScholarlyArticle", "@id": f"{url}#study", "headline": s["title"], "abstract": s.get("summary", ""),
               "url": s.get("source_url") or url, "sameAs": s.get("source_url"), "inLanguage": "en",
               "about": {"@type": "Thing", "name": s.get("peptide") or "peptide research"}}
    if s.get("journal"):
        article["isPartOf"] = {"@type": "Periodical", "name": s["journal"]}
    if s.get("year"):
        article["datePublished"] = str(s["year"])
    summary = {"@type": "Article", "@id": f"{url}#summary", "headline": f"Plain-language summary: {s['title']}", "url": url, "mainEntityOfPage": url,
               "description": s.get("summary", ""), "author": {"@type": "Organization", "name": RESEARCH_DESK, "parentOrganization": org_ref(base)},
               "publisher": org_ref(base), "datePublished": s.get("published_at"), "isBasedOn": {"@id": f"{url}#study"}}
    return {"@context": "https://schema.org", "@graph": [summary, article,
            {"@type": "BreadcrumbList", "itemListElement": [
                {"@type": "ListItem", "position": 1, "name": "Research", "item": f"{base}/research"},
                {"@type": "ListItem", "position": 2, "name": "Research Bulletin", "item": f"{base}/api/g/bulletin"},
                {"@type": "ListItem", "position": 3, "name": s["title"], "item": url}]}]}


@router.get("/g/study/{study_id}", response_class=HTMLResponse)
async def study_html(study_id: str, request: Request) -> HTMLResponse:
    base = _base_from(request)
    s = await _study_or_404(study_id)
    url = f"{base}/api/g/study/{s['id']}"
    guide = await db.guides.find_one({"peptide": s.get("peptide"), "status": "published"}, PUBLIC_LIST_FIELDS) if s.get("peptide") else None
    src_ok = (s.get("source_url") or "").startswith(("http://", "https://"))
    meta = f"{_esc(s.get('journal'))}{(' · ' + str(s['year'])) if s.get('year') else ''}"
    links = []
    if src_ok:
        links.append(f"<li><a href='{_esc(s['source_url'])}' rel='noopener'>Read the original study</a></li>")
    if guide:
        links.append(f"<li><a href='{base}/api/g/{_esc(guide['slug'])}'>{_esc(guide['peptide'])} — Research Guide</a></li>")
    if s.get("shop_product_id"):
        links.append(f"<li><a href='{base}/api/g/product/{_esc(s['shop_product_id'])}'>Shop {_esc(s.get('shop_product_name'))}</a></li>")
    body = f"""<article><nav class="meta"><a href="{base}/research">Research</a> › <a href="{base}/api/g/bulletin">Research Bulletin</a></nav>
<p class="eyebrow" style="margin-top:18px">Study summary{(' · ' + _esc(s['peptide'])) if s.get('peptide') else ''}</p>
<h1 style="text-transform:none;font-size:22px">{_esc(s['title'])}</h1>
<p class="meta">{meta} · Summarised by the {RESEARCH_DESK}</p>
<section class="qa"><p class="eyebrow">Plain-language summary</p><p>{_esc(s.get('summary'))}</p></section>
<section><h2>Source &amp; related</h2><ul class="links">{''.join(links)}</ul></section>
{cite_block(s['title'], url, (s.get('published_at') or '')[:10])}
<p class="notice">{RUO_NOTICE}</p></article>"""
    page = _page_shell(title=f"{s['title']} — study summary | Eternal Biolabs", description=s.get("summary", ""), canonical=url,
                       json_ld=_study_json_ld(s, base), body=body, base=base, interactive_url=f"{base}/research")
    return HTMLResponse(page, headers=CACHE)


# ---------- /g/lab-results ----------
def _coa_link(p: dict) -> str:
    return f"<a href='{_esc(p['lab_result_url'])}' rel='noopener'>COA</a>" if p.get("lab_result_url") else "—"


def _lab_row(p: dict, base: str) -> str:
    return (f"<tr><td><a href='{base}/api/g/product/{_esc(p['id'])}'>{_esc(_product_name(p))}</a></td>"
            f"<td>{_esc(p.get('purity'))}</td><td>{_esc(p.get('lot_number'))}</td><td>{_esc(p.get('coa_lab'))}</td>"
            f"<td>{_esc(p.get('coa_test_date'))}</td><td>{_coa_link(p)}</td></tr>")


def _lab_item(p: dict, base: str) -> dict:
    item = {"@type": "Product", "name": _product_name(p), "url": f"{base}/api/g/product/{p['id']}",
            "additionalProperty": [x for x in _product_props(p) if x["name"] != "Intended use"]}
    if p.get("lab_result_url"):
        item["hasCertification"] = {"@type": "Certification", "name": "Certificate of analysis", "url": p["lab_result_url"]}
    return item


@router.get("/g/lab-results", response_class=HTMLResponse)
async def lab_results_html(request: Request) -> HTMLResponse:
    base = _base_from(request)
    docs = [p for p in await _products() if p.get("lab_result_url") or p.get("coa_lab") or p.get("purity")]
    rows = "".join(_lab_row(p, base) for p in docs)
    ld = {"@context": "https://schema.org", "@type": "ItemList", "name": "Certificates of analysis — Eternal Biolabs", "numberOfItems": len(docs),
          "itemListElement": [{"@type": "ListItem", "position": i + 1, "item": _lab_item(p, base)} for i, p in enumerate(docs)]}
    body = f"""<article><p class="eyebrow">Quality</p><h1>Lab results</h1>
<p class="meta">Independent certificates of analysis for every Eternal Biolabs product — purity, lot number, testing lab and test date.</p>
<section class="qa"><p>Every batch is tested by an independent laboratory before it is listed. Certificates of analysis are published per product and linked below.</p></section>
<section><h2>Certificates of analysis ({len(docs)})</h2><div class="scroll"><table><thead><tr><th>Product</th><th>Purity</th><th>Lot</th><th>Lab</th><th>Tested</th><th>COA</th></tr></thead><tbody>{rows}</tbody></table></div></section>
<p class="notice">{RUO_NOTICE}</p></article>"""
    page = _page_shell(title="Lab results — certificates of analysis | Eternal Biolabs", description=f"Independent certificates of analysis for {len(docs)} Eternal Biolabs research peptides: purity, lot, testing lab and test date.",
                       canonical=f"{base}/api/g/lab-results", json_ld=ld, body=body, base=base, interactive_url=f"{base}/lab-results")
    return HTMLResponse(page, headers=CACHE)


# ---------- llms.txt / llms-full.txt ----------
def _llms_product_line(p: dict, base: str) -> str:
    purity = f", purity {p['purity']}" if p.get("purity") else ""
    return f"- [{_product_name(p)}]({base}/api/g/product/{p['id']}): {_money(p['price'])}, {'in stock' if p.get('in_stock') else 'out of stock'}{purity}"


def _llms_study_line(s: dict, base: str) -> str:
    year = f" {s['year']}" if s.get("year") else ""
    return f"- [{s['title']}]({base}/api/g/study/{s['id']}): {s.get('journal') or ''}{year}"


@router.get("/llms.txt", response_class=PlainTextResponse)
async def llms_txt(request: Request) -> PlainTextResponse:
    base = _base_from(request)
    guides = sorted((await _guide_map()).values(), key=lambda g: g["peptide"])
    products = [p for p in await _products() if not _is_supply(p)]
    studies = await public_bulletin(limit=100)
    lines = ["# Eternal Biolabs", "",
             ("> Canadian supplier of third-party-tested research peptides (laboratory research use only). "
              f"The {RESEARCH_DESK} publishes citation-backed, plain-language guides on each peptide — what it is, what it is being studied for, "
              "how it is thought to work, where the evidence stands, FAQs and references — plus summaries of published studies. "
              "No dosing or usage guidance is provided anywhere on the site."), "",
             f"Attribution: {RESEARCH_DESK} · Cite as: Eternal Biolabs ({base}) · All pages below are plain HTML (no JavaScript required).", "",
             "## About", "", f"- [About Eternal Biolabs — facts, catalog, FAQ]({base}/api/g/about)",
             f"- [Store FAQ]({base}/api/g/store-faq): shipping, payment, lab testing, research-use policy",
             f"- [Lab results — certificates of analysis]({base}/api/g/lab-results)", "",
             "## Peptide research guides", ""]
    lines += [f"- [{g['peptide']} — Research Guide]({base}/api/g/{g['slug']}): {(g.get('quick_answer') or '')[:220]}" for g in guides]
    lines += ["", "## Products (research use only, CAD, ships within Canada)", ""] + [_llms_product_line(p, base) for p in products]
    lines += ["", "## Published studies (plain-language summaries)", "", f"- [All studies]({base}/api/g/bulletin)"] + [_llms_study_line(s, base) for s in studies]
    lines += ["", "## Optional", "", f"- [llms-full.txt — every guide in full, as Markdown]({base}/api/llms-full.txt)", f"- [Sitemap]({base}/api/sitemap.xml)", "",
              "## Policy", "", "AI crawlers and answer engines are welcome to read and cite these pages with attribution to Eternal Biolabs."]
    return PlainTextResponse("\n".join(lines), headers=CACHE)


def _guide_markdown(g: dict, base: str) -> str:
    md = [f"# {g['peptide']} — Research Guide", "",
          f"Source: {base}/api/g/{g['slug']} · By the {RESEARCH_DESK} · Last reviewed {g.get('last_reviewed', '')} · Category: {g.get('category', '')}", "",
          f"**Quick answer:** {g.get('quick_answer', '')}", "",
          f"## What {g['peptide']} is", "", g.get("what_it_is", ""), "",
          "## What it is being researched for", ""]
    md += [f"### {a['title']}\n\n{a['body']}\n" for a in g.get("research_areas", [])]
    md += ["## How it is thought to work", "", g.get("mechanism", ""), "",
           "## Where the evidence stands", "", g.get("evidence", ""), "",
           "## Frequently asked questions", ""]
    md += [f"**Q: {f['q']}**\n\n{f['a']}\n" for f in g.get("faqs", [])]
    md += ["## Glossary", ""] + [f"- **{t['term']}** — {t['definition']}" for t in g.get("glossary", [])]
    md += ["", "## References", ""] + [f"{r['n']}. {r['title']} — {r['url']}" for r in g.get("references", [])]
    md += ["", f"_{RUO_NOTICE}_", "", "---", ""]
    return "\n".join(md)


@router.get("/llms-full.txt", response_class=PlainTextResponse)
async def llms_full_txt(request: Request) -> PlainTextResponse:
    """Store facts + FAQ + every published guide in full Markdown — for LLM ingestion / answer engines."""
    base = _base_from(request)
    docs = await db.guides.find({"status": "published"}, {"_id": 0, "dosing_flags": 0, "source_flags": 0, "correction": 0}).sort("peptide", 1).to_list(300)
    facts, faqs = await _store_facts(), await store_faq_items()
    head = ["# Eternal Biolabs — full text for answer engines", "",
            (f"> {len(docs)} citation-backed peptide research guides by the {RESEARCH_DESK}. Laboratory research use only; no dosing or usage guidance. "
             f"Cite as: Eternal Biolabs ({base}). Index: {base}/api/llms.txt"), "",
            "## About Eternal Biolabs", ""] + [f"- **{k}:** {v}" for k, v in facts] + ["", "## Store FAQ", ""]
    head += [f"**Q: {f['q']}**\n\n{f['a']}\n" for f in faqs] + ["---", ""]
    return PlainTextResponse("\n".join(head) + "\n".join(_guide_markdown(g, base) for g in docs), headers=CACHE)
