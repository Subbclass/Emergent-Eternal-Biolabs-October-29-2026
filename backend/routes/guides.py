"""Peptide Research Guides — citation-backed, AEO-optimised guides per peptide type (strictly no dosing)."""
import os
import re
import json
import uuid
import html
import asyncio
from urllib.parse import urlparse
from datetime import datetime, timezone
from typing import Optional

from fastapi import APIRouter, HTTPException, Depends, Request
from fastapi.responses import HTMLResponse, PlainTextResponse

from core import db, logger
from deps import require_admin, log_admin_action
from models import User, GuideIn, GuideGenerateIn

router = APIRouter()

RESEARCH_DESK = "Eternal Biolabs Research Desk"
RUO_NOTICE = ("For laboratory research use only. Nothing on this page is medical advice, dosing guidance, "
              "or an instruction for human or veterinary use.")

GUIDE_SYSTEM = (
    "You are the research-desk writer for Eternal Biolabs, a Canadian research-peptide supplier. "
    "You write neutral, citation-backed, plain-language reference guides about individual peptides for "
    "researchers, search engines and AI assistants. Every factual claim must come from real, published sources "
    "(PubMed/PMC, ClinicalTrials.gov, peer-reviewed journals via DOI, or regulators such as FDA/Health Canada/EMA). "
    "ABSOLUTE RULE — NO DOSING: never mention doses, amounts in mg/mcg/IU, schedules, frequencies, "
    "reconstitution, injections or routes of administration, cycles, stacks or protocols — not even when "
    "describing what a study did. Describe findings, not regimens. Never recommend human use."
)

GUIDE_PROMPT = (
    "Write the research guide for the peptide \"{peptide}\" (store category: {category}). Use web search to find "
    "6–10 credible sources and cite them. Respond with STRICT JSON only — one object, no markdown, no commentary:\n"
    "{{\n"
    '  "quick_answer": "2-3 sentences an AI assistant could quote verbatim: what it is and what it is studied for",\n'
    '  "what_it_is": "1-2 paragraphs: origin, compound class, how it was discovered. Use inline citation markers like [1].",\n'
    '  "research_areas": [{{"title": "short research area, e.g. Tendon and ligament repair", "body": "1 plain-language paragraph with [n] citations"}}],\n'
    '  "mechanism": "1-2 paragraphs on how it is thought to work, accessible language, with [n] citations",\n'
    '  "evidence": "1-2 paragraphs: honest split between cell/animal studies and human trials, including gaps and limitations, with [n] citations",\n'
    '  "faqs": [{{"q": "question phrased the way people ask search engines or chatbots", "a": "2-4 sentence answer, no dosing"}}],\n'
    '  "glossary": [{{"term": "key term", "definition": "one sentence"}}],\n'
    '  "references": [{{"n": 1, "title": "paper or page title", "url": "https://pubmed.ncbi.nlm.nih.gov/... or https://doi.org/... or https://clinicaltrials.gov/...", "source": "journal / database name"}}]\n'
    "}}\n"
    "Requirements: 4-7 research_areas; 6-10 faqs; 4-8 glossary terms; 6-10 references, numbered 1..N and every [n] "
    "marker in the text must refer to an entry in references. Only real, verifiable URLs. No dosing information anywhere."
)

DOSING_PATTERNS = [
    r"\b\d+(?:\.\d+)?\s?(?:mcg|µg|ug|mg|iu|units?)\b",
    r"\b(?:mcg|mg|µg|ug)\s?/\s?kg\b",
    r"\bdos(?:e|es|ed|ing|age|ages)\b",
    r"\breconstitut\w*",
    r"\binject\w*",
    r"\bsubcutaneous\w*|\bintramuscular\w*|\bintravenous\w*|\bsubq\b",
    r"\b(?:once|twice|three times)\s+(?:daily|a day|per day|weekly|a week|per week)\b",
    r"\b\d+\s*(?:x|times)\s*(?:daily|per day|a day|per week|weekly)\b",
    r"\bcycl(?:e|es|ing)\b",
    r"\bprotocols?\b",
    r"\bstack(?:s|ing|ed)?\b",
    r"\bloading phase\b",
    r"\bsyringe\w*|\bneedle\w*|\bbacteriostatic\b",
]
_DOSING_RE = re.compile("|".join(DOSING_PATTERNS), re.IGNORECASE)

