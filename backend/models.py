import uuid
from datetime import datetime, timezone
from typing import List, Optional
from pydantic import BaseModel, Field


class User(BaseModel):
    user_id: str
    email: str
    name: str
    picture: Optional[str] = None
    is_admin: bool = False
    is_super_admin: bool = False
    is_general_admin: bool = False
    is_blocked: bool = False
    points: int = 0
    has_password: bool = False

class SetPasswordIn(BaseModel):
    password: str
    current_password: str | None = None

class SessionRequest(BaseModel):
    session_id: str
    referral_email: Optional[str] = None

class RegisterIn(BaseModel):
    name: str
    email: str
    password: str
    referral_email: Optional[str] = None

class LoginIn(BaseModel):
    email: str
    password: str

class VolumeTier(BaseModel):
    min_qty: int
    percent: float

class ShippingTier(BaseModel):
    min_qty: int
    standard: float
    express: float

class Product(BaseModel):
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    name: str
    category: str
    dosage: str = ""
    price: float
    available_quantity: Optional[int] = None  # stock minus units held by unpaid (pending) orders — what can still be ordered
    image_url: str
    lab_result_url: Optional[str] = None
    coa_file_url: Optional[str] = None
    description: str = ""
    long_description: str = ""
    references: List[str] = []
    purity: Optional[str] = None
    lot_number: Optional[str] = None
    coa_test_date: Optional[str] = None
    coa_lab: Optional[str] = None
    in_stock: bool = True
    stock_quantity: int = 0
    featured: bool = False
    rating_avg: float = 0.0
    rating_count: int = 0
    volume_tiers: List[VolumeTier] = []
    created_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())

class ProductCreate(BaseModel):
    name: str = Field(max_length=120)
    category: str
    dosage: str = Field(default="", max_length=40)
    price: float
    image_url: str = ""  # blank → the white-studio render is generated from name + dosage on save
    lab_result_url: Optional[str] = None
    coa_file_url: Optional[str] = None
    description: str = ""
    long_description: str = ""
    references: List[str] = []
    purity: Optional[str] = None
    lot_number: Optional[str] = None
    coa_test_date: Optional[str] = None
    coa_lab: Optional[str] = None
    stock_quantity: int = 0
    featured: bool = False
    volume_tiers: List[VolumeTier] = []

class StockAdjust(BaseModel):
    delta: Optional[int] = None
    set_to: Optional[int] = None

class StudioRenderIn(BaseModel):
    name: str = Field(max_length=120)
    dosage: str = Field(default="", max_length=40)


# ---- Email campaigns ----
class CampaignIn(BaseModel):
    name: str = Field(max_length=120)
    subject: str = Field(default="", max_length=200)
    preheader: str = Field(default="", max_length=200)
    headline: str = Field(default="", max_length=200)
    body: str = Field(default="", max_length=20000)
    button_text: str = Field(default="", max_length=60)
    button_url: str = Field(default="", max_length=800)
    hero_image_url: str = Field(default="", max_length=800)
    product_ids: List[str] = Field(default_factory=list, max_length=6)
    segment: str = "all"

class CampaignScheduleIn(BaseModel):
    scheduled_at: str

class CampaignDraftIn(BaseModel):
    brief: str = Field(min_length=3, max_length=2000)
    product_ids: List[str] = Field(default_factory=list, max_length=6)

class CampaignSettingsIn(BaseModel):
    from_name: str = Field(min_length=1, max_length=80)
    reply_to: str = Field(default="", max_length=200)
    mailing_address: str = Field(min_length=3, max_length=300)

class SubscriberIn(BaseModel):
    email: str = Field(max_length=254)
    name: str = Field(default="", max_length=120)
    consent_note: str = Field(min_length=5, max_length=300)

class NewsletterSubscribeIn(BaseModel):
    email: str = Field(max_length=254)
    name: str = Field(default="", max_length=120)
    website: str = Field(default="", max_length=200)  # honeypot — bots fill it, humans never see it

class UnsubscribeIn(BaseModel):
    reason: str = Field(default="", max_length=300)

class MarketingPrefIn(BaseModel):
    subscribed: bool

class ReviewCreate(BaseModel):
    rating: int
    comment: str = ""

