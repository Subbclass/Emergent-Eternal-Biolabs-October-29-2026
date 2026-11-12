import os
import html
import asyncio
import logging
import resend

logger = logging.getLogger(__name__)


def _money(v: float) -> str:
    return f"${v:,.2f} CAD"


def _wrap(title: str, inner: str) -> str:
    return f"""<div style="background:#F7F5F2;padding:32px 16px;font-family:Arial,Helvetica,sans-serif;color:#1A1A1A;">
  <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="max-width:560px;margin:0 auto;background:#ffffff;border:1px solid #DDD7CF;border-radius:8px;">
    <tr><td style="padding:24px 32px;border-bottom:2px solid #8C7B6B;">
      <span style="font-size:18px;letter-spacing:4px;font-weight:bold;">ETERNAL BIOLABS</span>
    </td></tr>
    <tr><td style="padding:28px 32px;">
      <h1 style="font-size:20px;margin:0 0 16px 0;">{title}</h1>
      {inner}
    </td></tr>
    <tr><td style="padding:18px 32px;border-top:1px solid #DDD7CF;font-size:12px;color:#6E675F;">
      All products are intended strictly for laboratory research purposes only and are not for human or veterinary use.
    </td></tr>
  </table>
</div>"""


def _item_row(i: dict) -> str:
    qty = i["quantity"]
    orig = round(i["price"] * qty, 2)
    pct = float(i.get("discount_percent") or 0)
    name = (f"{html.escape(i['name'])} "
            f"<span style='color:#6E675F;'>{html.escape(i.get('dosage', '') or '')}</span>")
    if pct > 0:
        saved = round(orig * pct / 100, 2)
        final = round(orig - saved, 2)
        name += (f"<br><span style='color:#2D6A4F;font-size:12px;'>−{pct:g}% bulk discount "
                 f"(save {_money(saved)})</span>")
        price = (f"<span style='text-decoration:line-through;color:#9A9088;'>{_money(orig)}</span><br>"
                 f"<strong style='color:#2D6A4F;'>{_money(final)}</strong>")
    else:
        price = _money(orig)
    return (f"<tr><td style='padding:6px 0;border-bottom:1px solid #EFEBE6;'>{name}</td>"
            f"<td align='center' style='padding:6px 8px;border-bottom:1px solid #EFEBE6;'>×{qty}</td>"
            f"<td align='right' style='padding:6px 0;border-bottom:1px solid #EFEBE6;'>{price}</td></tr>")


def _coupon_lines(order: dict) -> str:
    applied = order.get("coupons_applied") or []
    if not applied and order.get("coupon_discount"):
        applied = [{"code": order.get("coupon_code") or "", "discount": order["coupon_discount"]}]
    out = ""
    for a in applied:
        code = html.escape(a.get("code") or "")
        out += (f"<tr><td colspan='2' style='padding:6px 0;color:#2D6A4F;'>Coupon {code}</td>"
                f"<td align='right' style='padding:6px 0;color:#2D6A4F;'>−{_money(a.get('discount', 0))}</td></tr>")
    return out


def _summary_row(label: str, amount: str, color: str = "", bold: bool = False) -> str:
    style = "padding:6px 0;" + (f"color:{color};" if color else "")
    if bold:
        style = "padding:10px 0;font-weight:bold;border-top:1px solid #DDD7CF;"
    return f"<tr><td colspan='2' style='{style}'>{label}</td><td align='right' style='{style}'>{amount}</td></tr>"


def _discount_lines(order: dict) -> str:
    items = order.get("items", [])
    per_line_discounts = any(float(i.get("discount_percent") or 0) > 0 for i in items)
    out = ""
    if order.get("discount_amount") and not per_line_discounts:
        out += _summary_row("Bulk discounts", f"−{_money(order['discount_amount'])}", "#2D6A4F")
    out += _coupon_lines(order)
    if order.get("etransfer_discount"):
        out += _summary_row("e-Transfer discount", f"−{_money(order['etransfer_discount'])}", "#2D6A4F")
    if order.get("rewards_discount"):
        out += _summary_row("Rewards applied", f"−{_money(order['rewards_discount'])}", "#8A6D2F")
    return out


