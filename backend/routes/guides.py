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
from fastapi.responses import HTMLResponse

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
    "reconstitution, injections or routes of administration (oral, intravenous, subcutaneous, injectable…), cycles, stacks or protocols — "
    "not even when describing what a study did. Say 'a Phase I safety study in healthy volunteers found it well tolerated' "
    "rather than naming routes, dose levels or 'dose-limiting' findings. Describe findings, not regimens. Never recommend human use. "
    "SOURCES: cite only primary literature and regulators — PubMed/PMC, DOI links, ClinicalTrials.gov, FDA/Health Canada/EMA. "
    "Never cite Wikipedia, vendor or supplement sites, blogs, forums or news articles."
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
    r"\bsubcutaneous\w*|\bintramuscular\w*|\bintravenous\w*|\bsubq\b|\bintranasal\w*|\btransdermal\w*|\btopical\w*|\binhal\w*",
    r"\boral(?:ly)?\s+(?:administ\w*|deliver\w*|formulat\w*|rout\w*|intake|bioavailab\w*)\b|\broutes? of administration\b",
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
_gen_tasks: set[asyncio.Task] = set()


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


def _hostname(url: str) -> str:
    try:
        return (urlparse(url).hostname or "").lower()
    except ValueError:
        return ""


def _is_reputable(url: str) -> bool:
    host = _hostname(url)
    if not host:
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


def _coerce_field(value: object, limit: int, kind: str) -> str | int:
    if kind != "int":
        return str(value or "").strip()[:limit]
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def _clean_row(item: object, keys: dict) -> Optional[dict]:
    if not isinstance(item, dict):
        return None
    row = {k: _coerce_field(item.get(k), limit, kind) for k, (limit, kind) in keys.items()}
    has_text = any(isinstance(v, str) and v for v in row.values())
    return row if has_text else None


def _clean_list(items: object, keys: dict, cap: int) -> list[dict]:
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


# ---------- self-correction pass (one automatic rewrite of flagged passages; the screen stays the final gate) ----------
CORRECTION_SYSTEM = (
    "You are a compliance editor for a research-peptide reference guide written for laboratory researchers. "
    "You receive a JSON object: each key is a passage path, each value has 'text' and 'must_remove' — the exact words that "
    "tripped the compliance screen. Rewrite each passage so it contains NONE of the must_remove terms (or variants of them) and "
    "no other dosing, amounts (mg/mcg/IU), schedules, frequencies, routes/forms of administration (oral, intravenous, "
    "subcutaneous, topical, nasal, injectable, ophthalmic solution…), reconstitution, injections, cycles, stacks, protocols or "
    "'dose-limiting' language — not even when describing what a study did. Replace them with neutral wording about the study "
    "and its findings (e.g. 'a Phase III trial in neurotrophic keratopathy patients', 'a Phase I study in healthy volunteers "
    "found it well tolerated'). Keep the scientific meaning, tone and approximate length. Keep every citation marker such as [3] "
    "exactly where it is. Do not add new claims, numbers or citations. Return ONLY a JSON object mapping each input key to its "
    "rewritten text (a plain string)."
)
_LIST_SUBFIELDS = (("research_areas", ("title", "body")), ("faqs", ("q", "a")), ("glossary", ("term", "definition")))
_PATH_RE = re.compile(r"^(\w+)(?:\[(\d+)\]\.(\w+))?$")


def _flag_entry(text: str) -> Optional[dict]:
    hits = sorted({m.group(0) for m in _DOSING_RE.finditer(text or "")}, key=str.lower)
    return {"text": text, "must_remove": hits} if hits else None


def _flagged_paths(content: dict) -> dict[str, dict]:
    """Exact sub-fields that trip the dosing screen → {path: {text, must_remove}}."""
    paths = {}
    for k in ("quick_answer", "what_it_is", "mechanism", "evidence"):
        if entry := _flag_entry(content.get(k) or ""):
            paths[k] = entry
    for list_key, subkeys in _LIST_SUBFIELDS:
        for i, row in enumerate(content.get(list_key, [])):
            for sk in subkeys:
                if entry := _flag_entry(row.get(sk) or ""):
                    paths[f"{list_key}[{i}].{sk}"] = entry
    return paths


