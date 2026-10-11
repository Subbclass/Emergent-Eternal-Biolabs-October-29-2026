import os
import uuid
import asyncio
import time as _time
from datetime import datetime, timezone
from typing import Optional
from collections.abc import AsyncIterator
from fastapi import APIRouter, HTTPException, Request, Depends
from fastapi.responses import StreamingResponse
from pymongo.errors import DuplicateKeyError

from core import db, logger
from deps import get_optional_user, require_admin, log_admin_action, client_ip, public_base_url, notification_recipients
from models import User, SupportChatIn, SupportStatusIn, SupportReplyIn
from emails import send_new_chat_email, send_chat_reply_email, send_chat_activity_email

router = APIRouter()

_support_rate: dict = {}
SUPPORT_RATE_MAX = 15
SUPPORT_RATE_WINDOW = 600  # seconds
CHAT_READ_RATE_MAX = 120


def _support_rate_ok(key: str, max_n: int = SUPPORT_RATE_MAX) -> bool:
    now = _time.time()
    stamps = [t for t in _support_rate.get(key, []) if now - t < SUPPORT_RATE_WINDOW]
    if len(stamps) >= max_n:
        _support_rate[key] = stamps
        return False
    stamps.append(now)
    _support_rate[key] = stamps
    return True


def _standard_price_fact(sdoc: dict, manual: bool, table: list) -> str:
    ship_fee = float(sdoc.get("shipping_fee", 20.0))
    free_ship = float(sdoc.get("free_shipping_threshold", 300.0))
    if manual:
        return f"${ship_fee:.2f} flat (no free-shipping threshold)"
    if table:
        tiers = "; ".join(f"{int(t['min_qty'])}+ units: Standard ${float(t['standard']):.2f} / Express ${float(t['express']):.2f}" for t in table)
        return f"priced by order size — {tiers}; FREE Standard on orders over ${free_ship:.2f}"
    return f"${ship_fee:.2f}, FREE on orders over ${free_ship:.2f}"


def _express_price_fact(sdoc: dict, table: list) -> str:
    if not sdoc.get("express_shipping_enabled", True):
        return ""
    exp_eta = sdoc.get("express_shipping_eta") or "1–2 business days"
    express_price = "priced per the tiers above" if table else f"${float(sdoc.get('express_shipping_fee', 30.0)):.2f} flat"
    return f"; Express (Xpresspost, {exp_eta}) {express_price}"


def _shipping_fact(sdoc: dict) -> str:
    std_eta = sdoc.get("standard_shipping_eta") or "2–8 business days"
    manual = sdoc.get("shipping_mode", "automatic") == "manual"
    table = [] if manual else (sdoc.get("shipping_rate_table") or [])
    return (f"- Shipping (Canada Post, tracked): Standard (Expedited Parcel, {std_eta}) "
            f"{_standard_price_fact(sdoc, manual, table)}{_express_price_fact(sdoc, table)}.\n")


def _order_lines(docs: list) -> str:
    lines = []
    for o in docs:
        placed = (o.get("created_at") or "")[:10]
        tracking = o.get("tracking_number") or "not yet assigned"
        lines.append(f"- Order {o['order_number']}: status {o.get('status')}, total ${float(o.get('total', 0)):.2f}, "
                     f"placed {placed}, tracking: {tracking}")
    return "\n".join(lines)


async def _order_context(user: Optional[User]) -> str:
    if not user:
        return ("\nThis visitor is NOT signed in. If they ask about a specific order's status or tracking, "
                "ask them to sign in (My Orders shows everything) or leave their email so the team can look it up.\n")
    docs = await db.orders.find(
        {"user_id": user.user_id},
        {"_id": 0, "order_number": 1, "status": 1, "total": 1, "created_at": 1, "tracking_number": 1},
    ).sort("created_at", -1).to_list(5)
    if not docs:
        return f"\nTHIS CUSTOMER IS SIGNED IN as {user.email} and has not placed any orders yet.\n"
    return (f"\nTHIS CUSTOMER IS SIGNED IN as {user.email}. Their most recent orders (newest first):\n"
            + _order_lines(docs)
            + "\nYou MAY share these order details (status, tracking, totals) with them when asked.\n")


