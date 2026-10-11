"""Research Bulletin — AI-harvested academic study posts with admin approval queue."""
import os
import re
import json
import uuid
import asyncio
import ipaddress
from urllib.parse import urlparse
from datetime import datetime, timezone, timedelta
from typing import Optional

from fastapi import APIRouter, HTTPException, Depends

from core import db, logger
from deps import require_admin, log_admin_action
from models import User, BulletinPostIn, BulletinLinkIn

router = APIRouter()

HARVEST_SYSTEM = (
    "You are a research assistant for a Canadian research-peptide supplier. "
    "You find and summarize real, published academic studies about peptides "
    "(e.g., BPC-157, TB-500, GHK-Cu, Ipamorelin, CJC-1295, Tesamorelin, MOTS-c, "
    "Semaglutide, Tirzepatide, Retatrutide, KPV, Sermorelin, IGF-1 LR3). "
    "Only cite studies that genuinely exist in the scientific literature. "
    "Summaries must be plain-language, neutral-to-positive in tone, focused on research findings, "
    "and must never give dosing advice or claims for human use."
)

HARVEST_PROMPT = (
    "Search the web for 5 recently published academic studies about different research peptides. "
    "Prefer recent, well-cited work with a PubMed, journal, or DOI link. "
    "Respond with STRICT JSON only — a JSON array, no markdown, no commentary:\n"
    '[{"title": "study title", "summary": "2-3 plain-language sentences on what the study found", '
    '"journal": "journal name", "year": 2024, "source_url": "https://pubmed.ncbi.nlm.nih.gov/... or DOI link", '
    '"peptide": "peptide name"}]'
)


def _extract_json_array(text: str) -> list:
    cleaned = re.sub(r"```(?:json)?", "", text).strip()
    m = re.search(r"\[.*\]", cleaned, re.DOTALL)
    if not m:
        return []
    try:
        raw = json.loads(m.group(0))
        return raw if isinstance(raw, list) else []
    except json.JSONDecodeError:
        return []


def _normalize_post(p: object) -> Optional[dict]:
    if not isinstance(p, dict) or not p.get("title") or not p.get("summary"):
        return None
    year = str(p.get("year") or "")
    return {
        "title": str(p["title"]).strip()[:300],
        "summary": str(p["summary"]).strip()[:1200],
        "journal": str(p.get("journal") or "").strip()[:200],
        "year": int(year) if year.isdigit() else None,
        "source_url": str(p.get("source_url") or "").strip()[:500],
        "peptide": str(p.get("peptide") or "").strip()[:100],
    }


def _parse_posts(text: str) -> list[dict]:
    posts = (_normalize_post(p) for p in _extract_json_array(text))
    return [p for p in posts if p]


async def _harvest_posts() -> list[dict]:
    from emergentintegrations.llm.chat import LlmChat, UserMessage, TextDelta, StreamDone
    names = await db.products.find({"in_stock": True}, {"_id": 0, "name": 1}).to_list(100)
    catalog = ", ".join(sorted({n["name"] for n in names}))
    prompt = HARVEST_PROMPT
    if catalog:
        prompt += (f"\nPrioritize peptides from our current catalog: {catalog}. "
                   "At most 1 of the 5 studies may cover a peptide not in this list.")
    chat = (LlmChat(api_key=os.environ["EMERGENT_LLM_KEY"],
                    session_id=f"bulletin-{uuid.uuid4().hex[:8]}",
                    system_message=HARVEST_SYSTEM)
            .with_model("anthropic", "claude-sonnet-4-6")
            .with_tools([{"type": "web_search_20250305", "name": "web_search", "max_uses": 5}]))
    text = ""
    async for ev in chat.stream_message(UserMessage(text=prompt)):
        if isinstance(ev, TextDelta):
            text += ev.content
        elif isinstance(ev, StreamDone):
            break
    return _parse_posts(text)