def _apply_rewrites(content: dict, rewrites: dict) -> list[str]:
    applied = []
    list_subfields = dict(_LIST_SUBFIELDS)
    for path, text in rewrites.items():
        m = _PATH_RE.match(str(path))
        if not m or not isinstance(text, str) or not text.strip():
            continue
        key, idx, sub = m.groups()
        if not idx and key in ("quick_answer", "what_it_is", "mechanism", "evidence"):
            content[key] = text.strip()
            applied.append(path)
        elif idx and sub in list_subfields.get(key, ()) and int(idx) < len(content.get(key, [])):
            content[key][int(idx)][sub] = text.strip()
            applied.append(path)
    return applied


def _strip_markers(content: dict, marker: re.Pattern) -> None:
    for k in ("quick_answer", "what_it_is", "mechanism", "evidence"):
        content[k] = marker.sub("", content.get(k, ""))
    for list_key, subkeys in _LIST_SUBFIELDS:
        for row in content.get(list_key, []):
            row.update({sk: marker.sub("", row.get(sk, "")) for sk in subkeys})


def _drop_flagged_sources(content: dict, source_flags: list[str]) -> list[int]:
    """Remove unrecognised references and their [n] markers (only called when ≥3 reputable references remain)."""
    bad_ns = sorted({int(m.group(1)) for s in source_flags if (m := re.match(r"\[(\d+)\]", s))})
    if not bad_ns:
        return []
    content["references"] = [r for r in content["references"] if r.get("n") not in bad_ns]
    alternatives = "|".join(map(str, bad_ns))
    _strip_markers(content, re.compile(rf"\s?\[(?:{alternatives})\]"))
    return bad_ns


async def _call_correction_llm(paths: dict[str, dict]) -> dict:
    from emergentintegrations.llm.chat import LlmChat, UserMessage, TextDelta, StreamDone
    chat = (LlmChat(api_key=os.environ["EMERGENT_LLM_KEY"], session_id=f"guide-fix-{uuid.uuid4().hex[:8]}",
                    system_message=CORRECTION_SYSTEM).with_model("anthropic", "claude-sonnet-4-6"))
    text = ""
    async for ev in chat.stream_message(UserMessage(text=json.dumps(paths, ensure_ascii=False))):
        if isinstance(ev, TextDelta):
            text += ev.content
        elif isinstance(ev, StreamDone):
            break
    return _extract_json_object(text)


async def self_correct(content: dict, dosing: list[dict], sources: list[str]) -> tuple[dict, dict]:
    log = {"at": datetime.now(timezone.utc).isoformat(), "rewritten_fields": [], "dropped_sources": [], "error": ""}
    reputable = [r for r in content["references"] if _is_reputable(r.get("url", ""))]
    if sources and len(reputable) >= 3:
        log["dropped_sources"] = _drop_flagged_sources(content, sources)
    paths = _flagged_paths(content) if dosing else {}
    if paths:
        try:
            log["rewritten_fields"] = _apply_rewrites(content, await _call_correction_llm(paths))
            content = normalize_guide_content(content)
        except Exception as e:  # the guide simply stays a draft
            logger.error(f"Guide self-correction failed: {e}")
            log["error"] = str(e)[:200]
    return content, log