async def _support_bot_system_message(user: Optional[User] = None) -> str:
    sdoc = await db.settings.find_one({"key": "store_settings"}, {"_id": 0}) or {}
    earn = float(sdoc.get("rewards_earn_rate", 1.0))
    redeem = float(sdoc.get("rewards_redeem_rate", 100.0))
    return (
        "You are the friendly support assistant for Eternal Biolabs (eternalbiolabs.ca), a Canadian online store "
        "selling research peptides for laboratory research use only.\n"
        "STORE FACTS:\n"
        "- Payment: Interac e-Transfer at checkout. Orders stay 'pending' until the transfer is matched, then they are verified and shipped.\n"
        + _shipping_fact(sdoc) +
        f"- Rewards: earn {earn:g} point(s) per $1 spent; {redeem:g} points = $1 off at checkout (requires an account).\n"
        "- Volume discounts apply automatically when buying multiples of the same product; the Bundles page has curated stacks at extra savings.\n"
        "- Third-party lab results are on the Lab Results page; a reconstitution calculator is on the Calculator page.\n"
        "- Customers can track orders under My Orders after signing in (email/password or Google — same email is the same account).\n"
        + await _order_context(user) +
        "RULES:\n"
        "- Be concise (2-4 sentences), warm and professional.\n"
        "- NEVER give medical, dosing, or usage advice — all products are for laboratory research use only; politely decline such questions.\n"
        "- Transcript lines marked 'Support team (human)' are from real Eternal Biolabs staff — treat them as authoritative.\n"
        "- For order-specific issues, refunds, or anything needing a human: ask for their email if they haven't left one, gather a short description, and reassure them that the Eternal Biolabs team reads every conversation and will follow up by email.\n"
        "- Do not invent policies, prices, or stock information you don't have."
    )


async def _notify_admins_new_chat(who: str, preview: str) -> None:
    recipients = await notification_recipients()
    if not recipients:
        return
    base_url = public_base_url()
    send_new_chat_email(who, preview, recipients, base_url)


async def _notify_admins_chat_activity(who: str, preview: str) -> None:
    recipients = await notification_recipients()
    if not recipients:
        return
    base_url = public_base_url()
    send_chat_activity_email(who, preview, recipients, base_url)


def _support_transcript(messages: list, limit: int = 12) -> str:
    labels = {"user": "Customer", "admin": "Support team (human)"}
    lines = []
    for m in messages[-limit:]:
        who = labels.get(m.get("role"), "Assistant")
        lines.append(f"{who}: {m.get('text', '')}")
    return "\n".join(lines)


def _contact_updates(convo: dict, email_in: str, user: Optional[User]) -> dict:
    sets = {}
    if email_in:
        sets["email"] = email_in
    if user and not convo.get("user_id"):
        sets["user_id"] = user.user_id
        sets["name"] = convo.get("name") or user.name
        if not convo.get("email") and not sets.get("email"):
            sets["email"] = user.email
    return sets


def _convo_who(convo: dict) -> str:
    return convo.get("name") or convo.get("email") or "an anonymous visitor"


async def _start_conversation(session_id: str, message: str, email_in: str, user: Optional[User], now: str) -> bool:
    convo = {"session_id": session_id,
             "user_id": user.user_id if user else None,
             "email": email_in or (user.email if user else None),
             "name": user.name if user else None,
             "messages": [], "status": "open", "admin_unread": True,
             "created_at": now, "updated_at": now}
    try:
        await db.support_chats.insert_one(dict(convo))
    except DuplicateKeyError:
        return False  # lost a same-instant create race — caller re-reads
    asyncio.create_task(_notify_admins_new_chat(_convo_who(convo), message))
    return True