def _charge_lines(order: dict) -> str:
    out = ""
    if order.get("package_protection"):
        out += _summary_row("Package Protection (signature on delivery)", _money(order["package_protection"]))
    ship = order.get("shipping_fee", 0)
    ship_label = "Express — Canada Post Xpresspost™" if order.get("shipping_method") == "express" else "Standard — Canada Post Expedited Parcel™"
    out += _summary_row(f"Shipping <span style='color:#6E675F;font-size:12px;'>({ship_label})</span>", _money(ship) if ship else "FREE")
    if order.get("card_fee"):
        out += _summary_row("Card processing fee", _money(order["card_fee"]))
    return out


def _items_table(order: dict) -> str:
    rows = "".join(_item_row(i) for i in order.get("items", []))
    extras = _discount_lines(order) + _charge_lines(order)
    total = _summary_row("Total", _money(order["total"]), bold=True)
    return f"<table role='presentation' width='100%' cellpadding='0' cellspacing='0' style='font-size:14px;margin:16px 0;'>{rows}{extras}{total}</table>"


def _steps_list(order: dict, settings: dict) -> str:
    steps = settings.get("etransfer_steps") or []
    values = {
        "AMOUNT": _money(order["total"]),
        "ETRANSFER_EMAIL": settings.get("etransfer_email", ""),
        "RECIPIENT_NAME": settings.get("etransfer_name", ""),
        "YOUR_EMAIL": order.get("email", ""),
        "ORDER_NUMBER": order.get("order_number", ""),
    }
    items = []
    for s in steps:
        text = html.escape(s).replace("\n", "<br>")
        for k, v in values.items():
            text = text.replace("{" + k + "}", f"<strong style='color:#6B5D50;'>{html.escape(str(v))}</strong>")
        items.append(f"<li style='margin:0 0 10px 0;line-height:1.5;'>{text}</li>")
    return "<ol style='padding-left:20px;margin:12px 0;font-size:14px;'>" + "".join(items) + "</ol>"


def _address_block(order: dict) -> str:
    a = order.get("shipping_address")
    if not a:
        return ""
    lines = [a.get("name", ""), a.get("line1", "")]
    if a.get("line2"):
        lines.append(a["line2"])
    lines.append(f"{a.get('city', '')}, {a.get('province', '')} {a.get('postal_code', '')}")
    body = "<br>".join(html.escape(line) for line in lines if line)
    return (f"<div style='background:#F7F5F2;border:1px solid #DDD7CF;border-radius:6px;padding:14px 16px;"
            f"font-size:13px;margin:16px 0;'><strong style='font-size:11px;letter-spacing:2px;color:#6E675F;'>SHIP TO</strong><br>{body}</div>")


def _order_link(base_url: str, order: dict, label: str = "View Order Status") -> str:
    if not base_url or not order.get("id"):
        return ""
    url = f"{base_url}/order/{order['id']}"
    return (f"<p style='margin:20px 0 8px 0;'><a href='{url}' style='background:#8C7B6B;color:#ffffff;text-decoration:none;"
            f"padding:12px 28px;border-radius:999px;font-size:12px;letter-spacing:2px;text-transform:uppercase;"
            f"font-weight:bold;display:inline-block;'>{label}</a></p>"
            f"<p style='font-size:11px;color:#6E675F;margin:0 0 12px 0;'>Sign in with the Google account you ordered with to view it.</p>")