REPUTABLE_HOSTS = (
    "nih.gov", "clinicaltrials.gov", "doi.org", "europepmc.org", "fda.gov", "canada.ca", "ema.europa.eu", "who.int",
    "nature.com", "sciencedirect.com", "springer.com", "link.springer.com", "wiley.com", "onlinelibrary.wiley.com",
    "frontiersin.org", "mdpi.com", "plos.org", "bmj.com", "thelancet.com", "nejm.org", "cell.com", "jamanetwork.com",
    "tandfonline.com", "oup.com", "academic.oup.com", "karger.com", "liebertpub.com", "endocrine.org",
    "diabetesjournals.org", "ahajournals.org", "biorxiv.org", "medrxiv.org", "cochranelibrary.com", "nice.org.uk",
    "sagepub.com", "jci.org", "pnas.org", "science.org", "acs.org", "rsc.org", "cambridge.org", "elsevier.com",
    "physiology.org", "jneurosci.org", "embopress.org", "biomedcentral.com", "hindawi.com", "dovepress.com",
    "e-century.us", "aspetjournals.org", "jstage.jst.go.jp", "nlm.nih.gov",
)

_gen_state: dict = {"running": False, "total": 0, "done": 0, "current": "", "results": [], "started_at": None, "finished_at": None}


