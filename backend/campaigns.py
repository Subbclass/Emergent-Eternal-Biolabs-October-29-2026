"""Email campaign CRM core: subscriber list (customers + newsletter sign-ups), the permanent suppression list that every
send is checked against, CASL consent log, segment audiences, branded template rendering, tracked sending via Resend,
open/click/unsubscribe tracking and the AI draft assistant."""
import asyncio
import html
import json
import os
import re
import secrets
import uuid
from datetime import datetime, timedelta, timezone
from typing import Optional

import resend

from core import db, logger, EMAIL_RE

SEGMENTS = {
    "all": "Everyone on the list",
    "customers": "Has ordered",
    "never_ordered": "Never ordered",
    "lapsed_60": "No order in 60+ days",
    "signups": "Newsletter sign-ups",
}
EDITABLE_STATUSES = ("draft", "scheduled", "cancelled", "failed")
SEND_INTERVAL_S = 0.6  # Resend allows 2 requests/second
PIXEL_GIF = bytes.fromhex("47494638396101000100800000000000ffffff21f90401000000002c00000000010001000002024401003b")
DEFAULT_SETTINGS = {"from_name": "Eternal Biolabs", "reply_to": "", "mailing_address": "Eternal Biolabs · Canada"}
LAPSED_DAYS = 60
_running: dict = {}  # campaign_id -> task (sends never run twice in one process)


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def norm_email(email: str) -> str:
    return (email or "").strip().lower()


def mask_email(email: str) -> str:
    local, _, domain = email.partition("@")
    return f"{local[:2]}{'•' * max(3, len(local) - 2)}@{domain}"


def first_name(name: Optional[str]) -> str:
    return (name or "").strip().split(" ")[0] or "there"


# ---------- settings ----------
async def get_settings() -> dict:
    doc = await db.settings.find_one({"key": "campaign_settings"}, {"_id": 0, "key": 0}) or {}
    return {**DEFAULT_SETTINGS, **doc}


async def save_settings(patch: dict) -> dict:
    await db.settings.update_one({"key": "campaign_settings"}, {"$set": patch}, upsert=True)
    return await get_settings()


# ---------- consent / suppression (the do-not-email list; permanent, re-sync never clears it) ----------
async def log_consent(email: str, event: str, source: str, details: str = "", ip: str = "") -> None:
    await db.consent_events.insert_one({"id": str(uuid.uuid4()), "email": email, "event": event, "source": source,
                                        "details": details[:300], "ip": ip, "created_at": now_iso()})


async def is_suppressed(email: str) -> bool:
    return await db.suppressions.count_documents({"email": norm_email(email)}, limit=1) > 0


async def suppress(email: str, reason: str, source: str = "", details: str = "", ip: str = "") -> bool:
    """Unsubscribe: add to the suppression list and mark the subscriber. Returns False when already suppressed."""
    email = norm_email(email)
    now = now_iso()
    res = await db.suppressions.update_one(
        {"email": email},
        {"$setOnInsert": {"id": str(uuid.uuid4()), "email": email, "reason": reason, "source": source, "details": details[:300], "created_at": now}},
        upsert=True)
    await db.subscribers.update_one({"email": email}, {"$set": {"status": "unsubscribed", "unsubscribed_at": now, "updated_at": now}})
    if res.upserted_id:
        await log_consent(email, "unsubscribed", source or reason, details, ip)
        return True
    return False


async def unsuppress_by_owner(email: str, source: str, details: str = "", ip: str = "") -> None:
    """Only the address owner (confirmation link / signed-in account) can lift a suppression."""
    email = norm_email(email)
    await db.suppressions.delete_one({"email": email})
    await add_subscriber(email, source=source, ip=ip, force=True)
    await db.subscribers.update_one({"email": email}, {"$set": {"status": "subscribed", "resubscribed_at": now_iso()}, "$unset": {"unsubscribed_at": ""}})
    await log_consent(email, "resubscribed", source, details, ip)


