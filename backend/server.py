from fastapi import FastAPI, APIRouter, HTTPException, Request, Response, Depends
from dotenv import load_dotenv
from starlette.middleware.cors import CORSMiddleware
from motor.motor_asyncio import AsyncIOMotorClient
import os
import uuid
import logging
import httpx
from pathlib import Path
from pydantic import BaseModel, Field
from typing import List, Optional
from datetime import datetime, timezone, timedelta

ROOT_DIR = Path(__file__).parent
load_dotenv(ROOT_DIR / '.env')

mongo_url = os.environ['MONGO_URL']
client = AsyncIOMotorClient(mongo_url)
db = client[os.environ['DB_NAME']]

ADMIN_EMAILS = [e.strip().lower() for e in os.environ.get('ADMIN_EMAILS', '').split(',') if e.strip()]
AUTH_SESSION_URL = "https://demobackend.emergentagent.com/auth/v1/env/oauth/session-data"

app = FastAPI()
api_router = APIRouter(prefix="/api")


# ---------- Models ----------
class User(BaseModel):
    user_id: str
    email: str
    name: str
    picture: Optional[str] = None
    is_admin: bool = False

class SessionRequest(BaseModel):
    session_id: str

class Product(BaseModel):
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    name: str
    category: str
    dosage: str = ""
    price: float
    image_url: str
    description: str = ""
    in_stock: bool = True
    featured: bool = False
    created_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())

class ProductCreate(BaseModel):
    name: str
    category: str
    dosage: str = ""
    price: float
    image_url: str
    description: str = ""
    in_stock: bool = True
    featured: bool = False

class StoreSettings(BaseModel):
    etransfer_email: str
    etransfer_name: str
    instructions: str

class OrderItemIn(BaseModel):
    product_id: str
    quantity: int

class OrderCreate(BaseModel):
    items: List[OrderItemIn]

class OrderItem(BaseModel):
    product_id: str
    name: str
    dosage: str = ""
    price: float
    quantity: int

class Order(BaseModel):
    id: str
    order_number: str
    user_id: str
    email: str
    customer_name: str = ""
    items: List[OrderItem]
    total: float
    status: str = "pending"
    created_at: str
    verified_at: Optional[str] = None

class StatusUpdate(BaseModel):
    status: str


# ---------- Auth helpers ----------
async def get_current_user(request: Request) -> User:
    token = request.cookies.get("session_token")
    if not token:
        auth_header = request.headers.get("Authorization", "")
        if auth_header.startswith("Bearer "):
            token = auth_header[7:]
    if not token:
        raise HTTPException(status_code=401, detail="Not authenticated")
    session = await db.user_sessions.find_one({"session_token": token}, {"_id": 0})
    if not session:
        raise HTTPException(status_code=401, detail="Invalid session")
    expires_at = session["expires_at"]
    if isinstance(expires_at, str):
        expires_at = datetime.fromisoformat(expires_at)
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)
    if expires_at < datetime.now(timezone.utc):
        raise HTTPException(status_code=401, detail="Session expired")
    user_doc = await db.users.find_one({"user_id": session["user_id"]}, {"_id": 0})
    if not user_doc:
        raise HTTPException(status_code=401, detail="User not found")
    user_doc.setdefault("is_admin", False)
    return User(**user_doc)

async def require_admin(user: User = Depends(get_current_user)) -> User:
    if not user.is_admin:
        raise HTTPException(status_code=403, detail="Admin access required")
    return user