def _build(kind: str, order: dict, settings: dict, base_url: str = "") -> tuple[str, str]:
    num = order.get("order_number", "")
    if kind == "placed":
        subject = f"Order {num} received — how to pay by e-Transfer"
        inner = (
            "<p style='font-size:14px;line-height:1.6;margin:0 0 8px 0;'>Thanks for your order! It is <strong>pending</strong> until we receive your Interac e-Transfer.</p>"
            + _items_table(order)
            + "<h2 style='font-size:15px;margin:20px 0 6px 0;'>How to pay</h2>"
            + _steps_list(order, settings)
            + f"<p style='font-size:13px;color:#6E675F;line-height:1.6;'>{html.escape(settings.get('instructions', '')).replace(chr(10), '<br>')}</p>"
            + _order_link(base_url, order)
            + _address_block(order)
        )
        return subject, _wrap(subject, inner)
    if kind == "verified":
        subject = f"Payment received — order {num} confirmed"
        pts = order.get("points_earned") or 0
        pts_html = (f"<p style='font-size:14px;line-height:1.6;margin:12px 0;background:#F6F1E7;border:1px solid #D4B36A;"
                    f"border-radius:8px;padding:10px 14px;color:#1A1A1A;'>🎁 You earned <strong style='color:#8A6D2F;'>{pts} reward points</strong> "
                    f"on this order — apply them for a discount on your next checkout.</p>") if pts else ""
        if order.get("payment_method") in ("card", "crypto"):
            paid_by = "card" if order.get("payment_method") == "card" else "crypto"
            intro = (f"<p style='font-size:14px;line-height:1.6;margin:0 0 8px 0;'>Your {paid_by} payment was received and your order is "
                     "<strong>confirmed</strong>. We're preparing it for shipment.</p>")
        else:
            intro = "<p style='font-size:14px;line-height:1.6;margin:0 0 8px 0;'>We've matched your e-Transfer and your order is <strong>confirmed</strong>. We're preparing it for shipment.</p>"
        inner = intro + _items_table(order) + pts_html + _order_link(base_url, order) + _address_block(order)
        return subject, _wrap(subject, inner)
    # shipped
    subject = f"Order {num} has shipped"
    tracking = (order.get("tracking_number") or "").strip()
    track_html = (f"<div style='background:#F6F1E7;border:1px solid #D4B36A;border-radius:6px;padding:14px 16px;margin:16px 0;'>"
                  f"<span style='font-size:11px;letter-spacing:2px;color:#6E675F;'>TRACKING NUMBER</span><br>"
                  f"<strong style='font-size:16px;'>{html.escape(tracking)}</strong></div>") if tracking else ""
    inner = (
        "<p style='font-size:14px;line-height:1.6;margin:0 0 8px 0;'>Your order is on its way.</p>"
        + track_html + _order_link(base_url, order, "Track Your Order") + _items_table(order) + _address_block(order)
    )
    return subject, _wrap(subject, inner)


def _resend_sender(recipients: list) -> str | None:
    """Returns the configured sender address, or None when sending isn't possible."""
    api_key = os.environ.get("RESEND_API_KEY", "").strip()
    if not api_key or not recipients:
        return None
    resend.api_key = api_key
    return os.environ.get("SENDER_EMAIL", "").strip() or "onboarding@resend.dev"


def _admin_link(base_url: str, label: str) -> str:
    return (f"<p style='margin:16px 0;'><a href='{base_url}/admin' "
            f"style='color:#8C7B6B;font-weight:bold;text-decoration:none;'>{label}</a></p>"
            if base_url else "")


def _send_to_many(params_base: dict, recipients: list, label: str) -> None:
    """Fire-and-forget fan-out of one email to several recipients."""
    async def _send() -> None:
        sent = 0
        for to in recipients:
            try:
                result = await asyncio.to_thread(resend.Emails.send, {**params_base, "to": [to]})
                sent += 1
                logger.info(f"Sent {label} to {to} (id={result.get('id')})")
            except Exception as e:
                logger.error(f"{label} failed -> {to}: {e}")
            await asyncio.sleep(0.15)
        logger.info(f"{label}: delivered to {sent}/{len(recipients)} recipient(s)")

    asyncio.create_task(_send())