# ---------- subscribers ----------
async def add_subscriber(email: str, name: str = "", source: str = "customer", user_id: Optional[str] = None,
                         ip: str = "", details: str = "", force: bool = False) -> Optional[dict]:
    """Adds a subscriber unless the address is suppressed (unless the owner is re-consenting: force). Idempotent."""
    email = norm_email(email)
    if not EMAIL_RE.match(email):
        return None
    if not force and await is_suppressed(email):
        return None
    now = now_iso()
    doc = {"id": str(uuid.uuid4()), "email": email, "name": (name or "").strip()[:120], "source": source, "status": "subscribed",
           "user_id": user_id, "token": secrets.token_urlsafe(24), "created_at": now, "updated_at": now}
    res = await db.subscribers.update_one({"email": email}, {"$setOnInsert": doc}, upsert=True)
    if res.upserted_id:
        await log_consent(email, "subscribed", source, details, ip)
    elif name:
        await db.subscribers.update_one({"email": email, "name": ""}, {"$set": {"name": name.strip()[:120]}})
    return await db.subscribers.find_one({"email": email}, {"_id": 0})


async def sync_customers() -> int:
    """Account holders and past buyers join the list (CASL implied consent); suppressed addresses are skipped."""
    before = await db.subscribers.count_documents({})
    async for u in db.users.find({"is_blocked": {"$ne": True}, "email": {"$exists": True, "$ne": ""}}, {"_id": 0, "email": 1, "name": 1, "user_id": 1}):
        await add_subscriber(u["email"], u.get("name") or "", "customer", u.get("user_id"), details="account holder")
    async for row in db.orders.aggregate([{"$match": {"email": {"$exists": True, "$ne": ""}}},
                                          {"$group": {"_id": {"$toLower": "$email"}, "name": {"$first": "$customer_name"}}}]):
        await add_subscriber(row["_id"], row.get("name") or "", "customer", details="past order")
    return await db.subscribers.count_documents({}) - before


async def _order_activity() -> dict:
    """email -> {orders, last_order_at} over non-cancelled orders."""
    out: dict = {}
    async for row in db.orders.aggregate([{"$match": {"status": {"$ne": "cancelled"}, "email": {"$exists": True, "$ne": ""}}},
                                          {"$group": {"_id": {"$toLower": "$email"}, "orders": {"$sum": 1}, "last": {"$max": "$created_at"}}}]):
        out[row["_id"]] = {"orders": row["orders"], "last_order_at": row["last"]}
    return out


def _in_segment(sub: dict, segment: str, activity: dict) -> bool:
    act = activity.get(sub["email"])
    if segment == "customers":
        return bool(act)
    if segment == "never_ordered":
        return not act
    if segment == "lapsed_60":
        if not act or not act.get("last_order_at"):
            return False
        last = datetime.fromisoformat(str(act["last_order_at"]).replace("Z", "+00:00"))
        if not last.tzinfo:
            last = last.replace(tzinfo=timezone.utc)
        return datetime.now(timezone.utc) - last > timedelta(days=LAPSED_DAYS)
    if segment == "signups":
        return sub.get("source") == "signup"
    return True


async def audience(segment: str) -> list:
    """Active subscribers in the segment, re-checked against the suppression list."""
    suppressed = {s["email"] async for s in db.suppressions.find({}, {"_id": 0, "email": 1})}
    activity = await _order_activity()
    subs = await db.subscribers.find({"status": "subscribed"}, {"_id": 0}).to_list(100000)
    return [s for s in subs if s["email"] not in suppressed and _in_segment(s, segment, activity)]


async def subscriber_rows(q: str = "", status: str = "") -> list:
    query: dict = {}
    if q:
        query["$or"] = [{"email": {"$regex": re.escape(q), "$options": "i"}}, {"name": {"$regex": re.escape(q), "$options": "i"}}]
    if status:
        query["status"] = status
    activity = await _order_activity()
    rows = await db.subscribers.find(query, {"_id": 0, "token": 0}).sort("created_at", -1).to_list(5000)
    for r in rows:
        r.update(activity.get(r["email"], {"orders": 0, "last_order_at": None}))
    return rows


# ---------- template ----------
BTN = ("background:#8C7B6B;color:#ffffff;text-decoration:none;padding:13px 30px;border-radius:999px;font-size:12px;"
       "letter-spacing:2px;text-transform:uppercase;font-weight:bold;display:inline-block;")