async def _generate_and_store() -> int:
    posts = await _harvest_posts()
    created = 0
    for p in posts:
        dup_query = {"$or": [{"title_lower": p["title"].lower()}]}
        if p["source_url"]:
            dup_query["$or"].append({"source_url": p["source_url"]})
        if await db.bulletin_posts.find_one(dup_query):
            continue
        await db.bulletin_posts.insert_one({
            "id": str(uuid.uuid4()), **p, "title_lower": p["title"].lower(),
            "status": "draft", "generated_by": "ai",
            "created_at": datetime.now(timezone.utc).isoformat(),
            "published_at": None, "approved_by": None,
        })
        created += 1
    await db.settings.update_one(
        {"key": "bulletin_meta"},
        {"$set": {"last_generated_at": datetime.now(timezone.utc).isoformat()}}, upsert=True)
    return created


async def bulletin_autogen_loop() -> None:
    """Weekly: drop fresh AI-harvested drafts into the admin approval queue."""
    while True:
        try:
            if os.environ.get("EMERGENT_LLM_KEY"):
                meta = await db.settings.find_one({"key": "bulletin_meta"}, {"_id": 0}) or {}
                last = meta.get("last_generated_at")
                due = not last or datetime.fromisoformat(last) < datetime.now(timezone.utc) - timedelta(days=7)
                if due:
                    n = await _generate_and_store()
                    logger.info(f"Bulletin auto-generated {n} draft(s)")
        except Exception as e:
            logger.error(f"Bulletin autogen error: {e}")
        await asyncio.sleep(6 * 3600)


def _public_view(doc: dict) -> dict:
    return {k: doc.get(k) for k in
            ("id", "title", "summary", "journal", "year", "source_url", "peptide", "published_at")}


def _match_product(pep: str, products: list[dict]) -> Optional[dict]:
    exact = next((p for p in products if p["name"].lower() == pep), None)
    if exact:
        return exact
    contained = [p for p in products if p["name"].lower() in pep]
    if contained:
        return max(contained, key=lambda p: len(p["name"]))
    containing = [p for p in products if pep in p["name"].lower()]
    if containing:
        return min(containing, key=lambda p: len(p["name"]))
    return None


@router.get("/bulletin")
async def public_bulletin(limit: int = 12) -> list[dict]:
    limit = max(1, min(limit, 100))
    docs = await db.bulletin_posts.find({"status": "published"}, {"_id": 0}) \
        .sort("published_at", -1).to_list(limit)
    products = await db.products.find({"in_stock": True}, {"_id": 0, "id": 1, "name": 1}).to_list(200)
    out = []
    for d in docs:
        view = _public_view(d)
        pep = (d.get("peptide") or "").strip().lower()
        match = _match_product(pep, products) if pep else None
        if match:
            view["shop_product_id"] = match["id"]
            view["shop_product_name"] = match["name"]
        out.append(view)
    return out


@router.get("/admin/bulletin")
async def admin_list_bulletin(status: Optional[str] = None, admin: User = Depends(require_admin)) -> dict:
    query = {"status": status} if status else {}
    docs = await db.bulletin_posts.find(query, {"_id": 0, "title_lower": 0}) \
        .sort("created_at", -1).to_list(200)
    counts = {"draft": 0, "published": 0, "rejected": 0}
    async for row in db.bulletin_posts.aggregate([{"$group": {"_id": "$status", "n": {"$sum": 1}}}]):
        counts[row["_id"]] = row["n"]
    return {"posts": docs, "counts": counts}


@router.post("/admin/bulletin/generate")
async def admin_generate_bulletin(admin: User = Depends(require_admin)) -> dict:
    if not os.environ.get("EMERGENT_LLM_KEY"):
        raise HTTPException(status_code=503, detail="AI generation is not configured")
    created = await _generate_and_store()
    await log_admin_action(admin, "Generated bulletin drafts", details=f"{created} new draft(s)")
    return {"created": created}


LINK_JSON_SPEC = (
    "Respond with STRICT JSON only — a JSON array containing exactly one object, "
    "no markdown, no commentary:\n"
    '[{"title": "study title", "summary": "2-3 plain-language sentences on what the study found", '
    '"journal": "journal name", "year": 2024, "source_url": "the URL you were given", '
    '"peptide": "peptide name"}]'
)