async def generate_guide(peptide: str, category: str) -> dict:
    raw = await _call_guide_llm(peptide, category)
    content = normalize_guide_content(raw)
    if not content["quick_answer"] or not content["what_it_is"] or len(content["references"]) < 3:
        raise ValueError("Model returned an incomplete guide")
    status, dosing, sources = _review_status(content)
    correction = None
    if status == "draft":
        content, correction = await self_correct(content, dosing, sources)
        status, dosing, sources = _review_status(content)
        correction["resolved"] = status == "published"
    now = datetime.now(timezone.utc).isoformat()
    return {**content, "peptide": peptide, "category": category, "slug": slugify(peptide),
            "status": status, "dosing_flags": dosing, "source_flags": sources, "edited": False, "correction": correction,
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
                                              "flags": len(guide["dosing_flags"]) + len(guide["source_flags"]),
                                              "corrected": bool(guide.get("correction"))})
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
    g = await db.guides.find_one({"slug": slug, "status": "published"}, {"_id": 0, "dosing_flags": 0, "source_flags": 0, "correction": 0})
    if not g:
        raise HTTPException(status_code=404, detail="Guide not found")
    return g


@router.get("/guides/{slug}")
async def get_guide(slug: str) -> dict:
    g = await _published_guide(slug)
    return {**g, "products": await _variants_for(g["peptide"]), "attribution": RESEARCH_DESK, "notice": RUO_NOTICE}


_HOST_RE = re.compile(r"^[a-z0-9.-]+(?::\d+)?$")


def _base_from(request: Request) -> str:
    host = (request.headers.get("x-forwarded-host") or request.headers.get("host", "")).lower()
    if host.endswith("eternalbiolabs.ca"):
        return "https://eternalbiolabs.ca"
    return f"https://{host}" if _HOST_RE.match(host) else "https://eternalbiolabs.ca"


def _json_ld(data: dict) -> str:
    """JSON for a <script> context — escape characters that could close the element."""
    return json.dumps(data).replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")


def org_ref(base: str) -> dict:
    return {"@id": f"{base}/#organization"}


def org_ld(base: str) -> dict:
    """Sitewide Organization entity — referenced by every plain page as publisher / brand / seller."""
    return {"@context": "https://schema.org", "@type": "Organization", "@id": f"{base}/#organization",
            "name": "Eternal Biolabs", "url": f"{base}/", "logo": f"{base}/eb-logo.png",
            "description": "Canadian supplier of third-party-tested research peptides for laboratory research use only. "
                           "Publisher of citation-backed peptide research guides (Eternal Biolabs Research Desk).",
            "areaServed": {"@type": "Country", "name": "Canada"},
            "knowsAbout": ["research peptides", "peptide research literature", "certificates of analysis"],
            "department": {"@type": "Organization", "name": RESEARCH_DESK, "url": f"{base}/research"}}


def cite_block(title: str, url: str, reviewed: str) -> str:
    year = (reviewed or datetime.now(timezone.utc).isoformat())[:4]
    return (f"<section class='cite'><p class='eyebrow'>Cite this page</p><p>{RESEARCH_DESK} ({year}). <em>{html.escape(title)}</em>. "
            f"Eternal Biolabs. {html.escape(url)}" + (f" Last reviewed {html.escape(reviewed)}." if reviewed else "") + "</p></section>")


def _cite_links(text: str) -> str:
    return re.sub(r"\[(\d+)\]", lambda m: f"<sup><a href='#ref-{m.group(1)}'>[{m.group(1)}]</a></sup>", html.escape(text or ""))


def _paras(text: str) -> str:
    return "".join(f"<p>{_cite_links(p)}</p>" for p in (text or "").split("\n") if p.strip())