async def _upsert_conversation(session_id: str, message: str, email_in: str, user: Optional[User]) -> list:
    """Create/refresh the conversation and push the customer message; returns the prior history."""
    now = datetime.now(timezone.utc).isoformat()
    convo = await db.support_chats.find_one({"session_id": session_id}, {"_id": 0})
    if not convo and not await _start_conversation(session_id, message, email_in, user, now):
        convo = await db.support_chats.find_one({"session_id": session_id}, {"_id": 0})
    if convo:
        sets = _contact_updates(convo, email_in, user)
        if sets:
            await db.support_chats.update_one({"session_id": session_id}, {"$set": sets})
    # Atomic pre-image read guarantees exactly one activity alert per unread burst.
    prev = await db.support_chats.find_one_and_update(
        {"session_id": session_id},
        {"$push": {"messages": {"role": "user", "text": message, "at": now}},
         "$set": {"updated_at": now, "status": "open", "admin_unread": True}},
        projection={"_id": 0, "admin_unread": 1})
    if convo and prev and not prev.get("admin_unread"):
        asyncio.create_task(_notify_admins_chat_activity(_convo_who(convo), message))
    return (convo or {}).get("messages", [])


async def _make_support_llm(session_id: str, user: Optional[User]) -> object:
    from emergentintegrations.llm.chat import LlmChat
    return LlmChat(
        api_key=os.environ.get("EMERGENT_LLM_KEY", ""),
        session_id=f"support-{session_id}-{uuid.uuid4().hex[:6]}",
        system_message=await _support_bot_system_message(user),
    ).with_model("openai", "gpt-5.4-mini")


async def _persist_assistant_reply(session_id: str, reply: str) -> None:
    now = datetime.now(timezone.utc).isoformat()
    await db.support_chats.update_one(
        {"session_id": session_id},
        {"$push": {"messages": {"role": "assistant", "text": reply, "at": now}},
         "$set": {"updated_at": now}})


def _stream_reply(chat: object, prompt: str, session_id: str) -> AsyncIterator[str]:
    from emergentintegrations.llm.chat import UserMessage, TextDelta, StreamDone

    async def gen() -> AsyncIterator[str]:
        reply = ""
        try:
            async for ev in chat.stream_message(UserMessage(text=prompt)):
                if isinstance(ev, TextDelta):
                    reply += ev.content
                    yield ev.content
                elif isinstance(ev, StreamDone):
                    break
        except Exception as e:
            logger.error(f"Support chat LLM error: {e}")
            if not reply:
                reply = ("Sorry — I'm having trouble responding right now. Leave your email and message here "
                         "and the team will follow up with you directly.")
                yield reply
        await _persist_assistant_reply(session_id, reply)

    return gen()