def send_stock_alert_email(to: str, product: dict, base_url: str = "") -> None:
    """One-time back-in-stock notification. No-op when RESEND_API_KEY is not configured."""
    api_key = os.environ.get("RESEND_API_KEY", "").strip()
    if not api_key:
        logger.info(f"RESEND_API_KEY not set — skipping stock alert for {product.get('name')}")
        return
    sender = os.environ.get("SENDER_EMAIL", "").strip() or "onboarding@resend.dev"
    resend.api_key = api_key
    name = f"{product.get('name', '')} {product.get('dosage', '') or ''}".strip()
    subject = f"{name} is back in stock"
    link = f"{base_url}/product/{product['id']}" if base_url else ""
    button = (f"<p style='margin:20px 0;'><a href='{link}' style='background:#8C7B6B;color:#ffffff;text-decoration:none;"
              f"padding:12px 28px;border-radius:999px;font-size:12px;letter-spacing:2px;text-transform:uppercase;"
              f"font-weight:bold;display:inline-block;'>Shop Now</a></p>") if link else ""
    inner = (
        f"<p style='font-size:14px;line-height:1.6;margin:0 0 8px 0;'>Good news — <strong>{html.escape(name)}</strong> "
        f"({_money(product.get('price', 0))}) is available again.</p>"
        + button
        + "<p style='font-size:12px;color:#6E675F;line-height:1.6;'>You asked us to notify you when this product "
          "restocked. This is a one-time notification — you won't receive further emails about it.</p>"
    )
    params = {"from": f"Eternal Biolabs <{sender}>", "to": [to], "subject": subject, "html": _wrap(subject, inner)}

    async def _send() -> None:
        for attempt in (1, 2):
            try:
                result = await asyncio.to_thread(resend.Emails.send, params)
                logger.info(f"Sent stock alert for {name} to {to} (id={result.get('id')})")
                return
            except Exception as e:
                logger.error(f"Stock alert email failed for {to} (attempt {attempt}): {e}")
                if attempt == 1:
                    await asyncio.sleep(5)

    asyncio.create_task(_send())


def send_referral_reward_email(to: str, friend_name: str, base_url: str = "") -> None:
    """Tell the referrer they just earned referral points. No-op without RESEND_API_KEY."""
    api_key = os.environ.get("RESEND_API_KEY", "").strip()
    if not api_key:
        logger.info(f"RESEND_API_KEY not set — skipping referral reward email for {to}")
        return
    sender = os.environ.get("SENDER_EMAIL", "").strip() or "onboarding@resend.dev"
    resend.api_key = api_key
    subject = "You earned 100 reward points!"
    friend = html.escape(friend_name or "Your friend")
    button = (f"<p style='margin:20px 0;'><a href='{base_url}' style='background:#8C7B6B;color:#ffffff;text-decoration:none;"
              f"padding:12px 28px;border-radius:999px;font-size:12px;letter-spacing:2px;text-transform:uppercase;"
              f"font-weight:bold;display:inline-block;'>Shop &amp; Redeem</a></p>") if base_url else ""
    inner = (
        f"<p style='font-size:14px;line-height:1.6;margin:0 0 8px 0;'>Great news — <strong>{friend}</strong> "
        "signed up with your referral and their first order was just paid.</p>"
        "<p style='font-size:14px;line-height:1.6;margin:12px 0;background:#F6F1E7;border:1px solid #D4B36A;"
        "border-radius:8px;padding:10px 14px;'>🎁 <strong style='color:#8A6D2F;'>100 reward points</strong> "
        "have been added to your account — apply them for a discount at checkout.</p>"
        + button
        + "<p style='font-size:12px;color:#6E675F;line-height:1.6;'>Keep sharing your referral link — "
          "you earn 100 points every time a friend's first order is paid.</p>"
    )
    params = {"from": f"Eternal Biolabs <{sender}>", "to": [to], "subject": subject, "html": _wrap(subject, inner)}

    async def _send() -> None:
        for attempt in (1, 2):
            try:
                result = await asyncio.to_thread(resend.Emails.send, params)
                logger.info(f"Sent referral reward email to {to} (id={result.get('id')})")
                return
            except Exception as e:
                logger.error(f"Referral reward email failed for {to} (attempt {attempt}): {e}")
                if attempt == 1:
                    await asyncio.sleep(5)

    asyncio.create_task(_send())