# ---------- Auth routes ----------
@api_router.post("/auth/session")
async def create_session(body: SessionRequest, response: Response):
    async with httpx.AsyncClient() as hc:
        resp = await hc.get(AUTH_SESSION_URL, headers={"X-Session-ID": body.session_id})
    if resp.status_code != 200:
        raise HTTPException(status_code=401, detail="Invalid session ID")
    data = resp.json()
    email = data["email"].lower()
    existing = await db.users.find_one({"email": email}, {"_id": 0})
    is_admin = email in ADMIN_EMAILS
    if existing:
        user_id = existing["user_id"]
        await db.users.update_one({"user_id": user_id}, {"$set": {
            "name": data["name"], "picture": data.get("picture"),
            "is_admin": existing.get("is_admin", False) or is_admin
        }})
        is_admin = existing.get("is_admin", False) or is_admin
    else:
        user_id = f"user_{uuid.uuid4().hex[:12]}"
        await db.users.insert_one({
            "user_id": user_id, "email": email, "name": data["name"],
            "picture": data.get("picture"), "is_admin": is_admin,
            "created_at": datetime.now(timezone.utc).isoformat()
        })
    session_token = data["session_token"]
    await db.user_sessions.insert_one({
        "user_id": user_id, "session_token": session_token,
        "expires_at": (datetime.now(timezone.utc) + timedelta(days=7)).isoformat(),
        "created_at": datetime.now(timezone.utc).isoformat()
    })
    response.set_cookie(
        key="session_token", value=session_token, httponly=True,
        secure=True, samesite="none", path="/", max_age=7 * 24 * 3600
    )
    return {"user_id": user_id, "email": email, "name": data["name"],
            "picture": data.get("picture"), "is_admin": is_admin}

@api_router.get("/auth/me", response_model=User)
async def get_me(user: User = Depends(get_current_user)):
    return user

@api_router.post("/auth/logout")
async def logout(request: Request, response: Response):
    token = request.cookies.get("session_token")
    if token:
        await db.user_sessions.delete_one({"session_token": token})
    response.delete_cookie("session_token", path="/", samesite="none", secure=True)
    return {"message": "Logged out"}


# ---------- Products ----------
@api_router.get("/products", response_model=List[Product])
async def list_products(category: Optional[str] = None, featured: Optional[bool] = None):
    query = {}
    if category:
        query["category"] = category
    if featured is not None:
        query["featured"] = featured
    docs = await db.products.find(query, {"_id": 0}).sort("created_at", 1).to_list(200)
    return [Product(**d) for d in docs]

@api_router.get("/products/{product_id}", response_model=Product)
async def get_product(product_id: str):
    doc = await db.products.find_one({"id": product_id}, {"_id": 0})
    if not doc:
        raise HTTPException(status_code=404, detail="Product not found")
    return Product(**doc)

@api_router.post("/admin/products", response_model=Product)
async def create_product(body: ProductCreate, admin: User = Depends(require_admin)):
    product = Product(**body.model_dump())
    await db.products.insert_one(product.model_dump())
    return product

@api_router.put("/admin/products/{product_id}", response_model=Product)
async def update_product(product_id: str, body: ProductCreate, admin: User = Depends(require_admin)):
    result = await db.products.update_one({"id": product_id}, {"$set": body.model_dump()})
    if result.matched_count == 0:
        raise HTTPException(status_code=404, detail="Product not found")
    doc = await db.products.find_one({"id": product_id}, {"_id": 0})
    return Product(**doc)

@api_router.delete("/admin/products/{product_id}")
async def delete_product(product_id: str, admin: User = Depends(require_admin)):
    result = await db.products.delete_one({"id": product_id})
    if result.deleted_count == 0:
        raise HTTPException(status_code=404, detail="Product not found")
    return {"message": "Deleted"}


# ---------- Settings ----------
@api_router.get("/settings", response_model=StoreSettings)
async def get_settings():
    doc = await db.settings.find_one({"key": "store_settings"}, {"_id": 0})
    return StoreSettings(**doc)

@api_router.put("/admin/settings", response_model=StoreSettings)
async def update_settings(body: StoreSettings, admin: User = Depends(require_admin)):
    await db.settings.update_one({"key": "store_settings"}, {"$set": body.model_dump()}, upsert=True)
    return body


