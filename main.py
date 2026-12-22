"""Main FastAPI application entry point.

This module initializes the Scroll Press application, a modern HTML-native preprint
server for academic research documents written in web-native formats.

"""

from contextlib import asynccontextmanager
import os

from fastapi import Depends, FastAPI
from fastapi.staticfiles import StaticFiles
import sentry_sdk
from sentry_sdk.integrations.asyncio import AsyncioIntegration
from sentry_sdk.integrations.fastapi import FastApiIntegration
from sentry_sdk.integrations.sqlalchemy import SqlalchemyIntegration
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.exceptions import HTTPException as StarletteHTTPException
from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

from app.content_domain import ContentDomainMiddleware
from app.database import get_db
from app.exception_handlers import (
    http_exception_handler,
    internal_server_error_handler,
)
from app.logging_config import get_logger
from app.middleware import (
    CSRFMiddleware,
    EmailVerificationMiddleware,
    HTTPSRedirectMiddleware,
    LoggingMiddleware,
    RateLimitMiddleware,
    SecFetchSiteMiddleware,
    SecurityHeadersMiddleware,
    StaticFilesCacheMiddleware,
    WwwRedirectMiddleware,
)
from app.routes import api, auth, main, orcid, scrolls
from app.security.nonce_middleware import NonceMiddleware
from app.sentry_config import before_send
from app.startup_guard import check_test_switches