def guide_json_ld(g: dict, base: str, studies: Optional[list[dict]] = None) -> dict:
    url, interactive = f"{base}/api/g/{g['slug']}", f"{base}/guides/{g['slug']}"
    return {"@context": "https://schema.org", "@graph": [
        {"@type": "Article", "@id": f"{url}#article", "headline": f"{g['peptide']} — Research Guide", "url": url,
         "mainEntityOfPage": url, "sameAs": interactive,
         "description": g.get("quick_answer", ""), "inLanguage": "en-CA",
         "author": {"@type": "Organization", "name": RESEARCH_DESK, "parentOrganization": org_ref(base)},
         "publisher": org_ref(base),
         "datePublished": g.get("published_at") or g.get("created_at"), "dateModified": g.get("updated_at"),
         "about": {"@type": "Thing", "name": g["peptide"]},
         "mentions": [{"@type": "ScholarlyArticle", "headline": s["title"], "url": f"{base}/api/g/study/{s['id']}"} for s in (studies or [])],
         "speakable": {"@type": "SpeakableSpecification", "cssSelector": [".qa"]},
         "citation": [{"@type": "CreativeWork", "name": r["title"], "url": r["url"]} for r in g.get("references", [])]},
        {"@type": "FAQPage", "@id": f"{url}#faq", "mainEntity": [
            {"@type": "Question", "name": f["q"], "acceptedAnswer": {"@type": "Answer", "text": f["a"]}} for f in g.get("faqs", [])]},
        {"@type": "BreadcrumbList", "itemListElement": [
            {"@type": "ListItem", "position": 1, "name": "Research", "item": f"{base}/research"},
            {"@type": "ListItem", "position": 2, "name": "Peptide Guides", "item": f"{base}/research#guides"},
            {"@type": "ListItem", "position": 3, "name": g["peptide"], "item": url}]},
    ]}


HTML_CSS = (
    "*{box-sizing:border-box}body{margin:0;background:#F7F5F2;color:#1A1A1A;font-family:Outfit,Georgia,serif;line-height:1.65}"
    ".wrap{max-width:780px;margin:0 auto;padding:28px 20px 60px}header.site{display:flex;justify-content:space-between;align-items:center;gap:12px;flex-wrap:wrap;"
    "padding-bottom:18px;border-bottom:1px solid #DDD7CF;margin-bottom:28px}.brand{font-family:Michroma,Arial,sans-serif;letter-spacing:.18em;text-transform:uppercase;"
    "font-size:14px;color:#1A1A1A;text-decoration:none}.brand small{display:block;font-size:9px;letter-spacing:.3em;color:#8C7B6B}"
    ".btn{display:inline-block;padding:9px 16px;border-radius:999px;font-size:11px;letter-spacing:.14em;text-transform:uppercase;font-weight:600;text-decoration:none;"
    "border:1px solid #8C7B6B;color:#1A1A1A;background:#fff}.btn.solid{background:#8C7B6B;color:#fff}"
    "h1{font-family:Michroma,Arial,sans-serif;font-size:26px;letter-spacing:.06em;text-transform:uppercase;line-height:1.25;margin:0 0 10px}"
    "h2{font-family:Michroma,Arial,sans-serif;font-size:13px;letter-spacing:.12em;text-transform:uppercase;margin:38px 0 14px;padding-bottom:8px;border-bottom:1px solid #DDD7CF}"
    "h3{font-size:16px;margin:20px 0 6px}.eyebrow{font-size:10px;letter-spacing:.3em;text-transform:uppercase;color:#8C7B6B;font-weight:600}"
    ".qa{background:#F3EFE9;border-left:4px solid #8C7B6B;padding:14px 18px;border-radius:0 8px 8px 0;font-size:17px}"
    ".shop{background:#fff;border:1px solid rgba(140,123,107,.4);border-radius:10px;padding:16px 18px;margin:22px 0}.shop a{display:block;margin:8px 0;padding:10px 12px;border:1px solid #DDD7CF;"
    "border-radius:8px;color:#1A1A1A;text-decoration:none}.shop a span{float:right;font-weight:600}.meta,.notice,footer.site{color:#6E675F;font-size:13px}"
    "footer.site{margin-top:48px;padding-top:18px;border-top:1px solid #DDD7CF}ol.refs li{margin-bottom:8px;word-break:break-word}dt{font-weight:600;margin-top:12px}dd{margin:2px 0 0;color:#3D3833}"
    "sup a{color:#8C7B6B;text-decoration:none;font-weight:600}a{color:#1A1A1A}.card{background:#fff;border:1px solid #DDD7CF;border-radius:10px;padding:16px 18px;margin:14px 0}"
    ".tag{display:inline-block;font-size:10px;letter-spacing:.1em;text-transform:uppercase;font-weight:700;background:#EFEBE6;color:#8C7B6B;border-radius:999px;padding:3px 10px;margin-right:6px}"
    ".cite{background:#fff;border:1px dashed #DDD7CF;border-radius:10px;padding:14px 18px;margin-top:32px;font-size:13px;color:#3D3833;word-break:break-word}"
    ".facts{display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:10px;margin:18px 0}.facts div{background:#fff;border:1px solid #DDD7CF;border-radius:10px;padding:12px 14px}"
    ".facts b{display:block;font-size:10px;letter-spacing:.2em;text-transform:uppercase;color:#6E675F;margin-bottom:4px}"
    "table{width:100%;border-collapse:collapse;background:#fff;border:1px solid #DDD7CF;border-radius:10px;font-size:14px}th,td{text-align:left;padding:10px 12px;border-bottom:1px solid #EFEBE6;vertical-align:top}"
    "th{font-size:10px;letter-spacing:.15em;text-transform:uppercase;color:#6E675F}.price{font-size:22px;font-weight:600}.stock{color:#2D6A4F;font-weight:600}.stock.out{color:#B42318}"
    ".scroll{overflow-x:auto;-webkit-overflow-scrolling:touch}.scroll table{min-width:560px}"
    "ul.links{padding-left:18px}ul.links li{margin:6px 0}"
)


