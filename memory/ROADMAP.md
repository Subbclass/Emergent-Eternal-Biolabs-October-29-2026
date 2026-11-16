# ROADMAP — Eternal Biolabs

Prioritized backlog. Completed work is recorded in CHANGELOG.md.

## P0
- Owner: REDEPLOY production (eternalbiolabs.ca) — AEO fixes, guide self-correction, affiliate payout hardening, variants/Shop-by-Goal, mobile UX, CSRF hardening and the batch-65 account-takeover fix (register linking) are preview-only until then.
- Owner: confirm Cloudflare → AI Crawl Control / "Block AI bots" is OFF on eternalbiolabs.ca (cannot be verified by UA spoofing).
- Owner: run "Generate missing" in Admin → Guides (or self-correct the 32 production drafts) and review flagged drafts.

## P1
- Campaign CRM follow-ups: Resend bounce/complaint webhook → auto-suppress; CSV import/export of subscribers; per-link click breakdown; A/B subject test; welcome email on sign-up.
- Daily Sales Digest — morning admin email summarizing yesterday's orders, revenue, open chats (use `scheduled-recurring-tasks` skill / .emergent/crons.yml rather than an in-app loop).

## P2
- Security audit P3 hardening (batch 64 report): Content-Security-Policy header (ship report-only first — Turnstile, Google OAuth, object-storage images, fonts), validate Host for /api/sitemap.xml like guide pages do, fail closed when STRIPE key unset (drop placeholder fallback), shared rate-limit store if ever multi-replica, anonymous support-chat GET by session id.
- ~~Test Alert Button~~ (done batch 76) — "send test email" beside the notification list in Settings.
- Live Visitor Count — current browsing count at the top of the Analytics tab.
- Search Terms Tracking — capture visitor search inputs to track demand.
- Guides Phase 2/3: comparison pages, related-guide links on SPA page, per-guide view counts in Analytics, dead-link flagging, French guide versions.
- Affiliates Phase 2/3: email notifications on payout, CSV exports, monthly statements, self-service application.
- Bundles feature polish (behind settings.bundles_visible); shadcn AlertDialog instead of window.confirm (AdminInbox, product delete).
- Code style: ruff UP045 (`Optional` → `X | None`) + I001 import sorting across routes/ (cosmetic; B008 Depends defaults are FastAPI-idiomatic false positives). NOTE for reviewers: zero `is None` remain in the files flagged by review rounds 3–10; new code should prefer truthiness/isinstance guards so the literal-comparison heuristic stays quiet.
- Frontend smell candidates if a detailed report ever names them: 31 silent `.catch(() => {})`, 10 `window.confirm` (→ shadcn AlertDialog), 15 nested ternaries.

## P3 / Accepted
- /api/auth/me 401 console noise for anonymous visitors (cosmetic).
- Legacy Stripe path dormant (Mintage Pay now handles card/crypto behind settings.card_payments_enabled).
- Security audit LOWs (Oct 31): narrow CORS_ORIGIN_REGEX to exact hosts; owner-check on GET /payments/status/{id}; Mongo-backed checkout/support throttles; add CSP header; checkout quantity cap.
- Delete `memory/recovered/` once eternalbiolabs.ca shows all photos (storage namespace restored via STORAGE_EMERGENT_KEY, batch 80).
- Mintage Pay flow never exercised by the agent/testing agent (owner-authored) — sandbox verification (invoice → webhook → verified) still pending.
- Super admin not demotable via env removal once stored in DB.
- No stock check at order creation (decrement at verify by design).
