import os
import asyncio
from collections.abc import Awaitable, Callable
from fastapi import FastAPI, Request, Response
from starlette.middleware.cors import CORSMiddleware

from core import client, db, logger
from storage import init_storage
from deps import public_base_url
from seed import seed_initial_data
from coa import migrate_legacy_lab_results
from product_images import migrate_product_images_v2, migrate_bundle_images
from routes.auth import router as auth_router
from routes.catalog import router as catalog_router
from routes.store import router as store_router
from routes.orders import router as orders_router, REJECTION_LOG_TTL_DAYS
from routes.users import router as users_router
from routes.support import router as support_router
from routes.bulletin import router as bulletin_router, bulletin_autogen_loop
from routes.analytics import router as analytics_router
from routes.guides import router as guides_router
from routes.aeo import router as aeo_router
from routes.campaigns import router as campaigns_router
import campaigns

app = FastAPI()

# aeo_router before guides_router: its fixed /g/* paths must win over the /g/{slug} catch-all
for r in (auth_router, catalog_router, store_router, orders_router, users_router, support_router, bulletin_router,
          analytics_router, aeo_router, campaigns_router, guides_router):
    app.include_router(r, prefix="/api")


@app.on_event("startup")
async def startup() -> None:
    try:
        init_storage()
        logger.info("Storage initialized")
    except Exception as e:
        logger.error(f"Storage init failed: {e}")
    try:
        await db.users.create_index("email", unique=True)
        await db.login_attempts.create_index("identifier")
        await db.payment_transactions.create_index("session_id")
        await db.coa_records.create_index([("product_id", 1), ("test_date", -1), ("created_at", -1)])
        await db.admin_logs.create_index([("created_at", -1)])
        await db.order_rejections.create_index([("created_at", -1)])
        await db.order_rejections.create_index("ts", expireAfterSeconds=REJECTION_LOG_TTL_DAYS * 86400)
        await db.carts.create_index("user_id")
        await db.page_views.create_index([("day", 1)])
        await db.page_views.create_index("session_id")
        await db.support_chats.create_index("session_id", unique=True)
        await db.guides.create_index("peptide", unique=True)
        await db.guides.create_index("slug", unique=True)
        await db.affiliate_payouts.create_index([("coupon_id", 1), ("seq", 1)], unique=True,
                                                partialFilterExpression={"seq": {"$exists": True}})
        await db.cron_runs.create_index("run_id", unique=True)
        await db.cron_runs.create_index("ts", expireAfterSeconds=7 * 86400)
        await db.coupon_user_claims.create_index([("coupon_id", 1), ("user_id", 1)], unique=True)
        await db.coupon_user_claims.create_index("order_id")
        await db.subscribers.create_index("email", unique=True)
        await db.subscribers.create_index("token", unique=True)
        await db.suppressions.create_index("email", unique=True)
        await db.campaign_sends.create_index("token", unique=True)
        await db.campaign_sends.create_index([("campaign_id", 1), ("status", 1)])
        await db.consent_events.create_index([("email", 1), ("created_at", -1)])
        await db.resubscribe_tokens.create_index("created_at", expireAfterSeconds=48 * 3600)
    except Exception as e:
        logger.error(f"Index creation failed: {e}")
    _background_tasks.add(asyncio.create_task(bulletin_autogen_loop()))
    await seed_initial_data()
    await migrate_legacy_lab_results()
    await migrate_product_images_v2()
    await migrate_bundle_images()
    try:
        await campaigns.sync_customers()
        await campaigns.dispatch_due(public_base_url())  # resume any send interrupted by a restart
    except Exception as e:
        logger.error(f"Campaign startup sync failed: {e}")


_background_tasks: set = set()  # keep references so the loops are never garbage-collected mid-run


@app.middleware("http")
async def security_headers(request: Request, call_next: Callable[[Request], Awaitable[Response]]) -> Response:
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
    response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
    return response

_cors_origins = [o.strip() for o in os.environ.get('CORS_ORIGINS', '').split(',') if o.strip()]
if "*" in _cors_origins:
    # Wildcard + credentials makes Starlette reflect ANY origin on cookie requests (SEC-001); never allow it.
    logger.warning("CORS_ORIGINS contains '*' — ignored; using explicit origins + CORS_ORIGIN_REGEX only")
    _cors_origins = [o for o in _cors_origins if o != "*"]

app.add_middleware(
    CORSMiddleware,
    allow_credentials=True,
    allow_origins=_cors_origins,
    allow_origin_regex=os.environ.get('CORS_ORIGIN_REGEX') or None,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.on_event("shutdown")
async def shutdown_db_client() -> None:
    client.close()