def _page_shell(*, title: str, description: str, canonical: str, json_ld: dict, body: str, base: str,
                interactive_url: Optional[str] = None) -> str:
    canonical, base = html.escape(canonical, quote=True), html.escape(base, quote=True)
    interactive = html.escape(interactive_url, quote=True) if interactive_url else ""
    alt = f"<link rel='alternate' type='text/html' href='{interactive}' title='Interactive version'>" if interactive else ""
    open_btn = f"<a class='btn' href='{interactive}'>Open interactive version</a>" if interactive else ""
    return f"""<!DOCTYPE html><html lang="en-CA"><head><meta charset="utf-8">
<title>{html.escape(title)}</title>
<meta name="description" content="{html.escape(description[:300])}">
<link rel="canonical" href="{canonical}">{alt}<meta name="robots" content="index,follow,max-snippet:-1,max-image-preview:large">
<meta name="viewport" content="width=device-width, initial-scale=1">
<link rel="preconnect" href="https://fonts.googleapis.com"><link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Michroma&family=Outfit:wght@400;500;600&display=swap">
<meta property="og:site_name" content="Eternal Biolabs"><meta property="og:title" content="{html.escape(title)}"><meta property="og:description" content="{html.escape(description[:300])}"><meta property="og:url" content="{canonical}">
<script type="application/ld+json">{_json_ld(json_ld)}</script>
<script type="application/ld+json">{_json_ld(org_ld(base))}</script>
<style>{HTML_CSS}</style></head><body><div class="wrap">
<header class="site"><a class="brand" href="{base}/">Eternal Biolabs<small>Research Desk</small></a><nav>{open_btn} <a class="btn solid" href="{base}/">Shop</a></nav></header>
{body}
<footer class="site"><p>{RUO_NOTICE}</p><p>Eternal Biolabs · Canada · <a href="{base}/research">Research</a> · <a href="{base}/lab-results">Lab Results</a> · <a href="{base}/api/llms.txt">llms.txt</a></p></footer>
</div></body></html>"""


def _shop_html(g: dict, products: list[dict], base: str) -> str:
    if not products:
        return ""
    links = "".join(f"<a href='{base}/product/{p['id']}'>Shop {html.escape(p['name'])}{(' · ' + html.escape(p['dosage'])) if p.get('dosage') else ''}"
                    f"{'' if p.get('in_stock') else ' (out of stock)'}<span>${p['price']:.2f} CAD</span></a>" for p in products)
    return f"<section class='shop'><p class='eyebrow'>Shop {html.escape(g['peptide'])}</p><p class='meta'>Third-party tested · ships within Canada · research use only</p>{links}</section>"


