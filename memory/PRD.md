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
- Admin bootstrap: `ADMIN_EMAILS` env var in backend/.env (comma-separated Google emails) — currently: redsaw.digital@gmail.com, bobridley333@gmail.com, ebiolabsltd@gmail.com (added 2026-07-05; ebiolabsltd has not logged in yet, becomes admin automatically on first Google login)

## Implemented (2026-07-05) — Branded vial images + shipping/tracking/bundles (tested iteration_6.json + browser verification)
- Branded product images for all 37 products: generator script /app/scripts/generate_labels.py rebuilds the user's 40mm×20mm label design (template inpainting of retatrudite sample + Michroma font, auto-fit/2-line long names), wraps labels cylindrically onto user's 5ml/10ml blank vial photos (per user 2026-07-05: ALL products use the 5ml vial except NAD+ 500mg/1000mg which use the 10ml vial), composes 1000×1000 store shots (vial centered at y=500, h=700/560 so nothing crops inside the 4:3 card frames). Uploaded via /app/scripts/upload_assets.py to Emergent object storage; products.image_url now /api/files/eternal-biolabs/products/{slug}.png
- Print-ready label PDFs: exact 40×20mm page size per product + combined ALL_LABELS.pdf (37 pages); Admin → Labels tab lists all with download links (GET /api/admin/labels)
- Free shipping threshold: settings free_shipping_threshold ($300 CAD) + shipping_fee ($20 flat), server-side calc in create_order (after volume discount), shipping_fee stored on order; cart nudge "Add $X more for FREE shipping" / unlocked banner, shipping rows in cart/checkout/confirmation; admin-editable in Settings → Shipping card
- Order tracking: Order.tracking_number; admin Ship button opens dialog (optional tracking) → status shipped; pencil edit for shipped/completed via PUT /api/admin/orders/{id}/tracking; customer sees tracking in My Orders + order detail
- "Bundles — Coming Soon" placeholder section on homepage (data-testid bundles-coming-soon)
- DECISION: Subscriptions CANCELLED by user (doesn't fit manual e-transfer payments)

## Code quality pass (2026-07-05, regression-tested iteration_7.json — zero regressions)
- server.py: create_order split into enforce_order_guards/build_order_items/shipping_for; update_order_status uses adjust_inventory(items, ±1); serve_file pre-inits data/content_type
- Test tokens moved to env (TEST_ADMIN_SESSION_TOKEN/TEST_BUYER_SESSION_TOKEN in backend/.env), test_iteration6.py loads via dotenv
- CartContext value memo split into pricing memo (freeShipThreshold now inside pricing)
- Nested ternaries flattened (Home, AdminOrders, AdminProducts uploader label, ProductReviews submit label); index keys replaced (ProductDetail content-based, AdminSettings tier _key uuid — _key stripped before API save)
- NOT applied (false positives): `is None` comparisons are correct Python; hook-dep warnings for module imports/setters; heavy page-component splits deferred (P2 refactor)

## Customizable e-transfer steps (2026-07-05, tested iteration_8 + retest iteration_9 — all pass)
- settings.etransfer_steps: List[str] with placeholders {AMOUNT} {ETRANSFER_EMAIL} {RECIPIENT_NAME} {YOUR_EMAIL} {ORDER_NUMBER}; defaults = original 3 steps (DEFAULT_ETRANSFER_STEPS in server.py); PUT strips empties, empty list resets to defaults
- Shared renderer /app/frontend/src/components/EtransferSteps.js substitutes placeholders (bold + testids; unknown tokens render literally); used by Checkout ({ORDER_NUMBER}→"shown after you place the order") and OrderConfirmation ({ORDER_NUMBER}→actual SP-XXX)
- Admin → Settings → "Checkout Payment Steps" editor: add/remove/edit steps with placeholder hint chips; steps held as {text,_key} in form state, mapped to strings on save

## PDF download fix (2026-07-05, verified iteration_10 — all pass)
- Bug: label PDFs opened in browser viewer tab instead of downloading. Fix: serve_file accepts ?download=1 → Content-Disposition attachment with original filename; AdminLabels links use ?download=1 + download attribute. Inline serving (product images) unchanged.

## Shipping address at checkout (2026-07-05, tested iteration_12 after iteration_11 caught lost edits — all pass)
- ShippingAddress model (name, line1, line2?, city, province, postal_code, country=Canada, phone?) required on OrderCreate; validate_shipping_address: required-field 400s + Canadian postal regex, postal normalized uppercase; stored on Order (old orders null-safe)
- Checkout: ShippingAddressForm component (13-province native select, name prefilled from account, persisted to localStorage 'shipping_address' after successful order); client validation short-circuits before captcha
- Confirmation page shows "Shipping To" box; Admin Orders shows city/province under email + full address inside Ship/tracking dialog
- CAUTION for future agents: twice this session, edits to server.py/Checkout.js were lost during testing-agent runs (file revert race). Always re-grep for critical code after a testing run before trusting state.

## Under Construction mode (2026-07-05, tested iteration_13 — all pass, mode left OFF)
- settings.under_construction bool; public GET /api/site-mode; admin-only PUT /api/admin/site-mode
- App.js gate (after AuthCallback hash check): if ON and user not admin → UnderConstruction page (logo + heading + Login button only) on ALL routes; logged-in non-admins see "administrator access only" + Sign Out; admins get the full site
- Admin panel: SiteModeToggle switch card at top of /admin (amber when ON)

## Shipping label + packing slip printing (2026-07-05, tested iteration_14 — all pass)
- Verify click → order verified → dialog "print shipping label & packing slip?" (Yes opens print popup, No skips); Printer icon on verified/shipped/completed rows reprints anytime
- /app/frontend/src/lib/printDocs.js builds a 2-page print doc: page 1 = 6×4in box label (FROM = settings.ship_from, order #, date, big SHIP TO), page 2 = packing slip (brand header, ship-to, items table #/item/dosage/qty, total units); auto window.print() on load
- settings.ship_from (multiline) editable in Admin Settings → Shipping card (settings-ship-from)

## Backlog (prioritized)
- P0: User adds their real admin Google email to ADMIN_EMAILS and real e-transfer email in Admin → Settings
- P1: Deployment readiness check so user can link custom domain eternalbiolabs.ca (run deployment_agent before deploy)
- P1: Email notifications on order placed/verified (needs Resend/SendGrid key)
- P1: Shipping address collection at checkout
- P2: Bundles feature (currently Coming Soon placeholder)
- P2: Order search + revenue stats in admin; shadcn AlertDialog for product delete
- P2: Refactor server.py (713 lines) into routers/models modules; migrate deprecated @app.on_event to lifespan

## Test Credentials
See /app/memory/test_credentials.md (seeded admin + buyer session tokens; sessions expire 2026-07-08 — reseed if expired).
Test order for tracking flows: id test-track-order-001 / SP-TRACK1 (buyer test-buyer-001, status shipped).

## Next Tasks
1. User verification of vial images / label PDFs (Admin → Labels) — regenerate via scripts if user tweaks design
2. Deployment readiness for eternalbiolabs.ca (P1)
3. Get user's admin Google email → add to ADMIN_EMAILS, restart backend; user sets real e-transfer email via Admin → Settings