def send_low_stock_email(product: dict, new_qty: int, threshold: int, recipients: list, base_url: str = "") -> None:
    """Alert the admin team when a product drops to/below the low-stock threshold. No-op without RESEND_API_KEY."""
    sender = _resend_sender(recipients)
    if not sender:
        return
    name = f"{product.get('name', '')} {product.get('dosage', '') or ''}".strip()
    subject = f"Low stock alert: {name} — {new_qty} left"
    inner = (
        f"<p style='font-size:14px;line-height:1.6;margin:0 0 8px 0;'><strong>{html.escape(name)}</strong> just dropped to "
        f"<strong style='color:#C0392B;'>{new_qty} unit{'s' if new_qty != 1 else ''}</strong> in stock "
        f"(your alert threshold is {threshold}).</p>"
        "<p style='font-size:13px;color:#6E675F;line-height:1.6;'>This alert fires once each time stock crosses the threshold — "
        "restocking resets it.</p>" + _admin_link(base_url, "Open the admin panel to restock →")
    )
    _send_to_many({"from": f"Eternal Biolabs <{sender}>", "subject": subject, "html": _wrap(subject, inner)},
                  recipients, f"low stock alert for {name}")


def _review_items_table(order: dict, base_url: str) -> str:
    """Product rows (bundles excluded) with per-product review links."""
    products = [i for i in order.get("items", []) if not str(i.get("product_id", "")).startswith("bundle:")]
    rows = ""
    for i in products:
        name = f"{i.get('name', '')} {i.get('dosage', '') or ''}".strip()
        link = f"{base_url}/product/{i['product_id']}" if base_url else ""
        btn = (f"<a href='{link}' style='color:#8C7B6B;font-weight:bold;text-decoration:none;font-size:13px;'>Leave a review →</a>"
               if link else "")
        rows += (f"<tr><td style='padding:8px 0;border-bottom:1px solid #EFEBE6;font-size:14px;'>{html.escape(name)}</td>"
                 f"<td align='right' style='padding:8px 0;border-bottom:1px solid #EFEBE6;'>{btn}</td></tr>")
    return f"<table role='presentation' width='100%' cellpadding='0' cellspacing='0' style='margin:16px 0;'>{rows}</table>" if rows else ""


def send_review_reminder_email(order: dict, base_url: str = "", delay_days: int = 10) -> None:
    """Post-delivery review invitation. No-op when RESEND_API_KEY is not configured."""
    api_key = os.environ.get("RESEND_API_KEY", "").strip()
    if not api_key:
        logger.info(f"RESEND_API_KEY not set — skipping review reminder for {order.get('order_number')}")
        return
    to = order.get("email")
    if not to:
        return
    sender = os.environ.get("SENDER_EMAIL", "").strip() or "onboarding@resend.dev"
    resend.api_key = api_key
    num = order.get("order_number", "")
    subject = f"How's your research going? Review your order {num}"
    inner = (
        f"<p style='font-size:14px;line-height:1.6;margin:0 0 8px 0;'>It's been about {delay_days} days since your order was delivered — "
        "we'd love to hear how it's working out. A quick rating helps other researchers choose with confidence.</p>"
        "<p style='font-size:14px;line-height:1.6;margin:0 0 8px 0;background:#F6F1E7;border:1px solid #D4B36A;"
        "border-radius:8px;padding:10px 14px;'><strong>Bonus:</strong> every product you review earns "
        "<strong>20 reward points</strong> toward a discount on your next order.</p>"
        + _review_items_table(order, base_url)
        + "<p style='font-size:12px;color:#6E675F;line-height:1.6;'>Sign in with the account you ordered with to post your review. "
          "This is a one-time reminder — you won't receive another email about this order.</p>"
    )
    params = {"from": f"Eternal Biolabs <{sender}>", "to": [to], "subject": subject, "html": _wrap(subject, inner)}

    async def _send() -> None:
        for attempt in (1, 2):
            try:
                result = await asyncio.to_thread(resend.Emails.send, params)
                logger.info(f"Sent review reminder for {num} to {to} (id={result.get('id')})")
                return
            except Exception as e:
                logger.error(f"Review reminder failed for {num} (attempt {attempt}): {e}")
                if attempt == 1:
                    await asyncio.sleep(5)

    asyncio.create_task(_send())