def _guide_extras_html(g: dict, studies: list[dict], related: list[dict], base: str) -> str:
    out = []
    if studies:
        rows = "".join(f"<li><a href='{base}/api/g/study/{html.escape(s['id'])}'>{html.escape(s['title'])}</a>"
                       f"<span class='meta'> — {html.escape(s.get('journal') or '')}{(' · ' + str(s['year'])) if s.get('year') else ''}</span></li>" for s in studies)
        out.append(f"<section><h2>Published studies on {html.escape(g['peptide'])}</h2><ul class='links'>{rows}</ul></section>")
    if related:
        rows = "".join(f"<li><a href='{base}/api/g/{html.escape(r['slug'])}'>{html.escape(r['peptide'])}</a> — {html.escape((r.get('quick_answer') or '')[:140])}…</li>" for r in related)
        out.append(f"<section><h2>Other guides in {html.escape(g.get('category', ''))}</h2><ul class='links'>{rows}</ul></section>")
    return "".join(out)


def render_guide_html(g: dict, products: list[dict], base: str, studies: Optional[list[dict]] = None,
                      related: Optional[list[dict]] = None) -> str:
    studies, related = studies or [], related or []
    plain_url, interactive_url = f"{base}/api/g/{g['slug']}", f"{base}/guides/{g['slug']}"
    areas = "".join(f"<h3>{i + 1}. {html.escape(a['title'])}</h3>{_paras(a['body'])}" for i, a in enumerate(g.get("research_areas", [])))
    faqs = "".join(f"<h3>{html.escape(f['q'])}</h3><p>{_cite_links(f['a'])}</p>" for f in g.get("faqs", []))
    glossary = "".join(f"<dt>{html.escape(t['term'])}</dt><dd>{html.escape(t['definition'])}</dd>" for t in g.get("glossary", []))
    refs = "".join(f"<li id='ref-{r['n']}'><a href='{html.escape(r['url'])}' rel='noopener'>{html.escape(r['title'])}</a>"
                   f"{(' — ' + html.escape(r['source'])) if r.get('source') else ''}</li>" for r in g.get("references", []))
    shop = _shop_html(g, products, base)
    extras = _guide_extras_html(g, studies, related, base)
    body = f"""<article><nav class="meta"><a href="{base}/research">Research</a> › <a href="{base}/research#guides">Peptide Guides</a> › {html.escape(g['peptide'])}</nav>
<p class="eyebrow" style="margin-top:18px">Research Guide · {html.escape(g.get('category', ''))}</p>
<h1>{html.escape(g['peptide'])}</h1>
<p class="meta">By the {RESEARCH_DESK} · Last reviewed {html.escape(g.get('last_reviewed', ''))} · {len(g.get('references', []))} references</p>
<section class="qa"><p class="eyebrow">Quick answer</p><p>{_cite_links(g.get('quick_answer', ''))}</p></section>
{shop}
<section><h2>What {html.escape(g['peptide'])} is</h2>{_paras(g.get('what_it_is'))}</section>
<section><h2>What it is being researched for</h2>{areas}</section>
<section><h2>How it is thought to work</h2>{_paras(g.get('mechanism'))}</section>
<section><h2>Where the evidence stands</h2>{_paras(g.get('evidence'))}</section>
<section><h2>Frequently asked questions</h2>{faqs}</section>
<section><h2>Glossary</h2><dl>{glossary}</dl></section>
<section><h2>References</h2><ol class="refs">{refs}</ol></section>
{extras}{shop}
{cite_block(f"{g['peptide']} — Research Guide", plain_url, g.get('last_reviewed', ''))}
<p class="notice">{RUO_NOTICE}</p></article>"""
    return _page_shell(title=f"{g['peptide']} — Research Guide | Eternal Biolabs", description=g.get("quick_answer", ""),
                       canonical=plain_url, json_ld=guide_json_ld(g, base, studies), body=body, base=base, interactive_url=interactive_url)