class Review(BaseModel):
    id: str
    product_id: str
    user_id: str
    user_name: str
    rating: int
    comment: str = ""
    verified_purchase: bool = False
    location: Optional[str] = None
    created_at: str

class Testimonial(BaseModel):
    id: str
    name: str
    location: Optional[str] = None
    rating: int = 5
    quote: str
    created_at: str

class StockAlertCreate(BaseModel):
    product_id: str
    email: Optional[str] = None

class LabResultLinkIn(BaseModel):
    url: str
    test_date: Optional[str] = None
    lot_number: Optional[str] = None
    lab: Optional[str] = None
    purity: Optional[str] = None

class CoaRecordUpdate(BaseModel):
    test_date: Optional[str] = None
    lot_number: Optional[str] = None
    lab: Optional[str] = None
    purity: Optional[str] = None

class TrackIn(BaseModel):
    visitor_id: str
    session_id: str
    path: str
    referrer: str = ""

class BulletinPostIn(BaseModel):
    title: str
    summary: str
    journal: str = ""
    year: Optional[int] = None
    source_url: str = ""
    peptide: str = ""

class BulletinLinkIn(BaseModel):
    url: str

DEFAULT_ETRANSFER_STEPS = [
    "Send {AMOUNT} to {ETRANSFER_EMAIL} (recipient: {RECIPIENT_NAME})",
    "Send it from {YOUR_EMAIL} — the email on your account. We match the sender email and exact amount to verify your payment.",
    "Include your order number {ORDER_NUMBER} in the transfer message.",
]

class StoreSettings(BaseModel):
    etransfer_email: str
    etransfer_name: str
    instructions: str
    etransfer_steps: List[str] = Field(default_factory=lambda: list(DEFAULT_ETRANSFER_STEPS))
    volume_discounts: List[VolumeTier] = []
    free_shipping_threshold: float = 300.0
    shipping_fee: float = 20.0
    express_shipping_fee: float = 30.0
    express_shipping_enabled: bool = True
    standard_shipping_eta: str = "2–8 business days"
    express_shipping_eta: str = "1–2 business days"
    shipping_mode: str = "automatic"
    shipping_rate_table: List[ShippingTier] = []
    under_construction: bool = False
    ship_from: str = ""
    bundles_visible: bool = False
    rewards_enabled: bool = True
    rewards_earn_rate: float = 1.0
    rewards_redeem_rate: float = 100.0
    card_payments_enabled: bool = False
    card_fee_percent: float = 2.9
    card_fee_fixed: float = 0.30
    etransfer_discount_enabled: bool = False
    etransfer_discount_percent: float = 5.0
    low_stock_threshold: int = 5
    notification_emails: List[str] = []

class SiteModeUpdate(BaseModel):
    under_construction: bool

class TickerMessage(BaseModel):
    id: str = ""
    text: str
    active: bool = True

class TickerUpdate(BaseModel):
    messages: List[TickerMessage] = []

class PointsAdjustIn(BaseModel):
    amount: int
    reason: str = ""

class AffiliatePayoutIn(BaseModel):
    note: str = ""
    amount: Optional[float] = None
    method: str = "cash"

class AffiliateAccountIn(BaseModel):
    user_id: Optional[str] = None

class GuideSection(BaseModel):
    title: str
    body: str

class GuideFaq(BaseModel):
    q: str
    a: str

class GuideTerm(BaseModel):
    term: str
    definition: str

class GuideRef(BaseModel):
    n: int
    title: str
    url: str
    source: str = ""

class GuideIn(BaseModel):
    quick_answer: str
    what_it_is: str
    research_areas: List[GuideSection] = []
    mechanism: str = ""
    evidence: str = ""
    faqs: List[GuideFaq] = []
    glossary: List[GuideTerm] = []
    references: List[GuideRef] = []

class GuideGenerateIn(BaseModel):
    peptides: List[str] = []
    all_missing: bool = False
    force: bool = False

class OrderItemIn(BaseModel):
    product_id: str
    quantity: int

class ShippingAddress(BaseModel):
    name: str
    line1: str
    line2: Optional[str] = None
    city: str
    province: str
    postal_code: str
    country: str = "Canada"
    phone: Optional[str] = None

class CouponApplied(BaseModel):
    code: str
    discount: float = 0.0