def _inline(text: str) -> str:
    out = html.escape(text)
    out = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", out)
    return re.sub(r"\*(.+?)\*", r"<em>\1</em>", out)


def body_to_html(body: str, name: str) -> str:
    """Plain text → paragraphs; blank line separates paragraphs, '- ' lines become bullets, **bold**, *italic*, {first_name}."""
    text = (body or "").replace("\r", "").replace("{first_name}", name)
    blocks = []
    for para in re.split(r"\n\s*\n", text.strip()):
        lines = [ln.strip() for ln in para.split("\n") if ln.strip()]
        if lines and all(ln.startswith(("- ", "• ")) for ln in lines):
            items = "".join(f"<li style='margin:0 0 6px 0;'>{_inline(ln[2:])}</li>" for ln in lines)
            blocks.append(f"<ul style='font-size:15px;line-height:1.65;margin:0 0 16px 0;padding-left:22px;'>{items}</ul>")
        elif lines:
            blocks.append(f"<p style='font-size:15px;line-height:1.65;margin:0 0 16px 0;'>{'<br>'.join(_inline(ln) for ln in lines)}</p>")
    return "".join(blocks)


def _products_block(products: list, link) -> str:
    if not products:
        return ""
    cells = []
    for p in products:
        name = html.escape(f"{p['name']} {p.get('dosage') or ''}".strip())
        img = html.escape(p.get("image_url") or "")
        url = link(p["url"])
        cells.append(
            f"<td width='50%' valign='top' style='padding:8px;'>"
            f"<a href='{url}' style='text-decoration:none;color:#1A1A1A;'>"
            f"<div style='background:#FFFFFF;border:1px solid #DDD7CF;border-radius:10px;padding:14px;text-align:center;'>"
            + (f"<img src='{img}' alt='{name}' width='150' style='width:150px;max-width:100%;height:auto;border-radius:6px;display:block;margin:0 auto 10px auto;'>" if img else "")
            + f"<div style='font-size:13px;font-weight:bold;letter-spacing:0.5px;'>{name}</div>"
            f"<div style='font-size:13px;color:#8C7B6B;margin-top:4px;'>${p['price']:,.2f} CAD</div>"
            f"<div style='font-size:11px;letter-spacing:2px;text-transform:uppercase;color:#6E675F;margin-top:8px;'>Shop →</div>"
            f"</div></a></td>")
    rows = "".join(f"<tr>{cells[i]}{cells[i + 1] if i + 1 < len(cells) else '<td width=50%></td>'}</tr>" for i in range(0, len(cells), 2))
    return (f"<table role='presentation' width='100%' cellpadding='0' cellspacing='0' style='margin:8px 0 16px 0;background:#F7F5F2;"
            f"border-radius:12px;'>{rows}</table>")


def _hero(c: dict) -> str:
    if not c.get("hero_image_url"):
        return ""
    return (f"<tr><td style='padding:0;'><img src='{html.escape(c['hero_image_url'])}' alt='' width='600' "
            f"style='width:100%;height:auto;display:block;border-radius:8px 8px 0 0;'></td></tr>")


def _headline(c: dict, name: str) -> str:
    if not c.get("headline"):
        return ""
    text = html.escape(c["headline"].replace("{first_name}", name))
    return f"<h1 style='font-size:24px;line-height:1.3;margin:0 0 18px 0;letter-spacing:0.5px;'>{text}</h1>"


def _button(c: dict, link) -> str:
    if not c.get("button_url"):
        return ""
    return f"<p style='margin:24px 0 8px 0;'><a href='{link(c['button_url'])}' style='{BTN}'>{html.escape(c.get('button_text') or 'Shop now')}</a></p>"


def _preheader(c: dict) -> str:
    if not c.get("preheader"):
        return ""
    return f"<div style='display:none;max-height:0;overflow:hidden;opacity:0;color:transparent;'>{html.escape(c['preheader'])}</div>"


