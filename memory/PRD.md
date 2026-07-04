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

## Implemented (2026-07-01) — MVP complete, tested 100% (iteration_1.json)
- Full catalog of 37 products (peptides + supplies) across 7 categories, prices from revivepeptides.ca (some estimated where not listed)
- Best Sellers: `featured` flag on products, homepage Best Sellers row + admin "Best Seller" toggle, /api/products?featured=true
- Inventory tracking (iter2): stock_quantity per product, admin +/-/+10 controls + form field, auto Out-of-Stock at 0, decrement on order verify, restore on cancel
- Object storage (Emergent objstore via EMERGENT_LLM_KEY): admin image upload for product photo + lab result; served publicly at /api/files/{path}
- Lab Certified badge on all thumbnails + detail; "See Lab Results" toggles product image to uploaded lab report (iter2, tested 100% iteration_2.json)
- Anti-bot on order submission (2026-07-01): honeypot field + min-time check, per-user rate limiting (8/60s), 30s cooldown between orders, and Cloudflare Turnstile CAPTCHA (ACTIVE with real keys). Account creation already bot-resistant via Google OAuth.
- Mobile UX (2026-07-03/04): grouped catalog by category sections w/ sticky search+sort bar, 2-col mobile grid, collapsible sections (incl. Best Sellers), bottom-sheet Sort & Filter
- High-impact competitive features (2026-07-04, tested 100% iteration_5.json):
  - Structured COAs: purity/lot/test date/lab + downloadable COA file per product; COA panel on product page
  - Deep product pages: long_description with headed sections, Research & References tab
  - Reviews & ratings: 1-5 stars, verified-purchase badge, one per user, avg shown on cards + detail
  - Volume discounts: qty tiers in settings (3=5%,5=8%,10=12%,15=15%), auto-applied server-side on orders; cart/checkout preview + "add X more" hint; admin tier editor
  - Reconstitution calculator on product detail (mg/mL, draw volume, syringe units, doses per vial)
- 10 seeded peptide products, category filter, product detail with qty selector
- Cart page, checkout with e-transfer instruction panel, order placement (SP-XXXXXX numbers), confirmation page, My Orders
- Emergent Google Auth (session exchange, /auth/me, logout), admin gating via `is_admin`
- Admin panel: Orders tab (status filters, highlighted match email/amount, verify/ship/complete/cancel), Products CRUD dialog, E-Transfer Settings editor
- Admin bootstrap: `ADMIN_EMAILS` env var in backend/.env (comma-separated Google emails)

## Backlog (prioritized)
- P0: User adds their real admin Google email to ADMIN_EMAILS and real e-transfer email in Admin → Settings
- P1: Email notifications on order placed/verified (needs Resend/SendGrid key)
- P1: Shipping address collection at checkout
- P2: Product image upload (object storage) instead of URL field
- P2: Order search + revenue stats in admin; shadcn AlertDialog for product delete
- P2: Inventory quantity tracking (currently boolean in_stock)

## Test Credentials
See /app/memory/test_credentials.md (seeded admin + buyer session tokens).

## Next Tasks
1. Get user's admin Google email → add to ADMIN_EMAILS, restart backend
2. User sets real e-transfer email/instructions via Admin → Settings
3. P1 items above per user preference