@router.post("/support/chat")
async def support_chat(body: SupportChatIn, request: Request, user: Optional[User] = Depends(get_optional_user)) -> StreamingResponse:
    session_id = body.session_id.strip()[:64]
    message = body.message.strip()[:2000]
    if not session_id or not message:
        raise HTTPException(status_code=400, detail="Message is required")
    if not _support_rate_ok(f"{client_ip(request)}:{session_id}"):
        raise HTTPException(status_code=429, detail="Too many messages — please wait a few minutes.")
    history = await _upsert_conversation(session_id, message, (body.email or "").strip().lower(), user)
    chat = await _make_support_llm(session_id, user)
    prompt = message if not history else (
        f"Conversation so far:\n{_support_transcript(history)}\n\nCustomer's new message: {message}")
    return StreamingResponse(_stream_reply(chat, prompt, session_id), media_type="text/plain",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@router.get("/support/chat/{session_id}")
async def get_support_chat(session_id: str, request: Request) -> dict:
    convo = await db.support_chats.find_one({"session_id": session_id}, {"_id": 0})
    # Only misses count toward the limit: blocks ID enumeration without ever
    # throttling legitimate widget polling of existing conversations.
    if not convo and not _support_rate_ok(f"read-miss:{client_ip(request)}", CHAT_READ_RATE_MAX):
        raise HTTPException(status_code=429, detail="Too many requests — please wait a few minutes.")
    return {"messages": (convo or {}).get("messages", []), "email": (convo or {}).get("email")}


@router.get("/admin/support/chats")
async def admin_list_support_chats(status: Optional[str] = None, admin: User = Depends(require_admin)) -> list:
    q = {"status": status} if status in ("open", "resolved") else {}
    docs = await db.support_chats.find(q, {"_id": 0}).sort("updated_at", -1).to_list(200)
    out = []
    for d in docs:
        msgs = d.get("messages", [])
        out.append({"session_id": d["session_id"], "email": d.get("email"), "name": d.get("name"),
                    "user_id": d.get("user_id"), "status": d.get("status", "open"),
                    "admin_unread": bool(d.get("admin_unread")),
                    "message_count": len(msgs),
                    "last_message": (msgs[-1]["text"][:140] if msgs else ""),
                    "last_role": (msgs[-1]["role"] if msgs else ""),
                    "created_at": d.get("created_at"), "updated_at": d.get("updated_at", d.get("created_at"))})
    return out


@router.get("/admin/support/chats/open-count")
async def admin_support_open_count(admin: User = Depends(require_admin)) -> dict:
    return {"count": await db.support_chats.count_documents({"status": "open"})}


@router.post("/admin/support/chats/{session_id}/reply")
async def admin_reply_support_chat(session_id: str, body: SupportReplyIn, admin: User = Depends(require_admin)) -> dict:
    text = body.text.strip()[:2000]
    if not text:
        raise HTTPException(status_code=400, detail="Reply text is required")
    doc = await db.support_chats.find_one({"session_id": session_id}, {"_id": 0, "session_id": 1, "email": 1})
    if not doc:
        raise HTTPException(status_code=404, detail="Conversation not found")
    now = datetime.now(timezone.utc).isoformat()
    msg = {"role": "admin", "text": text, "at": now, "admin_name": admin.name or admin.email}
    await db.support_chats.update_one(
        {"session_id": session_id},
        {"$push": {"messages": msg}, "$set": {"updated_at": now, "status": "open", "admin_unread": False}})
    if doc.get("email"):
        base_url = public_base_url()
        send_chat_reply_email(doc["email"], admin.name or "Eternal Biolabs team", text, base_url)
    await log_admin_action(admin, "Replied to conversation", doc.get("email") or session_id, text[:80])
    return msg


@router.get("/admin/support/chats/{session_id}")
async def admin_get_support_chat(session_id: str, admin: User = Depends(require_admin)) -> dict:
    doc = await db.support_chats.find_one({"session_id": session_id}, {"_id": 0})
    if not doc:
        raise HTTPException(status_code=404, detail="Conversation not found")
    if doc.get("admin_unread"):
        await db.support_chats.update_one({"session_id": session_id}, {"$set": {"admin_unread": False}})
        doc["admin_unread"] = False
    return doc


@router.put("/admin/support/chats/{session_id}/status")
async def admin_set_support_chat_status(session_id: str, body: SupportStatusIn, admin: User = Depends(require_admin)) -> dict:
    if body.status not in ("open", "resolved"):
        raise HTTPException(status_code=400, detail="Status must be 'open' or 'resolved'")
    doc = await db.support_chats.find_one({"session_id": session_id}, {"_id": 0})
    if not doc:
        raise HTTPException(status_code=404, detail="Conversation not found")
    await db.support_chats.update_one({"session_id": session_id},
                                      {"$set": {"status": body.status, "updated_at": datetime.now(timezone.utc).isoformat()}})
    await log_admin_action(admin, "Resolved conversation" if body.status == "resolved" else "Reopened conversation",
                           doc.get("email") or session_id)
    return {"session_id": session_id, "status": body.status}


@router.delete("/admin/support/chats/{session_id}")
async def admin_delete_support_chat(session_id: str, admin: User = Depends(require_admin)) -> dict:
    doc = await db.support_chats.find_one({"session_id": session_id}, {"_id": 0})
    if not doc:
        raise HTTPException(status_code=404, detail="Conversation not found")
    await db.support_chats.delete_one({"session_id": session_id})
    await log_admin_action(admin, "Deleted conversation", doc.get("email") or session_id)
    return {"deleted": True}