def _test_banner(ctx: dict) -> str:
    if not ctx.get("is_test"):
        return ""
    return ("<div style='background:#FFF4D6;border:1px solid #D4B36A;color:#7A5C10;font-size:12px;padding:8px 14px;border-radius:6px;"
            "margin:0 0 12px 0;text-align:center;'>TEST SEND — tracking and unsubscribe links are inert</div>")


def _pixel(ctx: dict) -> str:
    if not ctx.get("open_url"):
        return ""
    return f"<img src='{ctx['open_url']}' alt='' width='1' height='1' style='display:block;width:1px;height:1px;border:0;'>"


def _footer(ctx: dict) -> str:
    settings, link = ctx["settings"], ctx["link"]
    sender = os.environ.get("SENDER_EMAIL", "").strip()
    sender_part = f" · {html.escape(sender)}" if sender else ""
    return f"""<tr><td style="padding:18px 32px 24px 32px;border-top:1px solid #DDD7CF;font-size:11px;line-height:1.6;color:#6E675F;">
      All products are intended strictly for laboratory research purposes only and are not for human or veterinary use.<br><br>
      You're receiving this because you've shopped with or subscribed to {html.escape(settings['from_name'])}.
      <a href="{ctx['unsub_url']}" style="color:#8C7B6B;font-weight:bold;">Unsubscribe</a> at any time — we'll stop immediately.<br>
      {html.escape(settings['from_name'])} · {html.escape(settings['mailing_address'])}{sender_part} · <a href="{link(ctx['base_url'])}" style="color:#8C7B6B;">{html.escape(ctx['base_url'].replace('https://', ''))}</a>
    </td></tr>"""


def render_campaign_html(c: dict, products: list, ctx: dict) -> str:
    """ctx: name, base_url, link(url)->tracked url, unsub_url, open_url (or ""), settings, is_test."""
    link = ctx["link"]
    return f"""<!doctype html><html><body style="margin:0;background:#F7F5F2;">{_preheader(c)}
<div style="background:#F7F5F2;padding:32px 16px;font-family:Arial,Helvetica,sans-serif;color:#1A1A1A;">
  {_test_banner(ctx)}
  <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="max-width:600px;margin:0 auto;background:#ffffff;border:1px solid #DDD7CF;border-radius:8px;">
    <tr><td style="padding:22px 32px;border-bottom:2px solid #8C7B6B;">
      <a href="{link(ctx['base_url'])}" style="text-decoration:none;color:#1A1A1A;"><span style="font-size:18px;letter-spacing:4px;font-weight:bold;">ETERNAL BIOLABS</span></a>
    </td></tr>
    {_hero(c)}
    <tr><td style="padding:30px 32px 10px 32px;">
      {_headline(c, ctx['name'])}
      {body_to_html(c.get('body') or '', ctx['name'])}
      {_button(c, link)}
    </td></tr>
    <tr><td style="padding:0 24px 16px 24px;">{_products_block(products, link)}</td></tr>
    {_footer(ctx)}
  </table>
</div>{_pixel(ctx)}</body></html>"""


async def featured_products(ids: list, base_url: str) -> list:
    out = []
    for pid in ids[:6]:
        if pid.startswith("bundle:"):
            b = await db.bundles.find_one({"id": pid[7:]}, {"_id": 0})
            if b:
                out.append({"name": b["name"], "dosage": "Stack", "image_url": _abs(b.get("image_url"), base_url),
                            "price": await _bundle_price(b), "url": f"{base_url}/bundles"})
        else:
            p = await db.products.find_one({"id": pid}, {"_id": 0, "name": 1, "dosage": 1, "image_url": 1, "price": 1})
            if p:
                out.append({**p, "image_url": _abs(p.get("image_url"), base_url), "url": f"{base_url}/product/{pid}"})
    return out


async def _bundle_price(doc: dict) -> float:
    if doc.get("pricing_mode") == "fixed" and doc.get("fixed_price"):
        return float(doc["fixed_price"])
    total = 0.0
    for c in doc.get("components") or []:
        p = await db.products.find_one({"id": c["product_id"]}, {"_id": 0, "price": 1})
        total += (p or {}).get("price", 0) * max(1, int(c.get("quantity", 1)))
    return round(total * (1 - float(doc.get("percent_off") or 0) / 100), 2)


