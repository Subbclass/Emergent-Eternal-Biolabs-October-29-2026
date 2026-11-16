# PRD — Eternal Biolabs (Online Store)

## Brand (updated 2026-07-01 from user's label sample)
- Name: Eternal Biolabs. Logo: EB monogram (cropped from user asset → /app/frontend/public/eb-logo.png, transparent bg)
- Colors: warm off-white #F7F5F2 bg, charcoal #1A1A1A text, metallic taupe #8C7B6B accent (replaced gold), borders #DDD7CF
- Fonts: Michroma (display/headings, uppercase tracked) + Outfit (body). Sunburst background kept, tinted taupe.

## Original Problem Statement
"Online Store" — clarified with user: peptides store, Emergent-managed Google social login, payment via Interac e-Transfer instructions on checkout (editable in admin), admin panel with product CRUD + pending-order verification (match dollar amount + sender email), light theme with gold highlights and sunburst background.

## Architecture
- FastAPI backend (port 8001, /api prefix) + MongoDB (motor) + React 19 frontend (CRA/craco, Tailwind, shadcn)
- Auth: Emergent-managed Google OAuth. Sessions in `user_sessions` (httpOnly cookie `session_token`, 7-day expiry, Bearer fallback). Custom UUID `user_id`, all queries exclude `_id`.
- Cart: client-side (localStorage) via CartContext. Order totals computed server-side.
- Collections: users, user_sessions, products, orders, settings.

## User Personas
1. Researcher/buyer — browses catalog, adds to cart, checks out, pays by e-Transfer, tracks order status.
2. Store admin — manages products, edits e-transfer settings, verifies pending orders by matching amount + sender email.