PUBMED_ID_RE = re.compile(r"pubmed\.ncbi\.nlm\.nih\.gov/(\d+)", re.IGNORECASE)


async def _is_public_host(url: str) -> bool:
    """SSRF guard: every resolved IP must be globally routable (blocks loopback/private/link-local/metadata)."""
    host = urlparse(url).hostname
    if not host:
        return False
    try:
        infos = await asyncio.get_running_loop().getaddrinfo(host, None)
    except OSError:
        return False
    try:
        return all(ipaddress.ip_address(i[4][0]).is_global for i in infos)
    except ValueError:
        return False


async def _fetch_page_text(url: str) -> str:
    import httpx
    pmid = PUBMED_ID_RE.search(url)
    target = (f"https://eutils.ncbi.nlm.nih.gov/entrez/eutils/efetch.fcgi"
              f"?db=pubmed&id={pmid.group(1)}&rettype=abstract&retmode=text") if pmid else url
    try:
        async with httpx.AsyncClient(timeout=20.0, follow_redirects=False,
                                     headers={"User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                                                             "AppleWebKit/537.36 (KHTML, like Gecko) "
                                                             "Chrome/126.0.0.0 Safari/537.36"),
                                              "Accept": "text/html,application/xhtml+xml,text/plain",
                                              "Accept-Language": "en-CA,en;q=0.9"}) as hc:
            resp = None
            for _ in range(5):  # follow redirects manually, re-validating each hop
                if not await _is_public_host(target):
                    logger.warning(f"Bulletin link fetch blocked non-public host: {target}")
                    return ""
                resp = await hc.get(target)
                loc = resp.headers.get("location")
                if resp.status_code in (301, 302, 303, 307, 308) and loc:
                    target = str(httpx.URL(target).join(loc))
                    continue
                break
        if not isinstance(resp, httpx.Response) or resp.status_code != 200:
            return ""
        text = re.sub(r"(?is)<(script|style|noscript)[^>]*>.*?</\1>", " ", resp.text)
        text = re.sub(r"(?s)<[^>]+>", " ", text)
        text = re.sub(r"\s+", " ", text).strip()
        return text[:12000]
    except Exception as e:
        logger.warning(f"Bulletin link fetch failed for {url}: {e}")
        return ""


async def _harvest_from_link(url: str) -> Optional[dict]:
    from emergentintegrations.llm.chat import LlmChat, UserMessage, TextDelta, StreamDone
    page_text = await _fetch_page_text(url)
    chat = LlmChat(api_key=os.environ["EMERGENT_LLM_KEY"],
                   session_id=f"bulletin-link-{uuid.uuid4().hex[:8]}",
                   system_message=HARVEST_SYSTEM).with_model("anthropic", "claude-sonnet-4-6")
    if len(page_text) > 500:
        prompt = (f"Below is the page text of a study at this URL: {url}\n"
                  f"Summarize it for our research bulletin. {LINK_JSON_SPEC}\n\n"
                  f"PAGE TEXT:\n{page_text}")
    else:
        chat = chat.with_tools([{"type": "web_search_20250305", "name": "web_search", "max_uses": 3}])
        prompt = (f"Search for and read the research study or article at this exact URL: {url}\n"
                  f"Summarize it for our research bulletin. {LINK_JSON_SPEC}\n"
                  "If you cannot verify the study's actual content, respond with exactly [] — "
                  "never fill fields with placeholders like 'unable to verify'.")
    text = ""
    async for ev in chat.stream_message(UserMessage(text=prompt)):
        if isinstance(ev, TextDelta):
            text += ev.content
        elif isinstance(ev, StreamDone):
            break
    posts = _parse_posts(text)
    post = posts[0] if posts else None
    if post and "unable" in (post["title"] + post["summary"]).lower()[:120]:
        return None
    return post