# ---------- Orders ----------
@api_router.post("/orders", response_model=Order)
async def create_order(body: OrderCreate, user: User = Depends(get_current_user)):
    if not body.items:
        raise HTTPException(status_code=400, detail="Cart is empty")
    items = []
    total = 0.0
    for it in body.items:
        doc = await db.products.find_one({"id": it.product_id}, {"_id": 0})
        if not doc:
            raise HTTPException(status_code=400, detail=f"Product {it.product_id} not found")
        qty = max(1, it.quantity)
        items.append(OrderItem(product_id=doc["id"], name=doc["name"], dosage=doc.get("dosage", ""),
                               price=doc["price"], quantity=qty))
        total += doc["price"] * qty
    order = Order(
        id=str(uuid.uuid4()),
        order_number=f"SP-{uuid.uuid4().hex[:6].upper()}",
        user_id=user.user_id, email=user.email, customer_name=user.name,
        items=items, total=round(total, 2), status="pending",
        created_at=datetime.now(timezone.utc).isoformat()
    )
    await db.orders.insert_one(order.model_dump())
    return order

@api_router.get("/orders/my", response_model=List[Order])
async def my_orders(user: User = Depends(get_current_user)):
    docs = await db.orders.find({"user_id": user.user_id}, {"_id": 0}).sort("created_at", -1).to_list(200)
    return [Order(**d) for d in docs]

@api_router.get("/orders/{order_id}", response_model=Order)
async def get_order(order_id: str, user: User = Depends(get_current_user)):
    doc = await db.orders.find_one({"id": order_id}, {"_id": 0})
    if not doc:
        raise HTTPException(status_code=404, detail="Order not found")
    if doc["user_id"] != user.user_id and not user.is_admin:
        raise HTTPException(status_code=403, detail="Access denied")
    return Order(**doc)

@api_router.get("/admin/orders", response_model=List[Order])
async def admin_orders(status: Optional[str] = None, admin: User = Depends(require_admin)):
    query = {"status": status} if status else {}
    docs = await db.orders.find(query, {"_id": 0}).sort("created_at", -1).to_list(500)
    return [Order(**d) for d in docs]

@api_router.put("/admin/orders/{order_id}/status", response_model=Order)
async def update_order_status(order_id: str, body: StatusUpdate, admin: User = Depends(require_admin)):
    valid = ["pending", "verified", "shipped", "completed", "cancelled"]
    if body.status not in valid:
        raise HTTPException(status_code=400, detail="Invalid status")
    update = {"status": body.status}
    if body.status == "verified":
        update["verified_at"] = datetime.now(timezone.utc).isoformat()
    result = await db.orders.update_one({"id": order_id}, {"$set": update})
    if result.matched_count == 0:
        raise HTTPException(status_code=404, detail="Order not found")
    doc = await db.orders.find_one({"id": order_id}, {"_id": 0})
    return Order(**doc)


# ---------- Seed ----------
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
}

BEST_SELLERS = {
    ("Retatrutide", "10mg"), ("Tirzepatide", "10mg"), ("KLOW", "80mg"),
    ("Wolverine (BPC-157 + TB-500)", "10mg + 10mg"), ("BPC-157", "10mg"),
    ("GHK-Cu", "50mg"), ("MOTS-c", "10mg"), ("NAD+", "500mg"), ("Glutathione", "1500mg"),
}

@app.on_event("startup")
async def seed_data():
    if await db.products.count_documents({}) == 0:
        docs = []
        for i, (name, cat, dosage, price, desc) in enumerate(SEED_PRODUCTS):
            docs.append(Product(name=name, category=cat, dosage=dosage, price=price,
                                image_url=VIAL_IMAGES[i % len(VIAL_IMAGES)], description=desc,
                                featured=(name, dosage) in BEST_SELLERS).model_dump())
        await db.products.insert_many(docs)
    if not await db.settings.find_one({"key": "store_settings"}):
        await db.settings.insert_one(dict(DEFAULT_SETTINGS))


app.include_router(api_router)

app.add_middleware(
    CORSMiddleware,
    allow_credentials=True,
    allow_origins=os.environ.get('CORS_ORIGINS', '*').split(','),
    allow_methods=["*"],
    allow_headers=["*"],
)

logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(name)s - %(levelname)s - %(message)s')
logger = logging.getLogger(__name__)

@app.on_event("shutdown")
async def shutdown_db_client():
    client.close()