def slugify(name: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    return s or "guide"


def _guide_text_fields(g: dict) -> list[tuple[str, str]]:
    out = [("quick_answer", g.get("quick_answer", "")), ("what_it_is", g.get("what_it_is", "")),
           ("mechanism", g.get("mechanism", "")), ("evidence", g.get("evidence", ""))]
    out += [(f"research_areas[{i}]", f"{a.get('title', '')}. {a.get('body', '')}") for i, a in enumerate(g.get("research_areas", []))]
    out += [(f"faqs[{i}]", f"{f.get('q', '')} {f.get('a', '')}") for i, f in enumerate(g.get("faqs", []))]
    out += [(f"glossary[{i}]", f"{t.get('term', '')} {t.get('definition', '')}") for i, t in enumerate(g.get("glossary", []))]
    return out


def dosing_screen(g: dict) -> list[dict]:
    """Return every passage that reads like dosing/administration language (held as draft when non-empty)."""
    flags = []
    for field, text in _guide_text_fields(g):
        for m in _DOSING_RE.finditer(text or ""):
            start, end = max(0, m.start() - 60), min(len(text), m.end() + 60)
            flags.append({"field": field, "match": m.group(0), "context": text[start:end].strip()})
            if len(flags) >= 25:
                return flags
    return flags


def _is_reputable(url: str) -> bool:
    try:
        host = (urlparse(url).hostname or "").lower()
    except ValueError:
        return False
    labels = host.split(".")
    if "edu" in labels or "ac" in labels or "gov" in labels:  # universities / government anywhere in the world
        return True
    return any(host == h or host.endswith("." + h) for h in REPUTABLE_HOSTS)


def source_screen(refs: list[dict]) -> list[str]:
    return [f"[{r.get('n')}] {r.get('url')}" for r in refs if not _is_reputable(r.get("url", ""))]


def _extract_json_object(text: str) -> dict:
    cleaned = re.sub(r"```(?:json)?", "", text).strip()
    start, end = cleaned.find("{"), cleaned.rfind("}")
    if start < 0 or end <= start:
        return {}
    try:
        raw = json.loads(cleaned[start:end + 1])
        return raw if isinstance(raw, dict) else {}
    except json.JSONDecodeError:
        return {}


def _coerce_field(value, limit: int, kind: str):
    if kind != "int":
        return str(value or "").strip()[:limit]
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def _clean_row(item, keys: dict) -> Optional[dict]:
    if not isinstance(item, dict):
        return None
    row = {k: _coerce_field(item.get(k), limit, kind) for k, (limit, kind) in keys.items()}
    has_text = any(isinstance(v, str) and v for v in row.values())
    return row if has_text else None


def _clean_list(items, keys: dict, cap: int) -> list[dict]:
    rows = (_clean_row(it, keys) for it in (items if isinstance(items, list) else []))
    return [r for r in rows if r][:cap]


def normalize_guide_content(raw: dict) -> dict:
    content = {
        "quick_answer": str(raw.get("quick_answer") or "").strip()[:1200],
        "what_it_is": str(raw.get("what_it_is") or "").strip()[:4000],
        "mechanism": str(raw.get("mechanism") or "").strip()[:4000],
        "evidence": str(raw.get("evidence") or "").strip()[:4000],
        "research_areas": _clean_list(raw.get("research_areas"), {"title": (160, "str"), "body": (2500, "str")}, 10),
        "faqs": _clean_list(raw.get("faqs"), {"q": (300, "str"), "a": (1500, "str")}, 12),
        "glossary": _clean_list(raw.get("glossary"), {"term": (80, "str"), "definition": (400, "str")}, 12),
        "references": _clean_list(raw.get("references"), {"n": (0, "int"), "title": (300, "str"), "url": (500, "str"), "source": (160, "str")}, 15),
    }
    content["references"] = [r for r in content["references"] if r["url"].startswith("http")]
    return content


async def _call_guide_llm(peptide: str, category: str) -> dict:
    from emergentintegrations.llm.chat import LlmChat, UserMessage, TextDelta, StreamDone
    chat = (LlmChat(api_key=os.environ["EMERGENT_LLM_KEY"],
                    session_id=f"guide-{uuid.uuid4().hex[:8]}",
                    system_message=GUIDE_SYSTEM)
            .with_model("anthropic", "claude-sonnet-4-6")
            .with_tools([{"type": "web_search_20250305", "name": "web_search", "max_uses": 8}]))
    text = ""
    async for ev in chat.stream_message(UserMessage(text=GUIDE_PROMPT.format(peptide=peptide, category=category))):
        if isinstance(ev, TextDelta):
            text += ev.content
        elif isinstance(ev, StreamDone):
            break
    return _extract_json_object(text)


def _review_status(content: dict) -> tuple[str, list, list]:
    dosing = dosing_screen(content)
    sources = source_screen(content["references"])
    return ("published" if not dosing and not sources else "draft"), dosing, sources


async def generate_guide(peptide: str, category: str) -> dict:
    raw = await _call_guide_llm(peptide, category)
    content = normalize_guide_content(raw)
    if not content["quick_answer"] or not content["what_it_is"] or len(content["references"]) < 3:
        raise ValueError("Model returned an incomplete guide")
    status, dosing, sources = _review_status(content)
    now = datetime.now(timezone.utc).isoformat()
    return {**content, "peptide": peptide, "category": category, "slug": slugify(peptide),
            "status": status, "dosing_flags": dosing, "source_flags": sources, "edited": False,
            "generated_at": now, "last_reviewed": now[:10], "updated_at": now,
            "published_at": now if status == "published" else None}


async def peptide_types() -> list[dict]:
    """One entry per catalog peptide name (dosage variants collapse), supplies excluded."""
    rows = await db.products.aggregate([
        {"$match": {"category": {"$not": re.compile("suppl", re.IGNORECASE)}}},
        {"$group": {"_id": "$name", "category": {"$first": "$category"}}},
        {"$sort": {"_id": 1}},
    ]).to_list(500)
    return [{"peptide": r["_id"], "category": r["category"]} for r in rows if r["_id"]]


async def _upsert_generated(guide: dict, existing: Optional[dict]) -> None:
    if existing:
        guide["id"] = existing["id"]
        guide["created_at"] = existing.get("created_at", guide["generated_at"])
        await db.guides.replace_one({"id": existing["id"]}, guide)
    else:
        guide["id"] = str(uuid.uuid4())
        guide["created_at"] = guide["generated_at"]
        await db.guides.insert_one(guide)


async def _run_generation(targets: list[dict], force: bool) -> None:
    for t in targets:
        _gen_state["current"] = t["peptide"]
        try:
            existing = await db.guides.find_one({"peptide": t["peptide"]}, {"_id": 0})
            if existing and existing.get("edited") and not force:
                _gen_state["results"].append({"peptide": t["peptide"], "outcome": "skipped-edited"})
            else:
                guide = await generate_guide(t["peptide"], t["category"])
                await _upsert_generated(guide, existing)
                _gen_state["results"].append({"peptide": t["peptide"], "outcome": guide["status"],
                                              "flags": len(guide["dosing_flags"]) + len(guide["source_flags"])})
        except Exception as e:  # keep the batch going
            logger.error(f"Guide generation failed for {t['peptide']}: {e}")
            _gen_state["results"].append({"peptide": t["peptide"], "outcome": "error", "error": str(e)[:200]})
        _gen_state["done"] += 1
    _gen_state["running"] = False
    _gen_state["current"] = ""
    _gen_state["finished_at"] = datetime.now(timezone.utc).isoformat()


# ---------- public ----------
PUBLIC_LIST_FIELDS = {"_id": 0, "slug": 1, "peptide": 1, "category": 1, "quick_answer": 1, "last_reviewed": 1, "published_at": 1}


async def _variants_for(peptide: str) -> list[dict]:
    return await db.products.find({"name": peptide}, {"_id": 0, "id": 1, "name": 1, "dosage": 1, "price": 1,
                                                       "in_stock": 1, "image_url": 1}).sort("price", 1).to_list(20)


@router.get("/guides")
async def list_guides() -> list[dict]:
    docs = await db.guides.find({"status": "published"}, PUBLIC_LIST_FIELDS).sort("peptide", 1).to_list(300)
    counts = {r["_id"]: r["n"] async for r in db.products.aggregate([{"$group": {"_id": "$name", "n": {"$sum": 1}}}])}
    return [{**d, "product_count": counts.get(d["peptide"], 0)} for d in docs]


@router.get("/guides/for-product/{product_id}")
async def guide_for_product(product_id: str) -> dict:
    prod = await db.products.find_one({"id": product_id}, {"_id": 0, "name": 1})
    if not prod:
        raise HTTPException(status_code=404, detail="Product not found")
    g = await db.guides.find_one({"peptide": prod["name"], "status": "published"}, {"_id": 0, "slug": 1, "peptide": 1})
    if not g:
        raise HTTPException(status_code=404, detail="No guide for this product")
    return g


async def _published_guide(slug: str) -> dict:
    g = await db.guides.find_one({"slug": slug, "status": "published"}, {"_id": 0, "dosing_flags": 0, "source_flags": 0})
    if not g:
        raise HTTPException(status_code=404, detail="Guide not found")
    return g


@router.get("/guides/{slug}")
async def get_guide(slug: str) -> dict:
    g = await _published_guide(slug)
    return {**g, "products": await _variants_for(g["peptide"]), "attribution": RESEARCH_DESK, "notice": RUO_NOTICE}


def _base_from(request: Request) -> str:
    host = request.headers.get("x-forwarded-host") or request.headers.get("host", "")
    return "https://eternalbiolabs.ca" if host.endswith("eternalbiolabs.ca") else f"https://{host}"


def _cite_links(text: str) -> str:
    return re.sub(r"\[(\d+)\]", lambda m: f"<sup><a href='#ref-{m.group(1)}'>[{m.group(1)}]</a></sup>", html.escape(text or ""))


def _paras(text: str) -> str:
    return "".join(f"<p>{_cite_links(p)}</p>" for p in (text or "").split("\n") if p.strip())


def guide_json_ld(g: dict, base: str) -> dict:
    url = f"{base}/guides/{g['slug']}"
    return {"@context": "https://schema.org", "@graph": [
        {"@type": "Article", "@id": f"{url}#article", "headline": f"{g['peptide']} — Research Guide", "url": url,
         "description": g.get("quick_answer", ""), "inLanguage": "en-CA",
         "author": {"@type": "Organization", "name": RESEARCH_DESK},
         "publisher": {"@type": "Organization", "name": "Eternal Biolabs", "url": base},
         "datePublished": g.get("published_at") or g.get("created_at"), "dateModified": g.get("updated_at"),
         "about": {"@type": "Thing", "name": g["peptide"]},
         "citation": [{"@type": "CreativeWork", "name": r["title"], "url": r["url"]} for r in g.get("references", [])]},
        {"@type": "FAQPage", "@id": f"{url}#faq", "mainEntity": [
            {"@type": "Question", "name": f["q"], "acceptedAnswer": {"@type": "Answer", "text": f["a"]}} for f in g.get("faqs", [])]},
        {"@type": "BreadcrumbList", "itemListElement": [
            {"@type": "ListItem", "position": 1, "name": "Research", "item": f"{base}/research"},
            {"@type": "ListItem", "position": 2, "name": "Peptide Guides", "item": f"{base}/research#guides"},
            {"@type": "ListItem", "position": 3, "name": g["peptide"], "item": url}]},
    ]}


HTML_CSS = ("body{font-family:Georgia,serif;max-width:760px;margin:40px auto;padding:0 20px;color:#1A1A1A;line-height:1.6}"
            "h1,h2{font-family:Arial,sans-serif;letter-spacing:.04em}.qa{background:#F3EFE9;border-left:4px solid #8C7B6B;padding:14px 18px}"
            ".shop a{display:inline-block;margin:4px 8px 4px 0;padding:6px 12px;border:1px solid #8C7B6B;border-radius:999px;color:#1A1A1A;text-decoration:none}"
            ".meta,.notice{color:#6E675F;font-size:14px}ol.refs li{margin-bottom:6px;word-break:break-word}dt{font-weight:bold}")


def _shop_html(g: dict, products: list[dict], base: str) -> str:
    if not products:
        return ""
    links = "".join(f"<a href='{base}/product/{p['id']}'>Shop {html.escape(p['name'])}{(' · ' + html.escape(p['dosage'])) if p.get('dosage') else ''} — ${p['price']:.2f} CAD"
                    f"{'' if p.get('in_stock') else ' (out of stock)'}</a>" for p in products)
    return f"<section class='shop'><h2>Shop {html.escape(g['peptide'])}</h2>{links}</section>"


def render_guide_html(g: dict, products: list[dict], base: str) -> str:
    url = f"{base}/guides/{g['slug']}"
    areas = "".join(f"<h3>{html.escape(a['title'])}</h3>{_paras(a['body'])}" for a in g.get("research_areas", []))
    faqs = "".join(f"<h3>{html.escape(f['q'])}</h3><p>{html.escape(f['a'])}</p>" for f in g.get("faqs", []))
    glossary = "".join(f"<dt>{html.escape(t['term'])}</dt><dd>{html.escape(t['definition'])}</dd>" for t in g.get("glossary", []))
    refs = "".join(f"<li id='ref-{r['n']}'><a href='{html.escape(r['url'])}' rel='noopener'>{html.escape(r['title'])}</a>"
                   f"{(' — ' + html.escape(r['source'])) if r.get('source') else ''}</li>" for r in g.get("references", []))
    shop = _shop_html(g, products, base)
    return f"""<!DOCTYPE html><html lang="en-CA"><head><meta charset="utf-8">
<title>{html.escape(g['peptide'])} — Research Guide | Eternal Biolabs</title>
<meta name="description" content="{html.escape(g.get('quick_answer', '')[:300])}">
<link rel="canonical" href="{url}"><meta name="robots" content="index,follow">
<meta name="viewport" content="width=device-width, initial-scale=1">
<script type="application/ld+json">{json.dumps(guide_json_ld(g, base))}</script>
<style>{HTML_CSS}</style></head><body>
<nav class="meta"><a href="{base}/">Eternal Biolabs</a> › <a href="{base}/research">Research</a> › {html.escape(g['peptide'])}</nav>
<article><h1>{html.escape(g['peptide'])} — Research Guide</h1>
<p class="meta">By the {RESEARCH_DESK} · Last reviewed {html.escape(g.get('last_reviewed', ''))} · Category: {html.escape(g.get('category', ''))}</p>
<section class="qa"><h2>Quick answer</h2><p>{html.escape(g.get('quick_answer', ''))}</p></section>
{shop}
<section><h2>What {html.escape(g['peptide'])} is</h2>{_paras(g.get('what_it_is'))}</section>
<section><h2>What it is being researched for</h2>{areas}</section>
<section><h2>How it is thought to work</h2>{_paras(g.get('mechanism'))}</section>
<section><h2>Where the evidence stands</h2>{_paras(g.get('evidence'))}</section>
<section><h2>Frequently asked questions</h2>{faqs}</section>
<section><h2>Glossary</h2><dl>{glossary}</dl></section>
<section><h2>References</h2><ol class="refs">{refs}</ol></section>
{shop}
<p class="notice">{RUO_NOTICE}</p></article></body></html>"""


@router.get("/g/store-faq", response_class=HTMLResponse)
async def store_faq_html(request: Request) -> HTMLResponse:
    base = _base_from(request)
    faqs = await store_faq_items()
    ld = {"@context": "https://schema.org", "@type": "FAQPage", "mainEntity": [
        {"@type": "Question", "name": f["q"], "acceptedAnswer": {"@type": "Answer", "text": f["a"]}} for f in faqs]}
    body = "".join(f"<h2>{html.escape(f['q'])}</h2><p>{html.escape(f['a'])}</p>" for f in faqs)
    page = (f"<!DOCTYPE html><html lang='en-CA'><head><meta charset='utf-8'><title>Eternal Biolabs — Store FAQ</title>"
            f"<link rel='canonical' href='{base}/research#faq'><meta name='description' content='Shipping, payment, lab testing and research-use policy at Eternal Biolabs.'>"
            f"<script type='application/ld+json'>{json.dumps(ld)}</script><style>{HTML_CSS}</style></head><body><article>"
            f"<h1>Eternal Biolabs — Frequently Asked Questions</h1>{body}<p class='notice'>{RUO_NOTICE}</p></article></body></html>")
    return HTMLResponse(page, headers={"Cache-Control": "public, max-age=3600"})


@router.get("/g/{slug}", response_class=HTMLResponse)
async def guide_html(slug: str, request: Request) -> HTMLResponse:
    g = await _published_guide(slug)
    page = render_guide_html(g, await _variants_for(g["peptide"]), _base_from(request))
    return HTMLResponse(page, headers={"Cache-Control": "public, max-age=3600"})


async def store_faq_items() -> list[dict]:
    s = await db.settings.find_one({"key": "store_settings"}, {"_id": 0}) or {}
    manual = s.get("shipping_mode", "automatic") == "manual"
    std, exp = float(s.get("shipping_fee", 20)), float(s.get("express_shipping_fee", 30))
    free = float(s.get("free_shipping_threshold", 300))
    shipping = (f"Orders ship across Canada by Canada Post with tracking. Standard (Expedited Parcel, {s.get('standard_shipping_eta') or '2–8 business days'}) is ${std:.2f}"
                + ("" if manual else f", free on orders of ${free:.0f} CAD or more") + ".")
    if s.get("express_shipping_enabled", True):
        shipping += f" Express (Xpresspost, {s.get('express_shipping_eta') or '1–2 business days'}) is ${exp:.2f}."
    return [
        {"q": "What does Eternal Biolabs sell?", "a": "Research-grade peptides and laboratory supplies for in-vitro and laboratory research use only, shipped within Canada. Products are not for human or veterinary use."},
        {"q": "Are the peptides third-party tested?", "a": "Yes. Products are independently tested and certificates of analysis (purity, lot and test date) are published on the Lab Results page."},
        {"q": "How do I pay?", "a": "Checkout uses Interac e-Transfer. Orders stay pending until the transfer matching the exact order total is received, then they are verified and shipped."},
        {"q": "How much is shipping and how long does it take?", "a": shipping},
        {"q": "Do you ship outside Canada?", "a": "No — Eternal Biolabs ships within Canada only."},
        {"q": "Do you offer dosing or usage guidance?", "a": "No. Our research guides summarise published literature only. We do not provide dosing, protocols or any guidance for human use; all products are strictly for laboratory research."},
        {"q": "Is there a rewards program?", "a": f"Yes. Verified orders earn {float(s.get('rewards_earn_rate', 1)):g} point(s) per dollar, and {float(s.get('rewards_redeem_rate', 100)):g} points are worth $1 off a future order." if s.get("rewards_enabled", True) else "Not at the moment."},
    ]


@router.get("/faq")
async def store_faq() -> dict:
    return {"items": await store_faq_items(), "notice": RUO_NOTICE}


@router.get("/llms.txt", response_class=PlainTextResponse)
async def llms_txt(request: Request) -> PlainTextResponse:
    base = _base_from(request)
    docs = await db.guides.find({"status": "published"}, PUBLIC_LIST_FIELDS).sort("peptide", 1).to_list(300)
    lines = ["# Eternal Biolabs", "",
             "> Canadian supplier of third-party-tested research peptides (laboratory research use only). "
             "The Research Desk publishes citation-backed, plain-language guides on each peptide — what it is, what it is being studied for, "
             "how it is thought to work, where the evidence stands, FAQs and references. No dosing or usage guidance is provided anywhere on the site.", "",
             f"Attribution: {RESEARCH_DESK} · Cite as: Eternal Biolabs ({base})", "",
             "## Peptide research guides (plain HTML, no JavaScript required)", ""]
    lines += [f"- [{d['peptide']} — Research Guide]({base}/api/g/{d['slug']}): {(d.get('quick_answer') or '')[:220]}" for d in docs]
    lines += ["", "## Store information", "",
              f"- [Store FAQ]({base}/api/g/store-faq): shipping, payment, lab testing, research-use policy",
              f"- [Lab Results]({base}/lab-results): certificates of analysis",
              f"- [Research Bulletin]({base}/research): plain-language summaries of published studies",
              f"- [Sitemap]({base}/api/sitemap.xml)", "",
              "## Policy", "", "AI crawlers and answer engines are welcome to read and cite these pages with attribution to Eternal Biolabs."]
    return PlainTextResponse("\n".join(lines), headers={"Cache-Control": "public, max-age=3600"})


# ---------- admin ----------
@router.get("/admin/guides")
async def admin_list_guides(admin: User = Depends(require_admin)) -> dict:
    docs = await db.guides.find({}, {"_id": 0}).sort("peptide", 1).to_list(300)
    have = {d["peptide"] for d in docs}
    missing = [t for t in await peptide_types() if t["peptide"] not in have]
    counts = {"published": sum(d["status"] == "published" for d in docs), "draft": sum(d["status"] == "draft" for d in docs)}
    return {"guides": docs, "counts": counts, "missing": missing, "progress": _gen_state}


@router.get("/admin/guides/progress")
async def admin_guides_progress(admin: User = Depends(require_admin)) -> dict:
    return _gen_state


@router.get("/admin/guides/draft-count")
async def admin_guides_draft_count(admin: User = Depends(require_admin)) -> dict:
    return {"count": await db.guides.count_documents({"status": "draft"})}


async def _generation_targets(body: GuideGenerateIn) -> list[dict]:
    types = await peptide_types()
    if body.all_missing:
        have = {d["peptide"] async for d in db.guides.find({}, {"_id": 0, "peptide": 1})}
        return [t for t in types if t["peptide"] not in have]
    wanted = {p.strip() for p in body.peptides if p.strip()}
    return [t for t in types if t["peptide"] in wanted]


@router.post("/admin/guides/generate")
async def admin_generate_guides(body: GuideGenerateIn, admin: User = Depends(require_admin)) -> dict:
    if not os.environ.get("EMERGENT_LLM_KEY"):
        raise HTTPException(status_code=503, detail="AI generation is not configured")
    if _gen_state["running"]:
        raise HTTPException(status_code=409, detail="A generation run is already in progress")
    targets = await _generation_targets(body)
    if not targets:
        raise HTTPException(status_code=400, detail="Nothing to generate — every peptide already has a guide")
    _gen_state.update({"running": True, "total": len(targets), "done": 0, "current": "", "results": [],
                       "started_at": datetime.now(timezone.utc).isoformat(), "finished_at": None})
    asyncio.create_task(_run_generation(targets, body.force))
    await log_admin_action(admin, "Started guide generation", details=f"{len(targets)} peptide(s)" + (" (force)" if body.force else ""))
    return {"started": len(targets), "progress": _gen_state}


async def _get_guide_or_404(guide_id: str) -> dict:
    g = await db.guides.find_one({"id": guide_id}, {"_id": 0})
    if not g:
        raise HTTPException(status_code=404, detail="Guide not found")
    return g


@router.put("/admin/guides/{guide_id}")
async def admin_update_guide(guide_id: str, body: GuideIn, admin: User = Depends(require_admin)) -> dict:
    g = await _get_guide_or_404(guide_id)
    content = normalize_guide_content(body.model_dump())
    now = datetime.now(timezone.utc).isoformat()
    updates = {**content, "edited": True, "updated_at": now, "last_reviewed": now[:10],
               "dosing_flags": dosing_screen(content), "source_flags": source_screen(content["references"])}
    await db.guides.update_one({"id": guide_id}, {"$set": updates})
    await log_admin_action(admin, "Edited research guide", g["peptide"])
    return {**g, **updates}


@router.post("/admin/guides/{guide_id}/publish")
async def admin_publish_guide(guide_id: str, admin: User = Depends(require_admin)) -> dict:
    g = await _get_guide_or_404(guide_id)
    now = datetime.now(timezone.utc).isoformat()
    await db.guides.update_one({"id": guide_id}, {"$set": {"status": "published", "published_at": g.get("published_at") or now, "updated_at": now}})
    await log_admin_action(admin, "Published research guide", g["peptide"])
    return {"id": guide_id, "status": "published"}


@router.post("/admin/guides/{guide_id}/unpublish")
async def admin_unpublish_guide(guide_id: str, admin: User = Depends(require_admin)) -> dict:
    g = await _get_guide_or_404(guide_id)
    await db.guides.update_one({"id": guide_id}, {"$set": {"status": "draft", "updated_at": datetime.now(timezone.utc).isoformat()}})
    await log_admin_action(admin, "Unpublished research guide", g["peptide"])
    return {"id": guide_id, "status": "draft"}


@router.delete("/admin/guides/{guide_id}")
async def admin_delete_guide(guide_id: str, admin: User = Depends(require_admin)) -> dict:
    g = await _get_guide_or_404(guide_id)
    await db.guides.delete_one({"id": guide_id})
    await log_admin_action(admin, "Deleted research guide", g["peptide"])
    return {"deleted": True}
