from core import db
from imported_reviews import seed_imported_reviews
from models import DEFAULT_ETRANSFER_STEPS, Product

VIAL_IMAGES = [
    "https://images.unsplash.com/photo-1618015359860-99eb20ee6794?crop=entropy&cs=srgb&fm=jpg&ixid=M3w4NTYxODF8MHwxfHNlYXJjaHwzfHxtZWRpY2luZSUyMHZpYWwlMjB3aGl0ZSUyMGJhY2tncm91bmR8ZW58MHx8fHwxNzgyOTQwMjI4fDA&ixlib=rb-4.1.0&q=85",
    "https://images.unsplash.com/photo-1544991875-5dc1b05f607d?crop=entropy&cs=srgb&fm=jpg&ixid=M3w4NTYxODF8MHwxfHNlYXJjaHwyfHxtZWRpY2luZSUyMHZpYWwlMjB3aGl0ZSUyMGJhY2tncm91bmR8ZW58MHx8fHwxNzgyOTQwMjI4fDA&ixlib=rb-4.1.0&q=85",
]

SEED_PRODUCTS = [
    # Weight Loss
    ("Retatrutide", "Weight Loss", "10mg", 80.00, "A triple receptor agonist (GLP-1 / GIP / glucagon) studied for advanced metabolic regulation, appetite signaling, and fat metabolism research."),
    ("Retatrutide", "Weight Loss", "20mg", 120.00, "Higher-strength triple receptor agonist (GLP-1 / GIP / glucagon) for extended metabolic and weight regulation research protocols."),
    ("Tirzepatide", "Weight Loss", "10mg", 65.00, "A dual GIP / GLP-1 receptor agonist under extensive research for metabolic regulation and body-weight pathways."),
    ("AOD", "Weight Loss", "5mg", 75.00, "AOD-9604, a modified fragment of hGH, researched for its role in lipolysis and fat metabolism without affecting blood sugar."),
    ("AOD", "Weight Loss", "10mg", 120.00, "Higher-strength AOD-9604 fragment for extended lipolysis and fat-metabolism research."),
    ("Tesamorelin", "Weight Loss", "10mg", 85.00, "A stabilized GHRH analog studied for visceral fat reduction and growth hormone axis research."),
    # Recovery & Healing
    ("MOTS-c", "Recovery & Healing", "10mg", 50.00, "A mitochondrial-derived peptide researched for metabolic homeostasis, exercise capacity, and cellular energy regulation."),
    ("MOTS-c", "Recovery & Healing", "20mg", 75.00, "Mid-strength mitochondrial-derived peptide for extended metabolic and cellular-energy research."),
    ("MOTS-c", "Recovery & Healing", "40mg", 120.00, "High-strength mitochondrial-derived peptide for extended metabolic and endurance research protocols."),
    ("BPC-157", "Recovery & Healing", "10mg", 70.00, "Body Protection Compound-157, a synthetic pentadecapeptide studied for tissue repair, tendon healing, and gut-lining support."),
    ("TB-500", "Recovery & Healing", "10mg", 80.00, "Thymosin Beta-4 fragment researched for cell migration, wound repair, and flexibility in preclinical models."),
    ("Wolverine (BPC-157 + TB-500)", "Recovery & Healing", "10mg + 10mg", 100.00, "A synergistic recovery blend of BPC-157 and TB-500 studied together for accelerated tissue repair and healing research."),
    ("KPV", "Recovery & Healing", "10mg", 50.00, "A tripeptide fragment of alpha-MSH researched for its anti-inflammatory and gut-healing properties."),
    # Growth Hormone
    ("Ipamorelin", "Growth Hormone", "10mg", 70.00, "A selective growth hormone secretagogue researched for clean GH release without cortisol elevation."),
    ("Sermorelin", "Growth Hormone", "10mg", 70.00, "A GHRH analog studied for stimulating natural growth hormone production and pulsatile release."),
    ("CJC-1295 (No DAC) + Ipamorelin", "Growth Hormone", "5mg + 5mg", 90.00, "A GHRH analog and GH secretagogue blend researched together for amplified, synergistic growth hormone release."),
    ("IGF-1 LR3", "Growth Hormone", "1mg", 90.00, "Long R3 Insulin-like Growth Factor-1 researched for cellular growth, proliferation, and muscle-tissue pathways."),
    ("HGH", "Growth Hormone", "10IU", 60.00, "Recombinant human growth hormone studied for cellular growth, recovery, and metabolic research applications."),
    # Skin & Anti-Aging
    ("GHK-Cu", "Skin & Anti-Aging", "50mg", 50.00, "Copper peptide complex studied for skin remodeling, collagen synthesis, and hair-follicle research applications."),
    ("GHK-Cu", "Skin & Anti-Aging", "100mg", 80.00, "High-strength copper peptide complex for extended skin remodeling and collagen-synthesis research."),
    ("GLOW", "Skin & Anti-Aging", "70mg", 90.00, "A skin and recovery blend (GHK-Cu, BPC-157, TB-500) researched together for regeneration and anti-aging pathways."),
    ("KLOW", "Skin & Anti-Aging", "80mg", 100.00, "An advanced blend (GHK-Cu, BPC-157, TB-500, KPV) studied for combined healing, skin, and anti-inflammatory research."),
    ("Glutathione", "Skin & Anti-Aging", "1500mg", 90.00, "A master antioxidant tripeptide researched for oxidative-stress reduction, detoxification, and skin-brightening pathways."),
    ("Melanotan I", "Skin & Anti-Aging", "10mg", 50.00, "A melanocortin analog researched for melanogenesis and skin-pigmentation pathways with a longer safety profile."),
    ("Melanotan II", "Skin & Anti-Aging", "10mg", 50.00, "A synthetic melanocortin analog studied for melanogenesis and pigmentation pathways in dermatological research."),
    # Cognitive & Energy
    ("NAD+", "Cognitive & Energy", "500mg", 70.00, "Nicotinamide Adenine Dinucleotide researched for cellular energy production, mitochondrial function, and longevity pathways."),
    ("NAD+", "Cognitive & Energy", "1000mg", 110.00, "High-strength NAD+ for extended cellular-energy, mitochondrial, and longevity research protocols."),
    ("5-Amino-1MQ", "Cognitive & Energy", "10mg", 50.00, "A small-molecule NNMT inhibitor researched for metabolic regulation, energy expenditure, and cellular NAD+ pathways."),
    ("Selank", "Cognitive & Energy", "10mg", 55.00, "A synthetic anxiolytic peptide researched for stress modulation, cognition, and immune-regulation pathways."),
    ("Semax", "Cognitive & Energy", "10mg", 50.00, "A nootropic peptide studied for neuroprotection, cognitive enhancement, and BDNF-related pathways."),
    ("DSIP", "Cognitive & Energy", "10mg", 60.00, "Delta Sleep-Inducing Peptide researched for sleep regulation, stress response, and neuroendocrine pathways."),
    # Hormone & Libido
    ("Kisspeptin", "Hormone & Libido", "10mg", 55.00, "A neuropeptide researched for its role in reproductive-hormone signaling and the HPG axis."),
    ("PT-141 (Bremelanotide)", "Hormone & Libido", "10mg", 50.00, "A melanocortin receptor agonist researched for central-nervous-system libido and arousal pathways."),
    ("HCG", "Hormone & Libido", "5000IU", 50.00, "Human Chorionic Gonadotropin researched for reproductive-hormone signaling and endocrine-axis studies."),
    # Supplies
    ("Bacteriostatic Water", "Supplies", "3mL", 6.00, "Sterile bacteriostatic water (0.9% benzyl alcohol) for reconstituting lyophilized research peptides."),
    ("Bacteriostatic Water", "Supplies", "10mL", 8.00, "Sterile bacteriostatic water (0.9% benzyl alcohol) for reconstituting lyophilized research peptides."),
    ("Bacteriostatic Water", "Supplies", "30mL", 12.00, "Sterile bacteriostatic water (0.9% benzyl alcohol) for reconstituting lyophilized research peptides."),
]