def _abs(url: Optional[str], base_url: str) -> str:
    if not url:
        return ""
    return url if url.startswith("http") else f"{base_url}{url}"


def campaign_links(c: dict, products: list, base_url: str) -> list:
    """Stable, indexable list of every link a campaign may contain (click tracking redirects by index, never by URL)."""
    links = [base_url]
    if c.get("button_url"):
        links.append(c["button_url"])
    links.extend(p["url"] for p in products)
    return links


def _tracked_link_factory(links: list, base_url: str, token: Optional[str]):
    def link(url: str) -> str:
        if not token or url not in links:
            return html.escape(url, quote=True)
        return f"{base_url}/api/t/c/{token}/{links.index(url)}"
    return link


async def render_for(c: dict, base_url: str, name: str, token: Optional[str], is_test: bool = False) -> str:
    products = await featured_products(c.get("product_ids") or [], base_url)
    links = campaign_links(c, products, base_url)
    ctx = {"name": first_name(name), "base_url": base_url, "settings": await get_settings(), "is_test": is_test,
           "link": _tracked_link_factory(links, base_url, token),
           "unsub_url": f"{base_url}/unsubscribe/{token}" if token else f"{base_url}/unsubscribe/preview",
           "open_url": f"{base_url}/api/t/o/{token}.gif" if token and not is_test else ""}
    return render_campaign_html(c, products, ctx)


# ---------- sending ----------
def _sender() -> tuple[str, str]:
    api_key = os.environ.get("RESEND_API_KEY", "").strip()
    if not api_key:
        raise RuntimeError("RESEND_API_KEY is not configured — no email can be sent until a Resend key is saved.")
    resend.api_key = api_key
    return api_key, os.environ.get("SENDER_EMAIL", "").strip() or "onboarding@resend.dev"


async def _mail_env(base_url: str) -> dict:
    """Everything one campaign run needs to address its emails: sender, settings, link base."""
    _, sender = _sender()
    return {"base_url": base_url, "sender": sender, "settings": await get_settings()}


def _params(c: dict, to: str, subject: str, body: str, token: str, env: dict) -> dict:
    settings, sender = env["settings"], env["sender"]
    params = {"from": f"{settings['from_name']} <{sender}>", "to": [to], "subject": subject, "html": body,
              "headers": {"List-Unsubscribe": f"<{env['base_url']}/api/t/u/{token}>, <mailto:{sender}?subject=unsubscribe>",
                          "List-Unsubscribe-Post": "List-Unsubscribe=One-Click"},
              "tags": [{"name": "campaign", "value": re.sub(r"[^a-zA-Z0-9_-]", "_", c["id"])[:256]}]}
    if settings.get("reply_to"):
        params["reply_to"] = settings["reply_to"]
    return params


async def _send_once(params: dict) -> dict:
    for attempt in (1, 2, 3):
        try:
            return await asyncio.to_thread(resend.Emails.send, params)
        except Exception as e:  # noqa: BLE001 — 429/5xx are retried, anything else surfaces to the caller
            msg = str(e).lower()
            if attempt == 3 or not ("429" in msg or "rate" in msg or "too many" in msg or "5" == msg[:1]):
                raise
            await asyncio.sleep(2.5 * attempt)
    raise RuntimeError("unreachable")


async def send_test(c: dict, to: str, name: str, base_url: str) -> dict:
    env = await _mail_env(base_url)
    token = f"test-{secrets.token_urlsafe(16)}"
    await db.campaigns.update_one({"id": c["id"]}, {"$set": {"base_url": base_url}})
    await db.campaign_sends.insert_one({"id": str(uuid.uuid4()), "campaign_id": c["id"], "email": norm_email(to), "token": token,
                                        "is_test": True, "status": "sent", "sent_at": now_iso()})
    body = await render_for(c, base_url, name, token, is_test=True)
    subject = f"[TEST] {c['subject'].replace('{first_name}', first_name(name))}"
    result = await _send_once(_params(c, to, subject, body, token, env))
    return {"ok": True, "id": result.get("id"), "to": to}