@router.post("/admin/bulletin/from-link")
async def admin_bulletin_from_link(body: BulletinLinkIn, admin: User = Depends(require_admin)) -> dict:
    url = body.url.strip()
    if not url.lower().startswith(("http://", "https://")):
        raise HTTPException(status_code=400, detail="Enter a valid link starting with http(s)://")
    if not await _is_public_host(url):
        raise HTTPException(status_code=400, detail="That link points to a non-public address and can't be fetched")
    if not os.environ.get("EMERGENT_LLM_KEY"):
        raise HTTPException(status_code=503, detail="AI generation is not configured")
    if await db.bulletin_posts.find_one({"source_url": url}):
        raise HTTPException(status_code=400, detail="A post for this link already exists")
    post = await _harvest_from_link(url)
    if not post:
        raise HTTPException(status_code=422, detail="Couldn't read a study from that link — check the URL and try again")
    post["source_url"] = url
    doc = {"id": str(uuid.uuid4()), **post, "title_lower": post["title"].lower(),
           "status": "draft", "generated_by": "link",
           "created_at": datetime.now(timezone.utc).isoformat(),
           "published_at": None, "approved_by": None}
    await db.bulletin_posts.insert_one(doc)
    await log_admin_action(admin, "Added bulletin post from link", post["title"][:80])
    doc.pop("_id", None)
    doc.pop("title_lower", None)
    return doc


@router.get("/admin/bulletin/draft-count")
async def admin_bulletin_draft_count(admin: User = Depends(require_admin)) -> dict:
    return {"count": await db.bulletin_posts.count_documents({"status": "draft"})}


async def _get_post_or_404(post_id: str) -> dict:
    doc = await db.bulletin_posts.find_one({"id": post_id}, {"_id": 0})
    if not doc:
        raise HTTPException(status_code=404, detail="Bulletin post not found")
    return doc


@router.put("/admin/bulletin/{post_id}")
async def admin_update_bulletin(post_id: str, body: BulletinPostIn, admin: User = Depends(require_admin)) -> dict:
    doc = await _get_post_or_404(post_id)
    if not body.title.strip() or not body.summary.strip():
        raise HTTPException(status_code=400, detail="Title and summary are required")
    changes = {"title": body.title.strip()[:300], "title_lower": body.title.strip().lower()[:300],
               "summary": body.summary.strip()[:1200], "journal": body.journal.strip()[:200],
               "year": body.year, "source_url": body.source_url.strip()[:500],
               "peptide": body.peptide.strip()[:100]}
    await db.bulletin_posts.update_one({"id": post_id}, {"$set": changes})
    await log_admin_action(admin, "Edited bulletin post", doc["title"][:80])
    updated = {**doc, **changes}
    updated.pop("title_lower", None)
    return updated


@router.post("/admin/bulletin/{post_id}/approve")
async def admin_approve_bulletin(post_id: str, admin: User = Depends(require_admin)) -> dict:
    doc = await _get_post_or_404(post_id)
    await db.bulletin_posts.update_one({"id": post_id}, {"$set": {
        "status": "published", "published_at": datetime.now(timezone.utc).isoformat(),
        "approved_by": admin.email}})
    await log_admin_action(admin, "Published bulletin post", doc["title"][:80])
    return {"status": "published"}


@router.post("/admin/bulletin/{post_id}/reject")
async def admin_reject_bulletin(post_id: str, admin: User = Depends(require_admin)) -> dict:
    doc = await _get_post_or_404(post_id)
    await db.bulletin_posts.update_one({"id": post_id}, {"$set": {
        "status": "rejected", "published_at": None}})
    await log_admin_action(admin, "Rejected bulletin post", doc["title"][:80])
    return {"status": "rejected"}


@router.delete("/admin/bulletin/{post_id}")
async def admin_delete_bulletin(post_id: str, admin: User = Depends(require_admin)) -> dict:
    doc = await _get_post_or_404(post_id)
    await db.bulletin_posts.delete_one({"id": post_id})
    await log_admin_action(admin, "Deleted bulletin post", doc["title"][:80])
    return {"deleted": True}