## Core Requirements (static)
- Product catalog (categories: Recovery, Growth Hormone, Metabolic, Cosmetic, Wellness), product detail, cart, checkout
- E-transfer payment instructions on checkout/confirmation, editable in admin
- Google login required for checkout (email used for payment matching)
- Admin: product CRUD, order verification workflow (pending → verified → shipped → completed / cancelled), settings
- Design: light theme, gold (#D4AF37), sunburst background, Cormorant Garamond + Outfit fonts


## Memory layout
- **PRD.md** (this file) — static: brand, problem statement, architecture, personas, core requirements, current-state snapshot.
- **CHANGELOG.md** — every implemented batch with dates + how it was verified (batches 1–56).
- **ROADMAP.md** — prioritized open backlog (P0/P1/P2/P3).
- **test_credentials.md** — seeded test accounts/session tokens (preview-only).

## Current-state snapshot (2026-11, after batch 90)
- Object storage: Emergent objstore authenticated with `STORAGE_EMERGENT_KEY` (fallback EMERGENT_LLM_KEY); key is injected into the backend process env, not .env.
- Scheduled work: platform crons in `.emergent/crons.yml` (review-requests daily 10:00 Toronto, 10 days after delivery, +20 pts). No in-process loops for schedules.
- Social proof: 6 imported product reviews + 19 store testimonials (+2 shown on zero-review product pages) (`imported_reviews.py`, seeded at startup, tombstone-aware deletes); `TestimonialStrip` on Home + Shop; `GET /api/testimonials`.
- Production: https://eternalbiolabs.ca (Cloudflare) — needs REDEPLOY to receive batches 85–90 (shop quick-add, CoA archive, v4 white-studio product photos, white-studio bundle heroes, auto product render, email campaign CRM + campaign-dispatch cron).
- Email campaign CRM (`backend/campaigns.py`, `routes/campaigns.py`, admin tab Campaigns): customers + footer sign-ups, 5 segments, branded composer + featured products + AI draft, send now / schedule (15-min cron), open/click/unsubscribe reporting. Unsubscribe = permanent `suppressions` entry checked at audience build AND per send; only the address owner can re-opt-in (confirmation link or account switch). CASL footer (from name, mailing address, unsubscribe) + consent_events log.
- Product/bundle media: deterministic white-studio renders (`backend/studio_render.py`, master + label assets in `backend/assets/studio/`); manifests `backend/product_images_v2.json` (v4) and `backend/bundle_images.json` (v1) are applied once at startup by `product_images.py` (`image_version` pin, `image_url_prev` kept). New products without a photo get their render automatically; bundle heroes are Gemini compositions of the v4 vials on the same white reflective backdrop (`bundle_ai.py`, bulk `?all=true` re-shoot).
- Backend split into modules: core.py, storage.py, models.py, deps.py, seed.py, routes/{auth,catalog,store,orders,users,support,bulletin,guides,aeo}.py; server.py is app assembly.
- Payments: Interac e-Transfer (manual verify) live; **Mintage Pay** debit card + crypto (USDC/USDT) behind settings.card_payments_enabled (owner-authored Oct 29 via GitHub: `backend/mintage.py`, `POST /api/mintage/webhook` signed, pop-up checkout `frontend/src/lib/mintagePay.js`; needs MINTAGE_API_KEY + MINTAGE_WEBHOOK_SECRET in production). Legacy Stripe sessions only via `/stripe/webhook` + status poll. **e-Transfer discount**: settings.etransfer_discount_enabled (default off) / etransfer_discount_percent (default 5), stackable — applied to the post-bulk/post-coupon merchandise total before rewards/shipping; stored as Order.etransfer_discount. Admin Orders rows show a payment-method badge (e-Transfer / Debit Card / Credit Card (card + stripe_session_id) / Crypto); Admin Stats has a "Payment Methods (paid orders)" breakdown (`payment_methods` in GET /api/admin/stats).
- Auth: Emergent Google OAuth + email/password (bcrypt, same session cookie); register never links onto an existing email; signed-in users add/change a password via POST /auth/set-password (My Orders → Add a password); `has_password` on /auth/me. Roles customer < admin < super < general (env-driven).
- Storefront IA: homepage = hero + trust strip + 7 'Shop by research goal' tiles + Best Sellers; /shop = Shop All with search/sort/goal pills (URL-synced); /shop/{goal-slug} = per-goal landing pages (goal names are a display layer in frontend/src/lib/goals.js over the unchanged DB categories).
- Commerce: 37 product SKUs grouped by name into 29 storefront listings (vial-size selector on product page, family-wide reviews; GET /api/products/{id}/variants), bundles, coupons (percent/fixed, once-per-user, affiliate commissions + cash/points payouts), volume tiers, rewards points, referrals (+100/+100), manual/automatic shipping rates, free-shipping threshold.
- Content/AEO: Research Bulletin (Claude + web_search harvest, weekly autogen), Peptide Research Guides (Claude generation → dosing/source screens → one self-correction pass → draft/published), plain-HTML crawler surfaces `/api/g/{slug}`, `/api/g/about`, `/api/g/product/{id}`, `/api/g/study/{id}`, `/api/g/lab-results`, `/api/g/store-faq`, `/api/g/bulletin`, `/api/llms.txt`, `/api/llms-full.txt`, host-aware `/api/sitemap.xml`, robots.txt with explicit AI-bot allows. Plain pages are self-canonical; SPA guide pages canonical → plain page.
- Admin: orders (search/sort/bulk delete/notes/print label+slip/AI tracking OCR), products, inventory, lab results, bundles, coupons+affiliates, users/roles/block, settings, analytics, inbox (AI chatbot + human reply), bulletin, guides, labels, activity log, blocked-checkout log, notification emails (Resend).
- Anti-bot: Cloudflare Turnstile (ARMED) + rate limits + cooldown (honeypot removed after false positives).
- Test suite: ~595 pytest across tests/ (xdist -n 2 loadscope; conftest reseeds shared accounts). Order-path tests require TURNSTILE_SECRET_KEY blanked then RESTORED.

## Test Credentials
See /app/memory/test_credentials.md.
