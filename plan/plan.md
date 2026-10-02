# Peptide Research Guides (AEO) + Affiliate Accounts with Point Payouts

Eternal Biolabs gains a citation-backed research guide for every peptide type it sells — written so AI assistants and search engines can quote the site as a source — each with one-click buttons to the matching products.
Affiliate coupon codes can be tied to real customer accounts, settled in dollars or in reward points (partially or in full), with every payout recorded in a history the affiliate can see themselves.

## Who it's for

- Researchers and shoppers who want a plain-language, referenced overview of what a peptide is and what it is being studied for — without dosing or protocol advice.
- AI assistants, answer engines and search crawlers that need clean, structured, machine-readable pages to cite.
- The store owner/admins who manage guide content and settle affiliate commissions.
- Affiliates (existing customers) who want to see what they have earned and been paid.

## Core features and experience

### Part 1 — Peptide research guides

- **One guide per peptide type** for everything in the catalog (dosage variants such as BPC-157 5 mg / 10 mg share one guide; supplies like bacteriostatic water and syringes are excluded). Guides are grouped by store category (Recovery, Growth Hormone, Metabolic, Cosmetic, Wellness…) in a new "Peptide Guides" section at the top of the Research page; the existing study feed stays below it.
- **Guide page structure** (modelled on the Red Fox Peptides guides, minus anything about dosing):
  1. Quick Answer — a 2–3 sentence summary an AI can lift verbatim.
  2. What it is — origin, class of compound, how it was discovered.
  3. What it is being researched for — each research area as a short, plain-language paragraph (e.g. "tendon and ligament repair", "glycaemic control and weight regulation").
  4. How it is thought to work — mechanism in accessible language.
  5. Where the evidence stands — honest split between cell/animal studies and human trials, including gaps.
  6. Frequently asked questions — 6–10 question-and-answer pairs phrased the way people ask search engines and chatbots.
  7. Glossary — a few key terms.
  8. References — numbered list, every entry linking to a credible source (PubMed/PMC, ClinicalTrials.gov, journal DOI, regulator pages). Descriptive claims in the body carry inline reference numbers.
  - "Last reviewed" date, attribution to the Eternal Biolabs Research Desk, and a research-use-only notice on every guide.
  - **Strictly no dosing**: no doses, schedules, reconstitution amounts, injection technique, cycling or "protocols". An automatic screen checks every generated guide for dosing language before it can go live; anything flagged is held as a draft for an admin instead of being published.
- **Shop buttons**: a "Shop {peptide}" card near the top and a repeat at the end of each guide, listing every matching catalog variant (name, size, price, in-stock state) with a direct link to its product page. Product pages link back to their guide ("Read the research guide").
- **AI-source optimisation (AEO) and scrape-friendliness**:
  - Each guide also exists as a fully rendered plain-HTML page (no JavaScript needed), so AI crawlers and scrapers that don't run scripts read the full text, FAQs and references.
  - Structured data on every guide (Article, FAQPage, BreadcrumbList) plus descriptive titles, meta descriptions and canonical links; guides added to the sitemap.
  - A site-level `llms.txt` index describing the store and listing every guide, and a robots policy that explicitly welcomes major AI crawlers (OpenAI, Anthropic, Perplexity, Google-Extended, Common Crawl).
  - A general store FAQ block (shipping, lab testing, payment, research-use policy) published the same way.
- **Admin → Research → Guides**: "Generate all guides" button builds a guide for every peptide type that doesn't have one (Claude with live web search, same engine as the Research Bulletin), auto-publishing those that pass the dosing screen. Per guide: edit any section/FAQ/reference, publish/unpublish, regenerate, delete. Guides an admin has edited are locked against regeneration unless "Regenerate" is clicked explicitly. A badge shows how many guides are held in draft for review.

### Part 2 — Affiliate accounts and point payouts

