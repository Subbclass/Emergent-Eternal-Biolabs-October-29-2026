"""Email campaign CRM routes: admin campaigns/subscribers/settings, public newsletter sign-up + unsubscribe,
tracking pixel/click redirects, account marketing preference and the scheduled-send cron."""
import json
import re
import time
import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, Response
from fastapi.responses import HTMLResponse, RedirectResponse
from pymongo.errors import DuplicateKeyError

import campaigns as cm
from core import db, logger, EMAIL_RE
from deps import (get_current_user, require_admin, log_admin_action, public_base_url, client_ip, require_cron_secret,
                  _is_preview_host)
from models import (User, CampaignIn, CampaignScheduleIn, CampaignDraftIn, CampaignSettingsIn, SubscriberIn,
                    NewsletterSubscribeIn, UnsubscribeIn, MarketingPrefIn)

router = APIRouter()
_signup_rate: dict = {}
SIGNUP_RATE_MAX, SIGNUP_RATE_WINDOW = 8, 3600


def _base_url(request: Request) -> str:
    """Links in campaign emails: the canonical site, except on preview hosts where the preview itself must be linked."""
    if _is_preview_host(request):
        host = request.headers.get("x-forwarded-host") or request.headers.get("host", "")
        return f"https://{host}"
    return public_base_url()


def _signup_rate_ok(key: str) -> bool:
    now = time.time()
    stamps = [t for t in _signup_rate.get(key, []) if now - t < SIGNUP_RATE_WINDOW]
    if len(stamps) >= SIGNUP_RATE_MAX:
        _signup_rate[key] = stamps
        return False
    stamps.append(now)
    _signup_rate[key] = stamps
    return True


async def _campaign_or_404(campaign_id: str) -> dict:
    c = await db.campaigns.find_one({"id": campaign_id}, {"_id": 0})
    if not c:
        raise HTTPException(status_code=404, detail="Campaign not found")
    return c


def _require_editable(c: dict) -> None:
    if c["status"] not in cm.EDITABLE_STATUSES:
        raise HTTPException(status_code=409, detail=f"A campaign that is {c['status']} can't be changed")


def _validate(body: CampaignIn) -> dict:
    data = body.model_dump()
    if data["segment"] not in cm.SEGMENTS:
        raise HTTPException(status_code=400, detail="Unknown audience segment")
    if data["button_url"] and not data["button_url"].startswith(("http://", "https://")):
        raise HTTPException(status_code=400, detail="Button link must start with http:// or https://")
    if data["hero_image_url"] and not data["hero_image_url"].startswith(("http://", "https://", "/api/files/")):
        raise HTTPException(status_code=400, detail="Hero image must be an uploaded image or an https link")
    for k in ("name", "subject", "preheader", "headline", "button_text", "button_url", "hero_image_url"):
        data[k] = data[k].strip()
    if not data["name"]:
        raise HTTPException(status_code=400, detail="Give the campaign a name")
    return data


def _require_sendable(c: dict) -> None:
    missing = [k for k in ("subject", "body") if not (c.get(k) or "").strip()]
    if missing:
        raise HTTPException(status_code=400, detail=f"Add a {' and '.join(missing)} before sending")


# ---------- admin: campaigns ----------
@router.get("/admin/campaigns")
async def list_campaigns(admin: User = Depends(require_admin)) -> list:
    return await db.campaigns.find({}, {"_id": 0, "body": 0}).sort("created_at", -1).to_list(500)


@router.post("/admin/campaigns")
async def create_campaign(body: CampaignIn, admin: User = Depends(require_admin)) -> dict:
    data = _validate(body)
    now = cm.now_iso()
    c = {**data, "id": str(uuid.uuid4()), "status": "draft", "stats": dict(cm.EMPTY_STATS), "created_by": admin.email,
         "created_at": now, "updated_at": now, "scheduled_at": None}
    await db.campaigns.insert_one(dict(c))
    await log_admin_action(admin, "Created campaign", c["name"])
    return c


@router.get("/admin/campaigns/segments")
async def segment_counts(admin: User = Depends(require_admin)) -> dict:
    return {"segments": [{"key": k, "label": v, "count": len(await cm.audience(k))} for k, v in cm.SEGMENTS.items()]}


@router.post("/admin/campaigns/preview", response_class=HTMLResponse)
async def preview_unsaved(body: CampaignIn, request: Request, admin: User = Depends(require_admin)) -> str:
    data = {**_validate(body), "id": "preview"}
    return await cm.render_for(data, _base_url(request), admin.name, None)