# Initialize Sentry for error tracking and performance monitoring
sentry_dsn = os.getenv("SENTRY_DSN")
if sentry_dsn:
    environment = os.getenv("ENVIRONMENT", "development")

    sentry_sdk.init(
        dsn=sentry_dsn,
        integrations=[
            FastApiIntegration(),
            SqlalchemyIntegration(),
            AsyncioIntegration(),
        ],
        # Performance monitoring - sample rates by environment
        traces_sample_rate=1.0 if environment == "development" else 0.05,  # 5% in production
        profiles_sample_rate=1.0 if environment == "development" else 0.05,  # 5% in production
        # Environment and release tracking
        environment=environment,
        release=os.getenv("GIT_COMMIT", "dev"),
        # Error handling configuration
        attach_stacktrace=True,
        send_default_pii=False,  # GDPR compliance - no user emails/IPs in errors
        max_breadcrumbs=50,
        before_send=lambda event, hint: before_send(event, hint, environment=environment),
    )


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Application lifespan context manager.

    Handles startup and shutdown events for the FastAPI application.
    Creates database tables on startup if they don't exist.
    """
    # Startup
    logger = get_logger()
    logger.info("Starting Scroll Press application")

    # Validate Zenodo configuration
    from app.integrations.zenodo import get_zenodo_client

    zenodo_client = get_zenodo_client()
    if zenodo_client is None:
        logger.warning(
            "Zenodo API token not configured or is a placeholder. "
            "DOI minting will be disabled. Set ZENODO_API_TOKEN to enable."
        )
    else:
        logger.info("Zenodo client initialized successfully")
        await zenodo_client.close()

    # Skip database operations during startup to avoid Supabase pgbouncer prepared statement issues
    # But ensure database connectivity in CI/testing environments
    if os.getenv("TESTING") == "1":
        from app.database import Base, engine

        # Import all models to ensure they're registered with Base.metadata
        from app.models.scroll import Scroll, Subject  # noqa: F401
        from app.models.user import User  # noqa: F401

        # Verify database connectivity and tables exist
        try:
            async with engine.begin() as conn:
                # Check if tables exist, create if they don't
                await conn.run_sync(Base.metadata.create_all)
            logger.info("Database tables verified/created successfully")
        except Exception as e:
            logger.error(f"Database setup failed: {e}")

    yield
    # Shutdown (if needed)
    logger.info("Shutting down Scroll Press application")


check_test_switches()

app = FastAPI(
    title="Press - Modern Preprint Server",
    description="HTML-native academic document preprint server",
    version="0.1.0",
    lifespan=lifespan,
)

# Add middleware (order matters - last added runs first)
app.add_middleware(StaticFilesCacheMiddleware)
app.add_middleware(SecurityHeadersMiddleware)
app.add_middleware(LoggingMiddleware)
app.add_middleware(CSRFMiddleware)
# Added after CSRF so it runs before it (the last middleware added runs first).
app.add_middleware(SecFetchSiteMiddleware)
app.add_middleware(EmailVerificationMiddleware)
# Nonce middleware must run before SecurityHeadersMiddleware to generate nonces
app.add_middleware(NonceMiddleware)

# Only add HTTPS redirect in production (when DATABASE_URL contains a remote host)
database_url = os.getenv("DATABASE_URL", "")
is_production = "supabase.com" in database_url or "amazonaws.com" in database_url
if is_production:
    # HTTPS redirect should be one of the first to run (added last)
    app.add_middleware(HTTPSRedirectMiddleware)

# Disable rate limiting during tests
is_testing = os.getenv("TESTING", "").lower() in ("true", "1", "yes")
rate_limit_enabled = not is_testing
app.add_middleware(RateLimitMiddleware, enabled=rate_limit_enabled)

# Requests to the content domain are mapped onto the paper routes before any other
# middleware sees them (app/content_domain.py). Added here so that only ProxyHeaders and
# the www redirect run first.
app.add_middleware(ContentDomainMiddleware)

# Answers requests to www.scroll.press with a redirect before anything else runs. It
# ignores every other host, including the content domain.
app.add_middleware(WwwRedirectMiddleware)

# Trust X-Forwarded-* headers from Fly's TLS-terminating edge so request.url.scheme
# reflects the original https scheme. Must be the outermost middleware (added last,
# runs first) so every downstream middleware and route sees the rewritten scope.
app.add_middleware(ProxyHeadersMiddleware, trusted_hosts="*")

# Static files
app.mount("/static", StaticFiles(directory="static"), name="static")

# Mount brand assets
brand_paths = ["brand", os.path.join(os.path.dirname(os.path.abspath(__file__)), "brand")]

brand_dir = None
for path in brand_paths:
    if os.path.exists(path):
        brand_dir = path
        break

if brand_dir:
    app.mount("/brand", StaticFiles(directory=brand_dir), name="brand")

# Exception handlers -- HTTPException must be registered explicitly so the generic
# Exception handler doesn't swallow it and return HTML for non-HTML assets.
app.add_exception_handler(StarletteHTTPException, http_exception_handler)
app.add_exception_handler(Exception, internal_server_error_handler)


# Health check endpoint for monitoring
# The session comes from get_db, like every other route, so tests that point get_db at
# the test database check that database (it used to open its own session).
@app.get("/health")
async def health_check(db: AsyncSession = Depends(get_db)):
    """Health check endpoint for load balancers and monitoring.

    Includes database connectivity and latency metrics to detect connection issues early.
    """
    import time

    from sqlalchemy import func, select, text

    from app.models.scroll import Scroll

    start_time = time.time()

    try:
        # Test database connectivity and measure latency
        db_ping_start = time.time()
        await db.execute(text("SELECT 1"))
        db_latency = round((time.time() - db_ping_start) * 1000, 2)

        # Test scrolls table specifically (most critical table)
        scrolls_check_start = time.time()
        result = await db.execute(select(func.count(Scroll.id)))
        scroll_count = result.scalar()
        scrolls_latency = round((time.time() - scrolls_check_start) * 1000, 2)

        total_time = round((time.time() - start_time) * 1000, 2)

        return {
            "status": "healthy",
            "service": "scroll-press",
            "commit": os.getenv("GIT_COMMIT", "dev"),
            "timestamp": time.time(),
            "response_time_ms": total_time,
            "metrics": {
                "db_latency_ms": db_latency,
                "scrolls_query_latency_ms": scrolls_latency,
                "scroll_count": scroll_count,
            },
        }
    except Exception as e:
        total_time = round((time.time() - start_time) * 1000, 2)

        error_details = {
            "status": "unhealthy",
            "service": "scroll-press",
            "commit": os.getenv("GIT_COMMIT", "dev"),
            "timestamp": time.time(),
            "response_time_ms": total_time,
            "error": str(e),
            "error_type": type(e).__name__,
        }

        # Include partial metrics if we got that far
        if "db_latency" in locals():
            error_details["metrics"] = {"db_latency_ms": db_latency}

        return error_details


# Include routers
app.include_router(main.router)
app.include_router(auth.router)
app.include_router(scrolls.router)
app.include_router(api.router)
app.include_router(orcid.router)