class OrderCreate(BaseModel):
    items: List[OrderItemIn]
    shipping_address: ShippingAddress
    redeem_points: bool = False
    coupon_code: Optional[str] = None
    coupon_codes: List[str] = []
    package_protection: bool = False
    research_ack: bool = False
    payment_method: str = "etransfer"
    shipping_method: str = "standard"
    turnstile_token: Optional[str] = None
    elapsed_ms: Optional[int] = None

class OrderItem(BaseModel):
    product_id: str
    name: str
    dosage: str = ""
    price: float
    quantity: int
    discount_percent: float = 0.0

class Order(BaseModel):
    id: str
    order_number: str
    user_id: str
    email: str
    customer_name: str = ""
    items: List[OrderItem]
    subtotal: float = 0.0
    discount_percent: float = 0.0
    discount_amount: float = 0.0
    rewards_discount: float = 0.0
    rewards_points_used: int = 0
    points_earned: int = 0
    referral_awarded: bool = False
    coupon_code: Optional[str] = None
    coupon_discount: float = 0.0
    coupons_applied: List[CouponApplied] = []
    etransfer_discount: float = 0.0
    package_protection: float = 0.0
    research_ack: bool = False
    shipping_fee: float = 0.0
    shipping_method: str = "standard"
    payment_method: str = "etransfer"
    card_fee: float = 0.0
    stripe_session_id: Optional[str] = None
    mintage_invoice_id: Optional[str] = None
    total: float
    status: str = "pending"
    created_at: str
    verified_at: Optional[str] = None
    completed_at: Optional[str] = None
    tracking_number: Optional[str] = None
    shipping_address: Optional[ShippingAddress] = None

class StatusUpdate(BaseModel):
    status: str
    tracking_number: Optional[str] = None

class TrackingUpdate(BaseModel):
    tracking_number: str

class BulkDeleteOrders(BaseModel):
    order_ids: List[str]

class PaymentCheckoutIn(BaseModel):
    order_id: str
    origin_url: str

class CartSyncIn(BaseModel):
    items: List[dict]

class CouponCreate(BaseModel):
    code: Optional[str] = None
    discount_type: str
    discount_value: float
    max_uses: Optional[int] = None
    expires_at: Optional[str] = None
    once_per_user: bool = False
    stackable: bool = False
    allow_points: bool = True  # may reward points be redeemed on the same order
    excluded_product_ids: List[str] = Field(default_factory=list, max_length=500)  # products this code does NOT apply to
    applies_to_bundles: bool = True
    is_affiliate: bool = False
    affiliate_name: str = ""
    commission_type: str = "percent"
    commission_value: float = 0.0

class Coupon(BaseModel):
    id: str
    code: str
    discount_type: str
    discount_value: float
    max_uses: Optional[int] = None
    expires_at: Optional[str] = None
    once_per_user: bool = False
    stackable: bool = False
    allow_points: bool = True
    excluded_product_ids: List[str] = []
    applies_to_bundles: bool = True
    is_affiliate: bool = False
    affiliate_name: str = ""
    commission_type: str = "percent"
    commission_value: float = 0.0
    affiliate_user_id: Optional[str] = None
    affiliate_user_email: str = ""
    affiliate_user_name: str = ""
    uses_count: int = 0
    created_at: str
    created_by: str = ""

class CouponValidateIn(BaseModel):
    code: str

class BundleComponent(BaseModel):
    product_id: str
    quantity: int = 1

class BundleCreate(BaseModel):
    name: str
    description: str = ""
    image_url: Optional[str] = None
    components: List[BundleComponent]
    pricing_mode: str = "fixed"
    fixed_price: float = 0.0
    percent_off: float = 0.0
    is_active: bool = True

class Bundle(BundleCreate):
    id: str
    created_at: str

class BundleGenerateIn(BaseModel):
    name: str
    components: List[BundleComponent]

class AdminToggle(BaseModel):
    is_admin: bool

class SuperToggle(BaseModel):
    is_super_admin: bool

class BlockToggle(BaseModel):
    is_blocked: bool

class SupportChatIn(BaseModel):
    session_id: str
    message: str
    email: Optional[str] = None

class SupportStatusIn(BaseModel):
    status: str

class SupportReplyIn(BaseModel):
    text: str

class OrderNoteIn(BaseModel):
    text: str