@router.post("/admin/campaigns/draft")
async def draft_campaign(body: CampaignDraftIn, request: Request, admin: User = Depends(require_admin)) -> dict:
    products = await cm.featured_products(body.product_ids, _base_url(request))
    try:
        return await cm.ai_draft(body.brief, products)
    except (ValueError, json.JSONDecodeError) as e:
        raise HTTPException(status_code=503, detail="The assistant returned an unusable draft — try again") from e
    except Exception as e:  # noqa: BLE001 — provider errors (quota, network) become one admin-facing message
        logger.error(f"Campaign AI draft failed: {e}")
        raise HTTPException(status_code=503, detail="AI drafting is unavailable right now") from e


@router.get("/admin/campaigns/{campaign_id}")
async def get_campaign(campaign_id: str, admin: User = Depends(require_admin)) -> dict:
    return await _campaign_or_404(campaign_id)


@router.put("/admin/campaigns/{campaign_id}")
async def update_campaign(campaign_id: str, body: CampaignIn, admin: User = Depends(require_admin)) -> dict:
    c = await _campaign_or_404(campaign_id)
    _require_editable(c)
    data = _validate(body)
    if c["status"] == "scheduled":
        data["status"] = "scheduled"  # editing keeps the schedule
    elif c["status"] in ("cancelled", "failed"):
        data["status"] = "draft"
    await db.campaigns.update_one({"id": campaign_id}, {"$set": {**data, "updated_at": cm.now_iso()}})
    return await _campaign_or_404(campaign_id)


@router.delete("/admin/campaigns/{campaign_id}")
async def delete_campaign(campaign_id: str, admin: User = Depends(require_admin)) -> dict:
    c = await _campaign_or_404(campaign_id)
    _require_editable(c)
    await db.campaigns.delete_one({"id": campaign_id})
    await db.campaign_sends.delete_many({"campaign_id": campaign_id})
    await log_admin_action(admin, "Deleted campaign", c["name"])
    return {"ok": True}


@router.get("/admin/campaigns/{campaign_id}/preview", response_class=HTMLResponse)
async def preview_campaign(campaign_id: str, request: Request, admin: User = Depends(require_admin)) -> str:
    return await cm.render_for(await _campaign_or_404(campaign_id), _base_url(request), admin.name, None)


@router.post("/admin/campaigns/{campaign_id}/test")
async def test_campaign(campaign_id: str, request: Request, admin: User = Depends(require_admin)) -> dict:
    c = await _campaign_or_404(campaign_id)
    _require_sendable(c)
    if not admin.email:
        raise HTTPException(status_code=400, detail="Your admin account has no email address.")
    result = await _test_send_or_400(c, admin, _base_url(request))
    await log_admin_action(admin, "Sent campaign test", c["name"], admin.email)
    return result


async def _test_send_or_400(c: dict, admin: User, base_url: str) -> dict:
    try:
        return await cm.send_test(c, admin.email, admin.name, base_url)
    except Exception as e:  # noqa: BLE001 — Resend/config errors reported verbatim to the admin (400: the edge CDN replaces 502 bodies)
        raise HTTPException(status_code=400, detail=f"Test send failed: {e}") from e


async def _start_or_503(c: dict, base_url: str, trigger: str) -> dict:
    try:
        return await cm.start_campaign(c, base_url, trigger)
    except RuntimeError as e:
        raise HTTPException(status_code=503, detail=str(e)) from e


@router.post("/admin/campaigns/{campaign_id}/send")
async def send_campaign(campaign_id: str, request: Request, admin: User = Depends(require_admin)) -> dict:
    c = await _campaign_or_404(campaign_id)
    _require_editable(c)
    _require_sendable(c)
    count = len(await cm.audience(c["segment"]))
    if not count:
        raise HTTPException(status_code=400, detail="Nobody is in this audience yet")
    out = await _start_or_503(c, _base_url(request), f"admin:{admin.email}")
    await log_admin_action(admin, "Sent campaign", c["name"], f"{count} recipient(s), segment {c['segment']}")
    return out


@router.post("/admin/campaigns/{campaign_id}/schedule")
async def schedule_campaign(campaign_id: str, body: CampaignScheduleIn, admin: User = Depends(require_admin)) -> dict:
    c = await _campaign_or_404(campaign_id)
    _require_editable(c)
    _require_sendable(c)
    try:
        when = datetime.fromisoformat(body.scheduled_at.replace("Z", "+00:00"))
    except ValueError as e:
        raise HTTPException(status_code=400, detail="Invalid date/time") from e
    if not when.tzinfo:
        when = when.replace(tzinfo=timezone.utc)
    if when <= datetime.now(timezone.utc):
        raise HTTPException(status_code=400, detail="Pick a time in the future")
    await db.campaigns.update_one({"id": campaign_id}, {"$set": {"status": "scheduled", "scheduled_at": when.astimezone(timezone.utc).isoformat(),
                                                                 "updated_at": cm.now_iso()}})
    await log_admin_action(admin, "Scheduled campaign", c["name"], when.isoformat())
    return await _campaign_or_404(campaign_id)