async def _queue_recipients(c: dict) -> int:
    """Creates one queued send per audience member (skipping anyone already queued/sent for this campaign)."""
    existing = {s["email"] async for s in db.campaign_sends.find({"campaign_id": c["id"], "is_test": {"$ne": True}}, {"_id": 0, "email": 1})}
    docs = [{"id": str(uuid.uuid4()), "campaign_id": c["id"], "subscriber_id": s["id"], "email": s["email"], "name": s.get("name") or "",
             "token": secrets.token_urlsafe(18), "status": "queued", "clicks": 0, "created_at": now_iso()}
            for s in await audience(c["segment"]) if s["email"] not in existing]
    if docs:
        await db.campaign_sends.insert_many(docs)
    total = await db.campaign_sends.count_documents({"campaign_id": c["id"], "is_test": {"$ne": True}})
    await db.campaigns.update_one({"id": c["id"]}, {"$set": {"stats.recipients": total}})
    return total


async def _deliver(c: dict, send: dict, env: dict) -> None:
    if await is_suppressed(send["email"]):  # unsubscribed since queueing → never send
        await db.campaign_sends.update_one({"id": send["id"]}, {"$set": {"status": "skipped", "error": "unsubscribed"}})
        await db.campaigns.update_one({"id": c["id"]}, {"$inc": {"stats.skipped": 1}})
        return
    try:
        body = await render_for(c, env["base_url"], send.get("name"), send["token"])
        subject = c["subject"].replace("{first_name}", first_name(send.get("name")))
        result = await _send_once(_params(c, send["email"], subject, body, send["token"], env))
        await db.campaign_sends.update_one({"id": send["id"]}, {"$set": {"status": "sent", "resend_id": result.get("id"), "sent_at": now_iso()}})
        await db.campaigns.update_one({"id": c["id"]}, {"$inc": {"stats.sent": 1}})
    except Exception as e:  # noqa: BLE001 — one bad address must not stop the campaign
        logger.error(f"Campaign {c['id']} -> {send['email']} failed: {e}")
        await db.campaign_sends.update_one({"id": send["id"]}, {"$set": {"status": "failed", "error": str(e)[:300]}})
        await db.campaigns.update_one({"id": c["id"]}, {"$inc": {"stats.failed": 1}})


async def _run_campaign(campaign_id: str, base_url: str) -> None:
    try:
        c = await db.campaigns.find_one({"id": campaign_id}, {"_id": 0})
        env = await _mail_env(base_url)
        await _queue_recipients(c)
        while True:
            state = await db.campaigns.find_one({"id": campaign_id}, {"_id": 0, "status": 1})
            if not state or state["status"] != "sending":
                break
            send = await db.campaign_sends.find_one({"campaign_id": campaign_id, "status": "queued"}, {"_id": 0})
            if not send:
                await db.campaigns.update_one({"id": campaign_id}, {"$set": {"status": "sent", "finished_at": now_iso()}})
                break
            await _deliver(c, send, env)
            await asyncio.sleep(SEND_INTERVAL_S)
        logger.info(f"Campaign {campaign_id} finished: {(await db.campaigns.find_one({'id': campaign_id}, {'_id': 0, 'stats': 1}) or {}).get('stats')}")
    except Exception as e:  # noqa: BLE001 — surface as a failed campaign instead of a silent dead task
        logger.error(f"Campaign {campaign_id} aborted: {e}")
        await db.campaigns.update_one({"id": campaign_id}, {"$set": {"status": "failed", "error": str(e)[:300], "finished_at": now_iso()}})
    finally:
        _running.pop(campaign_id, None)


def launch(campaign_id: str, base_url: str) -> None:
    if campaign_id in _running:
        return
    _running[campaign_id] = asyncio.create_task(_run_campaign(campaign_id, base_url))


async def start_campaign(c: dict, base_url: str, trigger: str) -> dict:
    _sender()  # fail fast when email isn't configured
    await db.campaigns.update_one({"id": c["id"]}, {"$set": {"status": "sending", "started_at": now_iso(), "triggered_by": trigger,
                                                              "base_url": base_url, "stats": {**EMPTY_STATS, **(c.get("stats") or {})}}})
    launch(c["id"], base_url)
    return await db.campaigns.find_one({"id": c["id"]}, {"_id": 0})