def send_order_email(kind: str, order: dict, settings: dict, base_url: str = "") -> None:
    api_key = os.environ.get("RESEND_API_KEY", "").strip()
    if not api_key:
        logger.info(f"RESEND_API_KEY not set — skipping '{kind}' email for {order.get('order_number')}")
        return
    sender = os.environ.get("SENDER_EMAIL", "").strip() or "onboarding@resend.dev"
    resend.api_key = api_key
    to = order.get("email")
    if not to:
        return
    subject, body = _build(kind, order, settings, base_url)
    params = {"from": f"Eternal Biolabs <{sender}>", "to": [to], "subject": subject, "html": body}

    async def _send() -> None:
        for attempt in (1, 2):
            try:
                result = await asyncio.to_thread(resend.Emails.send, params)
                logger.info(f"Sent '{kind}' email for {order.get('order_number')} to {to} (id={result.get('id')})")
                return
            except Exception as e:
                logger.error(f"Email '{kind}' failed for {order.get('order_number')} (attempt {attempt}): {e}{_hint(e)}")
                if attempt == 1:
                    await asyncio.sleep(5)

    asyncio.create_task(_send())


def _hint(e: Exception) -> str:
    msg = str(e).lower()
    if "api key is invalid" in msg or "restricted_api_key" in msg:
        return " — RESEND_API_KEY was rejected by Resend: the key was revoked or rotated. Save a new key to restore all email."
    if "domain is not verified" in msg or "not verified" in msg:
        return " — the SENDER_EMAIL domain is not verified in Resend."
    return ""


def send_test_email(to: str, base_url: str = "") -> dict:
    """Synchronous diagnostic send used by the admin 'Send test email' button; raises on failure."""
    api_key = os.environ.get("RESEND_API_KEY", "").strip()
    if not api_key:
        raise RuntimeError("RESEND_API_KEY is not configured — no email can be sent until a Resend key is saved.")
    sender = os.environ.get("SENDER_EMAIL", "").strip() or "onboarding@resend.dev"
    resend.api_key = api_key
    inner = ("<p style='font-size:14px;line-height:1.6;margin:0 0 8px 0;'>This is a test message from your store's admin settings. "
             "If you're reading it, order confirmations, status updates and admin alerts are being delivered.</p>"
             f"<p style='font-size:12px;color:#6E675F;margin:0;'>Sender: {sender}" + (f" · Site: {base_url}" if base_url else "") + "</p>")
    try:
        result = resend.Emails.send({"from": f"Eternal Biolabs <{sender}>", "to": [to],
                                     "subject": "Test email — Eternal Biolabs notifications", "html": _wrap("Email delivery test", inner)})
    except Exception as e:
        logger.error(f"Test email to {to} failed: {e}{_hint(e)}")
        raise RuntimeError(f"{e}{_hint(e)}") from e
    else:
        logger.info(f"Sent test email to {to} (id={result.get('id')})")
        return {"ok": True, "id": result.get("id"), "to": to, "sender": sender}



def send_new_chat_email(who: str, preview: str, recipients: list, base_url: str = "") -> None:
    """Alert the admin team when a brand-new support chat conversation starts. No-op without RESEND_API_KEY."""
    sender = _resend_sender(recipients)
    if not sender:
        return
    subject = f"New support chat from {who}"
    inner = (
        f"<p style='font-size:14px;line-height:1.6;margin:0 0 8px 0;'><strong>{html.escape(who)}</strong> just started a "
        f"conversation with the support assistant:</p>"
        f"<blockquote style='margin:0 0 8px 0;padding:10px 14px;background:#F7F5F2;border-left:3px solid #8C7B6B;"
        f"font-size:13px;color:#1A1A1A;'>{html.escape(preview)}</blockquote>"
        "<p style='font-size:13px;color:#6E675F;line-height:1.6;'>The AI assistant replies instantly — jump in from the "
        "admin Inbox if a human touch is needed.</p>" + _admin_link(base_url, "Open the admin Inbox to reply →")
    )
    _send_to_many({"from": f"Eternal Biolabs <{sender}>", "subject": subject, "html": _wrap(subject, inner)},
                  recipients, f"new-chat alert from {who}")