async def studies_for_peptide(peptide: str, limit: int = 6) -> list[dict]:
    return await db.bulletin_posts.find({"status": "published", "peptide": peptide},
                                        {"_id": 0, "id": 1, "title": 1, "journal": 1, "year": 1, "summary": 1, "source_url": 1}
                                        ).sort("published_at", -1).to_list(limit)


async def related_guides(g: dict, limit: int = 5) -> list[dict]:
    return await db.guides.find({"status": "published", "category": g.get("category"), "slug": {"$ne": g["slug"]}},
                                {"_id": 0, "slug": 1, "peptide": 1, "quick_answer": 1}).sort("peptide", 1).to_list(limit)


def _faq_json_ld(faqs: list[dict]) -> dict:
    return {"@context": "https://schema.org", "@type": "FAQPage", "mainEntity": [
        {"@type": "Question", "name": f["q"], "acceptedAnswer": {"@type": "Answer", "text": f["a"]}} for f in faqs]}


@router.get("/g/store-faq", response_class=HTMLResponse)
async def store_faq_html(request: Request) -> HTMLResponse:
    base = _base_from(request)
    faqs = await store_faq_items()
    body = "<article><h1>Frequently Asked Questions</h1>" + "".join(f"<h3>{html.escape(f['q'])}</h3><p>{html.escape(f['a'])}</p>" for f in faqs) + "</article>"
    page = _page_shell(title="Eternal Biolabs — Store FAQ", description="Shipping, payment, lab testing and research-use policy at Eternal Biolabs.",
                       canonical=f"{base}/api/g/store-faq", json_ld=_faq_json_ld(faqs), body=body, base=base)
    return HTMLResponse(page, headers={"Cache-Control": "public, max-age=3600"})


def _bulletin_json_ld(posts: list[dict], base: str) -> dict:
    return {"@context": "https://schema.org", "@type": "ItemList", "name": "Peptide Research Bulletin", "url": f"{base}/api/g/bulletin",
            "itemListElement": [{"@type": "ListItem", "position": i + 1, "item": {
                "@type": "ScholarlyArticle", "headline": p["title"], "description": p.get("summary", ""),
                **({"url": p["source_url"]} if p.get("source_url") else {}),
                **({"datePublished": p["published_at"]} if p.get("published_at") else {}),
                "about": {"@type": "Thing", "name": p.get("peptide") or "peptide research"}}} for i, p in enumerate(posts)]}


def _bulletin_card(p: dict, base: str) -> str:
    url = p.get("source_url") or ""
    src = f" <a href='{html.escape(url)}' rel='noopener'>Read the study</a>" if url.startswith(("http://", "https://")) else ""
    shop = f" · <a href='{base}/api/g/product/{html.escape(str(p['shop_product_id']))}'>Shop {html.escape(p['shop_product_name'])}</a>" if p.get("shop_product_id") else ""
    tag = f"<span class='tag'>{html.escape(p['peptide'])}</span>" if p.get("peptide") else ""
    meta = f"{html.escape(p.get('journal') or '')}{(' · ' + str(p['year'])) if p.get('year') else ''}"
    return (f"<article class='card' id='study-{html.escape(p['id'])}'>{tag}<span class='meta'>{meta}</span>"
            f"<h3><a href='{base}/api/g/study/{html.escape(p['id'])}'>{html.escape(p['title'])}</a></h3><p>{html.escape(p.get('summary', ''))}</p><p class='meta'>{src}{shop}</p></article>")


@router.get("/g/bulletin", response_class=HTMLResponse)
async def bulletin_html(request: Request) -> HTMLResponse:
    from routes.bulletin import public_bulletin
    base = _base_from(request)
    posts = await public_bulletin(limit=100)
    body = ("<article><p class='eyebrow'>Research Bulletin</p><h1>Published peptide studies</h1>"
            f"<p class='meta'>Plain-language summaries of {len(posts)} published academic studies, curated by the {RESEARCH_DESK}. "
            "Summaries reference the original papers; no dosing or usage guidance.</p>"
            + "".join(_bulletin_card(p, base) for p in posts) + "</article>")
    page = _page_shell(title="Peptide Research Bulletin — published studies | Eternal Biolabs",
                       description="Plain-language summaries of published academic studies on research peptides, curated from the scientific literature.",
                       canonical=f"{base}/api/g/bulletin", json_ld=_bulletin_json_ld(posts, base), body=body, base=base,
                       interactive_url=f"{base}/research")
    return HTMLResponse(page, headers={"Cache-Control": "public, max-age=3600"})