EMPTY_STATS = {"recipients": 0, "sent": 0, "failed": 0, "skipped": 0, "opens": 0, "unique_opens": 0, "clicks": 0, "unique_clicks": 0, "unsubscribes": 0}


async def dispatch_due(base_url: str) -> int:
    """Scheduled campaigns whose time has come (cron every 15 min) — also resumes sends interrupted by a restart."""
    now = now_iso()
    started = 0
    async for c in db.campaigns.find({"status": "scheduled", "scheduled_at": {"$lte": now}}, {"_id": 0}):
        await start_campaign(c, base_url, "schedule")
        started += 1
    async for c in db.campaigns.find({"status": "sending"}, {"_id": 0, "id": 1}):
        launch(c["id"], base_url)
    return started


# ---------- tracking ----------
async def record_open(token: str) -> None:
    send = await db.campaign_sends.find_one({"token": token, "is_test": {"$ne": True}}, {"_id": 0, "id": 1, "campaign_id": 1, "opened_at": 1})
    if not send:
        return
    inc = {"stats.opens": 1}
    if not send.get("opened_at"):
        inc["stats.unique_opens"] = 1
        await db.campaign_sends.update_one({"id": send["id"]}, {"$set": {"opened_at": now_iso()}})
    await db.campaigns.update_one({"id": send["campaign_id"]}, {"$inc": inc})


async def record_click(token: str, idx: int) -> Optional[str]:
    send = await db.campaign_sends.find_one({"token": token}, {"_id": 0})
    if not send:
        return None
    c = await db.campaigns.find_one({"id": send["campaign_id"]}, {"_id": 0})
    if not c:
        return None
    base_url = c.get("base_url") or ""
    links = campaign_links(c, await featured_products(c.get("product_ids") or [], base_url), base_url)
    if idx < 0 or idx >= len(links):
        return None
    if not send.get("is_test"):
        inc = {"stats.clicks": 1}
        patch: dict = {"$inc": {"clicks": 1}, "$set": {"last_click_at": now_iso()}}
        if not send.get("first_click_at"):
            inc["stats.unique_clicks"] = 1
            patch["$set"]["first_click_at"] = now_iso()
        if not send.get("opened_at"):
            inc["stats.unique_opens"] = 1
            patch["$set"]["opened_at"] = now_iso()
        await db.campaign_sends.update_one({"id": send["id"]}, patch)
        await db.campaigns.update_one({"id": c["id"]}, {"$inc": inc})
    return links[idx]


async def unsubscribe_by_token(token: str, source: str, reason: str = "", ip: str = "") -> dict:
    """Send-token (campaign link) or subscriber-token. Test tokens change nothing."""
    send = await db.campaign_sends.find_one({"token": token}, {"_id": 0})
    if send:
        if send.get("is_test"):
            return {"status": "test", "email": mask_email(send["email"])}
        email = send["email"]
        created = await suppress(email, "unsubscribed", source, f"campaign {send['campaign_id']}" + (f" — {reason}" if reason else ""), ip)
        if created:
            await db.campaign_sends.update_one({"id": send["id"]}, {"$set": {"unsubscribed_at": now_iso(), "unsubscribe_reason": reason[:300]}})
            await db.campaigns.update_one({"id": send["campaign_id"]}, {"$inc": {"stats.unsubscribes": 1}})
        return {"status": "unsubscribed", "email": mask_email(email)}
    sub = await db.subscribers.find_one({"token": token}, {"_id": 0, "email": 1})
    if not sub:
        return {"status": "unknown"}
    await suppress(sub["email"], "unsubscribed", source, reason, ip)
    return {"status": "unsubscribed", "email": mask_email(sub["email"])}


async def token_info(token: str) -> dict:
    send = await db.campaign_sends.find_one({"token": token}, {"_id": 0, "email": 1, "is_test": 1})
    doc = send or await db.subscribers.find_one({"token": token}, {"_id": 0, "email": 1})
    if not doc:
        return {"status": "unknown"}
    suppressed = await is_suppressed(doc["email"])
    return {"status": "test" if (send or {}).get("is_test") else ("unsubscribed" if suppressed else "subscribed"), "email": mask_email(doc["email"])}