DEFAULT_SETTINGS = {
    "key": "store_settings",
    "etransfer_email": "payments@eternalbiolabs.com",
    "etransfer_name": "Eternal Biolabs",
    "instructions": "Send an Interac e-Transfer for the EXACT order total from the same email address used on your account. Include your order number in the transfer message. Orders are verified and shipped within 24 hours of payment receipt.",
    "volume_discounts": [
        {"min_qty": 3, "percent": 5.0},
        {"min_qty": 5, "percent": 8.0},
        {"min_qty": 10, "percent": 12.0},
        {"min_qty": 15, "percent": 15.0},
    ],
    "free_shipping_threshold": 300.0,
    "shipping_fee": 20.0,
    "express_shipping_fee": 30.0,
    "express_shipping_enabled": True,
    "standard_shipping_eta": "2–8 business days",
    "express_shipping_eta": "1–2 business days",
    "etransfer_steps": list(DEFAULT_ETRANSFER_STEPS),
    "ship_from": "",
    "bundles_visible": False,
    "rewards_enabled": True,
    "rewards_earn_rate": 1.0,
    "rewards_redeem_rate": 100.0,
    "card_payments_enabled": False,
    "card_fee_percent": 2.9,
    "card_fee_fixed": 0.30,
    "etransfer_discount_enabled": False,
    "etransfer_discount_percent": 5.0,
    "low_stock_threshold": 5,
    "notification_emails": [],
}

BEST_SELLERS = {
    ("Retatrutide", "10mg"), ("Tirzepatide", "10mg"), ("KLOW", "80mg"),
    ("Wolverine (BPC-157 + TB-500)", "10mg + 10mg"), ("BPC-157", "10mg"),
    ("GHK-Cu", "50mg"), ("MOTS-c", "10mg"), ("NAD+", "500mg"), ("Glutathione", "1500mg"),
}


async def seed_initial_data() -> None:
    if await db.products.count_documents({}) == 0:
        docs = []
        for i, (name, cat, dosage, price, desc) in enumerate(SEED_PRODUCTS):
            docs.append(Product(name=name, category=cat, dosage=dosage, price=price,
                                image_url=VIAL_IMAGES[i % len(VIAL_IMAGES)], description=desc,
                                stock_quantity=25, in_stock=True,
                                featured=(name, dosage) in BEST_SELLERS).model_dump())
        await db.products.insert_many(docs)
    if not await db.settings.find_one({"key": "store_settings"}):
        await db.settings.insert_one(dict(DEFAULT_SETTINGS))
    await seed_imported_reviews()