- **Link an affiliate code to a customer account**: on an affiliate coupon, admins search existing users by name or email and attach one account (a user may hold several codes). Unlinking keeps the payout history.
- **Settle a commission** ("Mark Settled" becomes a dialog):
  - Amount — defaults to the full outstanding balance; any smaller amount is allowed (partial payouts); cannot exceed what is owed.
  - Method — **Dollars** (paid outside the store, e.g. e-Transfer; recorded only, no points move) or **Reward points** (credited straight to the linked account's balance). Points-based commissions credit 1:1; dollar commissions paid as points convert at the store's redeem rate (currently 100 pts = $1, so $25 → 2,500 points). The points method is only offered when an account is linked.
  - Optional note (e.g. e-Transfer reference).
- **Payout history**: every settlement records date, method, amount, points credited (if any), note and which admin paid. Visible on the coupon's affiliate card for admins and mirrored into the affiliate's own history. Outstanding balance re-accrues from new paid sales after each settlement, exactly as today.
- **"My Affiliate Earnings" panel** on the affiliate's My Orders page — shown only when an admin has linked at least one affiliate code to that account; invisible to everyone else. Per code: the code and copy-shareable link, paid referred orders, revenue generated, commission earned / settled / outstanding, and the full payout history (dollars vs. points clearly labelled). Point payouts also show up in the account's points balance immediately.
- Admin activity log records links/unlinks and every payout.

## User flow

**Shopper / researcher**
1. Opens Research → sees "Peptide Guides" grouped by category → taps BPC-157.
2. Reads the Quick Answer, research areas, FAQ and references; follows a PubMed link if curious.
3. Taps "Shop BPC-157 · 5 mg" in the side card → lands on the product page → adds to cart.

**AI assistant / crawler**
1. Reads `llms.txt` or the sitemap → fetches a guide's plain-HTML page → extracts the Quick Answer, FAQ pairs and structured data → cites eternalbiolabs.ca.

**Admin — guides**
1. Admin → Research → Guides → "Generate all guides" → progress shows each peptide completing.
2. Guides that pass the dosing screen go live immediately; flagged ones appear as drafts with the offending passage highlighted.
3. Admin edits wording or a reference → saves → guide is marked "edited" (protected from regeneration).

**Admin — affiliates**
1. Coupons → affiliate card → "Link account" → searches "sarah@…" → selects → card now shows the linked customer.
2. "Mark Settled" → chooses $60 of the $85 owed → method "Reward points" → confirms → 6,000 points land on Sarah's account; outstanding drops to $25; payout appears in the log.

**Affiliate**
1. Signs in → My Orders → sees "My Affiliate Earnings" → code, share link, 12 paid orders, $85 earned, $60 settled (6,000 pts), $25 owed, payout history.

## UI/UX feel

- Guides follow the existing editorial look (Michroma headings, Outfit body, warm off-white and taupe) with a sticky table of contents on desktop, a highlighted Quick Answer box, numbered reference list and a taupe "Shop" card with vial thumbnails — calm, credible, journal-like rather than salesy.
- FAQ items render as open text (not collapsed accordions) so crawlers and readers see the answers without clicking.
- The affiliate panel matches the current rewards banner style on My Orders: a soft card with stat chips (Earned / Settled / Owed), a copy-link button and a compact, labelled payout timeline.
- Admin settle dialog mirrors existing admin dialogs: amount field prefilled, two method tiles (Dollars / Reward points) with a live "→ 6,000 points" preview, note field, confirm.

## Implementation phases

**Phase 1 — built now (MVP)**
- Research guide model, admin generation (all catalog peptide types), dosing screen with draft hold, edit/publish/unpublish/regenerate/delete, "Peptide Guides" section on Research, guide pages with Shop buttons and product back-links, plain-HTML crawler versions, structured data, sitemap, `llms.txt`, AI-crawler robots policy, store FAQ block.
- Affiliate → account linking, settle dialog with partial amounts and Dollars/Points methods, payout history, My Affiliate Earnings panel (gated to linked accounts), activity logging.

**Phase 2 — later**
- Guide comparison pages ("BPC-157 vs TB-500"), related-guide links between peptides, per-guide view counts and "cited by" tracking in Analytics, scheduled refresh that re-checks references and flags dead links.
- Affiliate email notification on payout; CSV export of payout history; monthly affiliate statement email.

**Phase 3 — later**
- Affiliate self-service: apply to become an affiliate from the account page, admin approve/deny; per-affiliate custom landing pages; tiered commission rates.
- Multilingual (French) guide versions for Canadian reach.

## Assumptions

- "Auto-published, editable afterwards" + "drafts for review" are reconciled as: guides go live automatically **unless** the dosing screen flags them, in which case they wait as drafts.
- Guide generation covers peptides only (not supplies or bundles); blends (e.g. multi-peptide stacks) get one guide covering the blend.
- Red Fox Peptides is used as a structural reference only; its dosing, injection, author-persona and testimonial sections are deliberately not reproduced.
- References must be reputable (PubMed/PMC, ClinicalTrials.gov, peer-reviewed journals, regulators); vendor blogs are not accepted as sources.
- AI crawlers are explicitly allowed site-wide (the point of AEO); admin, checkout, cart and account pages stay disallowed as today.
- Settling in **Dollars** records the payout only — the money changes hands outside the store. Settling in **Reward points** on a dollar commission converts at the store's redeem rate at the moment of payout.
- Partial payouts have no minimum beyond one cent / one point; one settlement per click, any number of settlements per code.
- One linked account per affiliate code; the same account can be linked to several codes; linking requires the account to already exist (admins cannot create accounts from this screen).
- The affiliate panel appears only for accounts an admin has linked; there is no self-apply path in Phase 1.
- Guide content is attributed to the "Eternal Biolabs Research Desk" rather than a named individual.
- Store settings and existing coupon, rewards and payout behaviour otherwise stay as they are.
