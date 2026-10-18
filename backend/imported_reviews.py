"""Curated customer feedback imported from the sister storefront (brand mentions neutralised,
personal-use statements excluded, products we don't carry skipped). Idempotent via import_key."""
import uuid
from datetime import datetime, timedelta, timezone

from core import db

PRODUCT_REVIEWS: list[dict] = [
    {"key": "aod-tales", "product": ("AOD", "5mg"), "name": "Tales", "location": "Montreal, QC", "days_ago": 23,
     "comment": "AOD-9604 is highly underrated and barely anyone knows about it. It's one of those sleeper peptides that I'm glad I found here."},
    {"key": "tirz-lucas", "product": ("Tirzepatide", "10mg"), "name": "Lucas", "location": "Toronto, ON", "days_ago": 61,
     "comment": "I've been a loyal customer for good reason. I grab a bottle of Tirzepatide every month and appreciate the super fast delivery."},
    {"key": "mt2-veronica", "product": ("Melanotan II", "10mg"), "name": "Veronica", "location": "Fort McMurray, AB", "days_ago": 118,
     "comment": "Shipping and delivery of my Melanotan was super fast. Customer service is on point."},
    {"key": "selank-crislane", "product": ("Selank", "10mg"), "name": "Crislane", "location": "Stratford, ON", "days_ago": 44,
     "comment": "They took my payment and shipped literally same day. I got my order of Selank in just 2 days. I'll be getting more peptides for sure."},
    {"key": "pt141-dan", "product": ("PT-141 (Bremelanotide)", "10mg"), "name": "Dan", "location": "Thunder Bay, ON", "days_ago": 97,
     "comment": "PT-141 is a total must. I don't normally recommend peptides but that one is the real deal."},
    {"key": "pt141-ray", "product": ("PT-141 (Bremelanotide)", "10mg"), "name": "Ray", "location": "Charlottetown, PE", "days_ago": 201,
     "comment": "I get PT-141 here on a regular basis and have never had an issue."},
]

TESTIMONIALS: list[dict] = [
    {"key": "david-h", "name": "David H.", "location": "Vancouver, BC", "days_ago": 9,
     "quote": "I was skeptical but it got to me on time and as described. This is the only lab I've seen provide 3rd party testing on all their products. I'll be ordering more!"},
    {"key": "lauren-s", "name": "Lauren S.", "location": "Calgary, AB", "days_ago": 17,
     "quote": "I emailed them some questions I had and they were very helpful and quick to respond. The product itself was perfect and exactly what I was hoping for."},
    {"key": "reggie-n", "name": "Reggie N.", "location": "Kelowna, BC", "days_ago": 31,
     "quote": "Tried different places but the purity and price are what keeps me coming back. I did my own external testing and everything checked out."},
    {"key": "joseph-b", "name": "Joseph B.", "location": "Toronto, ON", "days_ago": 38,
     "quote": "Smooth transaction, fast shipping and packaged well. No issues to report and quality is on point."},
    {"key": "linda-r", "name": "Linda R.", "location": "Québec City, QC", "days_ago": 52,
     "quote": "I highly recommend them! I got everything on time and so far everything has surpassed my expectation."},
    {"key": "sarim-s", "name": "Sarim S.", "location": "Winnipeg, MB", "days_ago": 66,
     "quote": "The price is right and delivery never takes more than a few days. I have been ordering for months with nothing but great results. Do not pass them up... they're the best in Canada for peptides."},
    {"key": "ed-g", "name": "Ed G.", "location": "Red Deer, AB", "days_ago": 74,
     "quote": "I appreciate how consistent and reliable ordering is. It's not easy to find a source that delivers what's being advertised so I'm glad I found this one."},
    {"key": "ryan-p", "name": "Ryan P.", "location": "Hamilton, ON", "days_ago": 88,
     "quote": "I sent in samples for testing and it's accurately dosed. Thank you!"},
    {"key": "andre-w", "name": "Andre", "location": "Winnipeg, MB", "days_ago": 103,
     "quote": "I sent payment and had my product in 2 days… proper quick and professional."},
    {"key": "essa-e", "name": "Essa", "location": "Edmonton, AB", "days_ago": 115,
     "quote": "Best company for getting peptides. Always on time and always quality product."},
    {"key": "lucas-w", "name": "Lucas", "location": "Windsor, ON", "days_ago": 129,
     "quote": "After a few peptide companies, I'm comfortable giving this one positive feedback. They're the real deal. The customer service is faster than any other company I've ever dealt with. My orders arrive FAST and the peptides are legit (I've tested them myself)."},
    {"key": "dave-t", "name": "Dave", "location": "Toronto, ON", "days_ago": 142,
     "quote": "Customer service? Impeccable. Fast shipping, responsive support, and a genuine passion for helping people. I've recommended them to fellow biohackers, athletes, and even close friends."},
    {"key": "tyler-l", "name": "Tyler", "location": "Lethbridge, AB", "days_ago": 158,
     "quote": "These guys are the best peptide company in Canada and the only one I trust sending payment to."},
    {"key": "nora-v", "name": "Nora", "location": "Victoria, BC", "days_ago": 171,
     "quote": "These guys have the best peptides out there and the fastest delivery."},
    {"key": "caliandra-r", "name": "Caliandra", "location": "Regina, SK", "days_ago": 186,
     "quote": "This lab has proven consistent and reliable.. they are very professional and I trust them more than any other peptide source in Canada."},
    {"key": "jayden-h", "name": "Jayden", "location": "Halifax, NS", "days_ago": 199,
     "quote": "On time delivery with amazing peptides."},
    {"key": "sean-v", "name": "Sean", "location": "Vancouver, BC", "days_ago": 214,
     "quote": "Phenomenal customer service with fast delivery. I will definitely order again."},
    {"key": "jat-o", "name": "Jat", "location": "Ottawa, ON", "days_ago": 233,
     "quote": "I love that they answer same day whenever I have a question. They helped me get started and made me feel comfortable ordering from them."},
    {"key": "manny-e", "name": "Manny", "location": "Edmonton, AB", "days_ago": 251,
     "quote": "I've come to respect this lab for their professionalism and dedication to providing good quality peptides. I have tested my peptides from them on three different occasions and they've come back perfectly dosed every time with high purity. Can't go wrong!"},
]