# ---------- re-subscribe confirmation (double opt-in only for previously unsubscribed addresses) ----------
RESUBSCRIBE_COOLDOWN_S = 600


async def send_resubscribe_confirmation(email: str, base_url: str) -> bool:
    """At most one confirmation email per address per 10 minutes, whatever IP asks."""
    recent = await db.resubscribe_tokens.find_one({"email": norm_email(email), "created_at": {"$gte": datetime.now(timezone.utc) - timedelta(seconds=RESUBSCRIBE_COOLDOWN_S)}})
    if recent:
        return False
    _, sender = _sender()
    settings = await get_settings()
    token = secrets.token_urlsafe(24)
    await db.resubscribe_tokens.insert_one({"token": token, "email": norm_email(email), "created_at": datetime.now(timezone.utc)})
    url = f"{base_url}/newsletter/confirm/{token}"
    inner = ("<p style='font-size:14px;line-height:1.6;margin:0 0 8px 0;'>You previously unsubscribed from our emails. "
             "If you'd like to hear from us again, confirm below — otherwise simply ignore this message and nothing changes.</p>"
             f"<p style='margin:20px 0;'><a href='{url}' style='{BTN}'>Yes, re-subscribe me</a></p>"
             "<p style='font-size:12px;color:#6E675F;'>This link expires in 48 hours.</p>")
    from emails import _wrap  # same transactional shell as the order emails
    await _send_once({"from": f"{settings['from_name']} <{sender}>", "to": [email], "subject": "Confirm you'd like our emails again",
                      "html": _wrap("Confirm your subscription", inner)})
    return True


async def confirm_resubscribe(token: str, ip: str = "") -> Optional[str]:
    doc = await db.resubscribe_tokens.find_one({"token": token}, {"_id": 0})
    if not doc:
        return None
    await db.resubscribe_tokens.delete_one({"token": token})
    await unsuppress_by_owner(doc["email"], "signup", "confirmed re-subscription link", ip)
    return doc["email"]


# ---------- AI draft ----------
DRAFT_SYSTEM = (
    "You write marketing emails for Eternal Biolabs, a Canadian supplier of research-grade peptides sold strictly for "
    "laboratory research (not for human or veterinary use). Tone: calm, premium, scientific, concise — never hype. "
    "Hard rules: no health, treatment, dosing or 'results' claims for people or animals; describe compounds only in research terms "
    "(e.g. 'studied in models of…'); never mention lab-certified unless the brief says so; no emojis; no spam-trigger phrasing "
    "(FREE!!!, act now); keep subjects under 60 characters. You may use {first_name} once as a personalization token. "
    "Body is plain text: short paragraphs separated by blank lines, optional '- ' bullet lines, optional **bold**. 90–160 words. "
    "Reply with ONLY a JSON object: {\"subject\": str, \"preheader\": str (≤90 chars), \"headline\": str (≤60 chars), "
    "\"body\": str, \"button_text\": str (≤24 chars)}."
)


async def ai_draft(brief: str, products: list) -> dict:
    from emergentintegrations.llm.chat import LlmChat, UserMessage
    from bundle_ai import TEXT_MODEL
    lines = "\n".join(f"- {p['name']} {p.get('dosage') or ''} — ${p['price']:,.2f} CAD" for p in products) or "- (none selected)"
    chat = LlmChat(api_key=os.environ["EMERGENT_LLM_KEY"], session_id=f"campaign-draft-{uuid.uuid4().hex}", system_message=DRAFT_SYSTEM).with_model(*TEXT_MODEL)
    text = str(await chat.send_message(UserMessage(text=f"Brief: {brief.strip()}\nFeatured products:\n{lines}")))
    match = re.search(r"\{.*\}", text, re.S)
    if not match:
        raise ValueError("The assistant did not return a draft")
    data = json.loads(match.group(0))
    return {k: str(data.get(k) or "").strip() for k in ("subject", "preheader", "headline", "body", "button_text")}
