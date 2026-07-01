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
    created_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())

class ProductCreate(BaseModel):
    name: str
    category: str
    dosage: str = ""
    price: float
    image_url: str
    description: str = ""
    in_stock: bool = True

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
async def list_products(category: Optional[str] = None):
    query = {"category": category} if category else {}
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
    ("BPC-157", "Recovery", "5mg", 54.99, "Body Protection Compound-157 is a synthetic pentadecapeptide studied for tissue repair, tendon healing, and gut lining support in laboratory research."),
    ("TB-500", "Recovery", "5mg", 64.99, "Thymosin Beta-4 fragment researched for its role in cell migration, wound repair, and flexibility in preclinical models."),
    ("CJC-1295 (No DAC)", "Growth Hormone", "5mg", 49.99, "A growth hormone releasing hormone analog studied for its effects on GH pulse amplitude in research settings."),
    ("Ipamorelin", "Growth Hormone", "5mg", 44.99, "A selective growth hormone secretagogue researched for clean GH release without cortisol elevation in laboratory studies."),
    ("Semaglutide", "Metabolic", "5mg", 119.99, "A GLP-1 receptor agonist widely studied for glucose regulation and appetite signaling pathways in metabolic research."),
    ("Tirzepatide", "Metabolic", "10mg", 149.99, "A dual GIP/GLP-1 receptor agonist under extensive research for metabolic and weight regulation pathways."),
    ("Retatrutide", "Metabolic", "10mg", 189.99, "A triple agonist (GIP/GLP-1/glucagon) representing the frontier of metabolic pathway research."),
    ("GHK-Cu", "Cosmetic", "50mg", 59.99, "Copper peptide complex studied for skin remodeling, collagen synthesis, and hair follicle research applications."),
    ("Melanotan II", "Cosmetic", "10mg", 39.99, "A synthetic melanocortin analog studied for melanogenesis pathways in dermatological research."),
    ("PT-141 (Bremelanotide)", "Wellness", "10mg", 54.99, "A melanocortin receptor agonist researched for central nervous system signaling pathways."),
]

DEFAULT_SETTINGS = {
    "key": "store_settings",
    "etransfer_email": "payments@eternalbiolabs.com",
    "etransfer_name": "Eternal Biolabs",
    "instructions": "Send an Interac e-Transfer for the EXACT order total from the same email address used on your account. Include your order number in the transfer message. Orders are verified and shipped within 24 hours of payment receipt.",
}

@app.on_event("startup")
async def seed_data():
    if await db.products.count_documents({}) == 0:
        docs = []
        for i, (name, cat, dosage, price, desc) in enumerate(SEED_PRODUCTS):
            docs.append(Product(name=name, category=cat, dosage=dosage, price=price,
                                image_url=VIAL_IMAGES[i % 3], description=desc).model_dump())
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