@router.post("/admin/campaigns/{campaign_id}/cancel")
async def cancel_campaign(campaign_id: str, admin: User = Depends(require_admin)) -> dict:
    c = await _campaign_or_404(campaign_id)
    if c["status"] == "scheduled":
        await db.campaigns.update_one({"id": campaign_id}, {"$set": {"status": "draft", "scheduled_at": None, "updated_at": cm.now_iso()}})
    elif c["status"] == "sending":
        await db.campaigns.update_one({"id": campaign_id}, {"$set": {"status": "cancelled", "finished_at": cm.now_iso()}})
        await db.campaign_sends.update_many({"campaign_id": campaign_id, "status": "queued"}, {"$set": {"status": "skipped", "error": "cancelled"}})
    else:
        raise HTTPException(status_code=409, detail="Only scheduled or sending campaigns can be cancelled")
    await log_admin_action(admin, "Cancelled campaign", c["name"], c["status"])
    return await _campaign_or_404(campaign_id)


@router.get("/admin/campaigns/{campaign_id}/recipients")
async def campaign_recipients(campaign_id: str, q: str = "", status: str = "", admin: User = Depends(require_admin)) -> dict:
    await _campaign_or_404(campaign_id)
    query: dict = {"campaign_id": campaign_id, "is_test": {"$ne": True}}
    if q:
        query["email"] = {"$regex": re.escape(q.strip().lower())}
    if status:
        query["status"] = status
    rows = await db.campaign_sends.find(query, {"_id": 0, "token": 0}).sort("email", 1).to_list(2000)
    return {"rows": rows, "count": len(rows)}


# ---------- admin: subscribers / suppression / settings ----------
@router.get("/admin/subscribers")
async def list_subscribers(q: str = "", status: str = "", admin: User = Depends(require_admin)) -> dict:
    await cm.sync_customers()
    rows = await cm.subscriber_rows(q.strip(), status)
    return {"rows": rows, "subscribed": await db.subscribers.count_documents({"status": "subscribed"}),
            "unsubscribed": await db.suppressions.count_documents({})}


@router.post("/admin/subscribers/sync")
async def sync_subscribers(admin: User = Depends(require_admin)) -> dict:
    added = await cm.sync_customers()
    return {"added": added, "total": await db.subscribers.count_documents({"status": "subscribed"})}


@router.post("/admin/subscribers")
async def add_subscriber_manually(body: SubscriberIn, request: Request, admin: User = Depends(require_admin)) -> dict:
    email = cm.norm_email(body.email)
    if not EMAIL_RE.match(email):
        raise HTTPException(status_code=400, detail="Enter a valid email address")
    if await cm.is_suppressed(email):
        raise HTTPException(status_code=409, detail="This address unsubscribed. Only they can re-subscribe (via the sign-up form on the site).")
    sub = await cm.add_subscriber(email, body.name, "manual", ip=client_ip(request), details=f"added by {admin.email}: {body.consent_note}")
    await log_admin_action(admin, "Added subscriber", email, body.consent_note)
    return sub


@router.post("/admin/subscribers/{subscriber_id}/unsubscribe")
async def admin_unsubscribe(subscriber_id: str, admin: User = Depends(require_admin)) -> dict:
    sub = await db.subscribers.find_one({"id": subscriber_id}, {"_id": 0, "email": 1})
    if not sub:
        raise HTTPException(status_code=404, detail="Subscriber not found")
    await cm.suppress(sub["email"], "unsubscribed", "admin", f"by {admin.email}")
    await log_admin_action(admin, "Unsubscribed address", sub["email"])
    return {"ok": True}


@router.get("/admin/suppressions")
async def list_suppressions(q: str = "", admin: User = Depends(require_admin)) -> list:
    query = {"email": {"$regex": re.escape(q.strip().lower())}} if q.strip() else {}
    return await db.suppressions.find(query, {"_id": 0}).sort("created_at", -1).to_list(5000)


@router.get("/admin/campaign-settings")
async def get_campaign_settings(admin: User = Depends(require_admin)) -> dict:
    return await cm.get_settings()


@router.put("/admin/campaign-settings")
async def put_campaign_settings(body: CampaignSettingsIn, admin: User = Depends(require_admin)) -> dict:
    if body.reply_to and not EMAIL_RE.match(body.reply_to.strip()):
        raise HTTPException(status_code=400, detail="Reply-to must be a valid email address")
    out = await cm.save_settings({"from_name": body.from_name.strip(), "reply_to": body.reply_to.strip(), "mailing_address": body.mailing_address.strip()})
    await log_admin_action(admin, "Updated campaign settings")
    return out