@router.get("/g/{slug}", response_class=HTMLResponse)
async def guide_html(slug: str, request: Request) -> HTMLResponse:
    g = await _published_guide(slug)
    page = render_guide_html(g, await _variants_for(g["peptide"]), _base_from(request),
                             await studies_for_peptide(g["peptide"]), await related_guides(g))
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


_gen_lock = asyncio.Lock()
@router.post("/admin/guides/generate")
async def admin_generate_guides(body: GuideGenerateIn, admin: User = Depends(require_admin)) -> dict:
    if not os.environ.get("EMERGENT_LLM_KEY"):
        raise HTTPException(status_code=503, detail="AI generation is not configured")
    async with _gen_lock:  # check-then-claim is atomic across interleaving requests
        if _gen_state["running"]:
            raise HTTPException(status_code=409, detail="A generation run is already in progress")
        targets = await _generation_targets(body)
        if not targets:
            raise HTTPException(status_code=400, detail="Nothing to generate — every peptide already has a guide")
        _gen_state.update({"running": True, "total": len(targets), "done": 0, "current": "", "results": [],
                           "started_at": datetime.now(timezone.utc).isoformat(), "finished_at": None})
        task = asyncio.create_task(_run_generation(targets, body.force))
        _gen_tasks.add(task)  # strong ref so the task is not GC-collected mid-run
        task.add_done_callback(_gen_tasks.discard)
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
    dosing, sources = dosing_screen(content), source_screen(content["references"])
    updates = {**content, "edited": True, "updated_at": now, "last_reviewed": now[:10],
               "dosing_flags": dosing, "source_flags": sources}
    if (dosing or sources) and g.get("status") == "published":  # never leave flagged text live; admin can re-publish explicitly
        updates["status"] = "draft"
    await db.guides.update_one({"id": guide_id}, {"$set": updates})
    await log_admin_action(admin, "Edited research guide", g["peptide"],
                           "moved to draft (flags)" if updates.get("status") == "draft" else "")
    return {**g, **updates}


@router.post("/admin/guides/{guide_id}/self-correct")
async def admin_self_correct_guide(guide_id: str, admin: User = Depends(require_admin)) -> dict:
    """Run the one-shot AI correction pass on an existing flagged guide (no web search; cheap)."""
    if not os.environ.get("EMERGENT_LLM_KEY"):
        raise HTTPException(status_code=503, detail="AI generation is not configured")
    g = await _get_guide_or_404(guide_id)
    content = normalize_guide_content(g)
    _, dosing, sources = _review_status(content)
    if not dosing and not sources:
        raise HTTPException(status_code=400, detail="This guide has no flags to correct")
    content, log = await self_correct(content, dosing, sources)
    _, dosing, sources = _review_status(content)
    log["resolved"] = not dosing and not sources
    now = datetime.now(timezone.utc).isoformat()
    updates = {**content, "dosing_flags": dosing, "source_flags": sources, "correction": log,
               "updated_at": now, "last_reviewed": now[:10]}
    if g["status"] == "draft" and log["resolved"]:
        updates.update({"status": "published", "published_at": g.get("published_at") or now})
    await db.guides.update_one({"id": guide_id}, {"$set": updates})
    await log_admin_action(admin, "Self-corrected research guide", g["peptide"],
                           f"{len(log['rewritten_fields'])} passage(s) rewritten, {len(log['dropped_sources'])} source(s) dropped, "
                           f"{'resolved' if log['resolved'] else str(len(dosing) + len(sources)) + ' flag(s) remain'}")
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