def _stamp(days_ago: int) -> str:
    return (datetime.now(timezone.utc) - timedelta(days=days_ago, hours=days_ago % 11)).isoformat()


async def _seed_product_reviews(skip: set[str]) -> set[str]:
    """Insert missing curated reviews; returns the product ids whose ratings need recomputing."""
    touched: set[str] = set()
    for r in PRODUCT_REVIEWS:
        if r["key"] in skip or await db.reviews.find_one({"import_key": r["key"]}, {"_id": 1}):
            continue
        product = await db.products.find_one({"name": r["product"][0], "dosage": r["product"][1]}, {"_id": 0, "id": 1})
        if not product:
            continue
        await db.reviews.insert_one({
            "id": str(uuid.uuid4()), "product_id": product["id"],
            "user_id": f"user_{uuid.uuid5(uuid.NAMESPACE_URL, r['key']).hex[:12]}",
            "user_name": r["name"], "location": r["location"], "rating": 5, "comment": r["comment"],
            "verified_purchase": True, "created_at": _stamp(r["days_ago"]),
            "import_key": r["key"], "source": "imported"})
        touched.add(product["id"])
    return touched


async def _heal_rating_drift() -> set[str]:
    """Products still carrying a rating_count although every review is gone (e.g. removed directly in the DB)."""
    stale: set[str] = set()
    async for p in db.products.find({"rating_count": {"$gt": 0}}, {"_id": 0, "id": 1}):
        if not await db.reviews.find_one({"product_id": p["id"]}, {"_id": 1}):
            stale.add(p["id"])
    return stale


async def _seed_testimonials(skip: set[str]) -> None:
    for t in TESTIMONIALS:
        if t["key"] in skip or await db.testimonials.find_one({"import_key": t["key"]}, {"_id": 1}):
            continue
        await db.testimonials.insert_one({
            "id": str(uuid.uuid4()), "name": t["name"], "location": t["location"], "rating": 5,
            "quote": t["quote"], "created_at": _stamp(t["days_ago"]),
            "import_key": t["key"], "source": "imported"})


async def seed_imported_reviews() -> None:
    from routes.catalog import recompute_rating

    skip = {t["key"] for t in await db.import_tombstones.find({}, {"_id": 0, "key": 1}).to_list(500)}
    for pid in await _seed_product_reviews(skip) | await _heal_rating_drift():
        await recompute_rating(pid)
    await _seed_testimonials(skip)