# ---------- public: newsletter ----------
@router.post("/newsletter/subscribe")
async def newsletter_subscribe(body: NewsletterSubscribeIn, request: Request) -> dict:
    if body.website:  # honeypot
        return {"status": "ok"}
    email = cm.norm_email(body.email)
    if not EMAIL_RE.match(email):
        raise HTTPException(status_code=400, detail="Enter a valid email address")
    ip = client_ip(request)
    if not _signup_rate_ok(ip):
        raise HTTPException(status_code=429, detail="Too many sign-ups from this connection — try again later")
    if await cm.is_suppressed(email):
        try:
            await cm.send_resubscribe_confirmation(email, _base_url(request))
        except Exception as e:  # noqa: BLE001 — never reveal delivery problems to the public form
            logger.error(f"Re-subscribe confirmation failed for {email}: {e}")
    else:
        await cm.add_subscriber(email, body.name, "signup", ip=ip, details="footer sign-up form")
    return {"status": "ok"}  # identical for new, existing and previously-unsubscribed addresses (no enumeration)


@router.post("/newsletter/confirm/{token}")
async def newsletter_confirm(token: str, request: Request) -> dict:
    email = await cm.confirm_resubscribe(token, client_ip(request))
    if not email:
        raise HTTPException(status_code=404, detail="This confirmation link is invalid or has expired")
    return {"status": "subscribed", "email": cm.mask_email(email)}


@router.get("/newsletter/unsubscribe/{token}")
async def unsubscribe_info(token: str) -> dict:
    if token == "preview":
        return {"status": "preview", "email": "preview@example.com"}
    return await cm.token_info(token)


@router.post("/newsletter/unsubscribe/{token}")
async def unsubscribe_confirm(token: str, body: UnsubscribeIn, request: Request) -> dict:
    out = await cm.unsubscribe_by_token(token, "email link", body.reason, client_ip(request))
    if out["status"] == "unknown":
        raise HTTPException(status_code=404, detail="This unsubscribe link is invalid")
    return out


# ---------- tracking (opens / clicks / one-click unsubscribe) ----------
@router.get("/t/o/{token}.gif")
async def track_open(token: str, background: BackgroundTasks) -> Response:
    background.add_task(cm.record_open, token)
    return Response(cm.PIXEL_GIF, media_type="image/gif", headers={"Cache-Control": "no-store, max-age=0", "Pragma": "no-cache"})


@router.get("/t/c/{token}/{idx}")
async def track_click(token: str, idx: int) -> Response:
    url = await cm.record_click(token, idx)
    if not url:
        return RedirectResponse(public_base_url() or "/", status_code=302)
    return RedirectResponse(url, status_code=302)


@router.get("/t/u/{token}")
async def unsubscribe_link(token: str, request: Request) -> Response:
    return RedirectResponse(f"{_base_url(request)}/unsubscribe/{token}", status_code=302)


@router.post("/t/u/{token}")
async def unsubscribe_one_click(token: str, request: Request) -> dict:
    """RFC 8058 List-Unsubscribe-Post: mail clients POST here when the user presses their built-in Unsubscribe button."""
    out = await cm.unsubscribe_by_token(token, "one-click (mail client)", ip=client_ip(request))
    if out["status"] == "unknown":
        raise HTTPException(status_code=404, detail="Unknown token")
    return {"ok": True}


# ---------- account preference ----------
@router.get("/me/marketing")
async def my_marketing_pref(user: User = Depends(get_current_user)) -> dict:
    return {"subscribed": not await cm.is_suppressed(user.email)}


@router.put("/me/marketing")
async def set_my_marketing_pref(body: MarketingPrefIn, request: Request, user: User = Depends(get_current_user)) -> dict:
    if body.subscribed:
        await cm.unsuppress_by_owner(user.email, "account", "opted in from account page", client_ip(request))
    else:
        await cm.suppress(user.email, "unsubscribed", "account", "opted out from account page", client_ip(request))
    return {"subscribed": body.subscribed}


# ---------- cron ----------
@router.post("/cron/campaigns", status_code=202)
async def cron_campaigns(request: Request, background: BackgroundTasks) -> dict:
    # Cron endpoints must ack 2xx immediately; enqueue/background the actual work.
    require_cron_secret(request)
    raw = await request.body()
    run_id = request.headers.get("X-Webhook-Id") or ""
    if raw.strip():
        try:
            body = json.loads(raw)
        except ValueError as e:
            raise HTTPException(status_code=400, detail="Invalid JSON body") from e
        if not isinstance(body, dict):
            raise HTTPException(status_code=400, detail="Invalid webhook envelope")
        run_id = run_id or str(body.get("run_id") or "")
    if run_id:
        try:
            await db.cron_runs.insert_one({"run_id": run_id, "schedule": "campaigns", "ts": datetime.now(timezone.utc)})
        except DuplicateKeyError:
            return {"status": "duplicate", "run_id": run_id}
    background.add_task(cm.dispatch_due, public_base_url())
    return {"status": "accepted", "run_id": run_id}