def send_chat_activity_email(who: str, preview: str, recipients: list, base_url: str = "") -> None:
    """Alert the team when a customer replies to a chat nobody has read yet. No-op without RESEND_API_KEY."""
    sender = _resend_sender(recipients)
    if not sender:
        return
    subject = f"New chat message from {who}"
    inner = (
        f"<p style='font-size:14px;line-height:1.6;margin:0 0 8px 0;'><strong>{html.escape(who)}</strong> sent a new "
        f"message in an existing support conversation:</p>"
        f"<blockquote style='margin:0 0 8px 0;padding:10px 14px;background:#F7F5F2;border-left:3px solid #8C7B6B;"
        f"font-size:13px;color:#1A1A1A;'>{html.escape(preview)}</blockquote>"
        "<p style='font-size:13px;color:#6E675F;line-height:1.6;'>You'll get one alert per burst of unread messages — "
        "opening the conversation in the admin Inbox resets it.</p>" + _admin_link(base_url, "Open the admin Inbox to reply →")
    )
    _send_to_many({"from": f"Eternal Biolabs <{sender}>", "subject": subject, "html": _wrap(subject, inner)},
                  recipients, f"chat-activity alert from {who}")


def _new_order_alert_content(order: dict, base_url: str) -> tuple[str, str]:
    num = order.get("order_number", "")
    method = {"card": "debit card", "crypto": "crypto"}.get(order.get("payment_method"), "e-Transfer")
    subject = f"New order {num} — {_money(order.get('total', 0))} ({method})"
    customer = html.escape(order.get("customer_name") or order.get("email") or "A customer")
    email = html.escape(order.get("email") or "")
    inner = (
        f"<p style='font-size:14px;line-height:1.6;margin:0 0 8px 0;'><strong>{customer}</strong> "
        f"({email}) just placed order <strong>{html.escape(num)}</strong> paying by <strong>{method}</strong>.</p>"
        + _items_table(order) + _address_block(order) + _admin_link(base_url, "Open the admin panel →")
    )
    return subject, _wrap(subject, inner)


def send_new_order_alert_email(order: dict, recipients: list, base_url: str = "") -> None:
    """Alert the team the moment a new order is placed. No-op without RESEND_API_KEY."""
    sender = _resend_sender(recipients)
    if not sender:
        return
    subject, body = _new_order_alert_content(order, base_url)
    _send_to_many({"from": f"Eternal Biolabs <{sender}>", "subject": subject, "html": body},
                  recipients, f"new-order alert for {order.get('order_number', '')}")


def send_chat_reply_email(to: str, admin_name: str, reply_text: str, base_url: str = "") -> None:
    """Email the customer a copy of a human support reply. No-op without RESEND_API_KEY."""
    api_key = os.environ.get("RESEND_API_KEY", "").strip()
    if not api_key or not to:
        return
    sender = os.environ.get("SENDER_EMAIL", "").strip() or "onboarding@resend.dev"
    resend.api_key = api_key
    subject = "Reply from Eternal Biolabs support"
    link = (f"<p style='margin:16px 0;'><a href='{base_url}' "
            f"style='color:#8C7B6B;font-weight:bold;text-decoration:none;'>Continue the conversation on our site →</a></p>"
            if base_url else "")
    inner = (
        f"<p style='font-size:14px;line-height:1.6;margin:0 0 8px 0;'><strong>{html.escape(admin_name)}</strong> "
        f"from the Eternal Biolabs team replied to your support chat:</p>"
        f"<blockquote style='margin:0 0 8px 0;padding:10px 14px;background:#F7F5F2;border-left:3px solid #8C7B6B;"
        f"font-size:13px;color:#1A1A1A;white-space:pre-line;'>{html.escape(reply_text)}</blockquote>"
        "<p style='font-size:13px;color:#6E675F;line-height:1.6;'>Open the chat bubble in the bottom corner of our site "
        "to keep the conversation going — your messages are saved.</p>" + link
    )
    params = {"from": f"Eternal Biolabs <{sender}>", "to": [to], "subject": subject, "html": _wrap(subject, inner)}

    async def _send() -> None:
        try:
            result = await asyncio.to_thread(resend.Emails.send, params)
            logger.info(f"Sent chat reply copy to {to} (id={result.get('id')})")
        except Exception as e:
            logger.error(f"Chat reply email failed -> {to}: {e}")

    asyncio.create_task(_send())
