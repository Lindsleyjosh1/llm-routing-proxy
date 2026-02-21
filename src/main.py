"""FastAPI app with lifespan-managed shared httpx clients."""

import logging
import secrets
import uuid
from contextlib import asynccontextmanager

import httpx
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse

from src import db
from src.config import ANTHROPIC, OPENROUTER, PROXY_AUTH_TOKEN
from src.metrics import get_cost_summary
from src.providers.anthropic import AnthropicProvider
from src.providers.openrouter import OpenRouterProvider
from src.request_context import get_request_id, reset_request_id, set_request_id
from src.router import init_providers, providers_ready, route_inference
from src.schemas import ChatRequest

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(name)-25s %(levelname)-5s req=%(request_id)s %(message)s",
)
logger = logging.getLogger("proxy.main")


class RequestIdFilter(logging.Filter):
    """Attach per-request correlation id to all log records."""

    def filter(self, record: logging.LogRecord) -> bool:
        record.request_id = get_request_id()
        return True


_root_logger = logging.getLogger()
if not any(
    isinstance(existing_filter, RequestIdFilter)
    for handler in _root_logger.handlers
    for existing_filter in handler.filters
):
    for handler in _root_logger.handlers:
        handler.addFilter(RequestIdFilter())


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Startup: create shared httpx clients + init DB. Shutdown: close them."""
    if PROXY_AUTH_TOKEN is None:
        raise RuntimeError(
            "PROXY_AUTH_TOKEN is required (fail-closed mode). "
            "Set PROXY_AUTH_TOKEN and send it via x-proxy-auth."
        )

    logger.info("Starting LLM routing proxy...")

    anthropic_http2 = True
    try:
        import h2  # noqa: F401
    except ImportError:
        anthropic_http2 = False
        logger.warning("h2 is not installed; using HTTP/1.1 for Anthropic client")

    # Shared httpx clients (fixes connection leak from prototype)
    anthropic_client = httpx.AsyncClient(
        timeout=httpx.Timeout(ANTHROPIC.timeout, connect=10),
        http2=anthropic_http2,
    )
    openrouter_client = httpx.AsyncClient(
        timeout=httpx.Timeout(OPENROUTER.timeout, connect=10),
    )

    # Initialize providers
    anthropic_provider = AnthropicProvider(anthropic_client)
    openrouter_provider = OpenRouterProvider(openrouter_client)
    init_providers(anthropic_provider, openrouter_provider)

    # Initialize database
    await db.init()
    logger.info("Database initialized")

    logger.info("Proxy ready on http://127.0.0.1:8000")
    yield

    # Shutdown
    logger.info("Shutting down...")
    await anthropic_client.aclose()
    await openrouter_client.aclose()
    await db.close()


app = FastAPI(
    title="LLM Routing Proxy",
    version="1.0.0",
    lifespan=lifespan,
)


async def verify_auth(request: Request):
    """Verify proxy access token using dedicated x-proxy-auth header."""
    if PROXY_AUTH_TOKEN is None:
        raise HTTPException(status_code=503, detail="Proxy auth is not configured")

    client_token = request.headers.get("x-proxy-auth", "")
    if not secrets.compare_digest(client_token, PROXY_AUTH_TOKEN):
        raise HTTPException(status_code=401, detail="Invalid or missing x-proxy-auth")


async def _readiness_state() -> tuple[bool, str]:
    if not providers_ready():
        return False, "providers_not_initialized"

    try:
        await db.get_db()
    except RuntimeError:
        return False, "db_not_initialized"

    return True, "ok"


@app.middleware("http")
async def request_id_middleware(request: Request, call_next):
    incoming = request.headers.get("x-request-id", "").strip()
    request_id = incoming or uuid.uuid4().hex

    token = set_request_id(request_id)
    request.state.request_id = request_id

    try:
        response = await call_next(request)
    finally:
        reset_request_id(token)

    response.headers["x-request-id"] = request_id
    return response


@app.get("/health")
async def health():
    return {"status": "ok", "service": "llm-routing-proxy"}


@app.get("/health/ready")
async def health_ready():
    ready, reason = await _readiness_state()
    if not ready:
        return JSONResponse(
            status_code=503,
            content={
                "status": "not_ready",
                "service": "llm-routing-proxy",
                "reason": reason,
            },
        )
    return {"status": "ready", "service": "llm-routing-proxy"}


@app.post("/v1/messages", dependencies=[Depends(verify_auth)])
async def messages(request_data: ChatRequest, request: Request):
    logger.info(
        "Request start: path=%s model=%s stream=%s",
        request.url.path,
        request_data.model,
        bool(request_data.stream),
    )
    headers = dict(request.headers)
    result = await route_inference(request_data, headers)

    # If result is a StreamingResponse, return directly
    if hasattr(result, "body_iterator"):
        return result

    # Otherwise it's a dict — return as JSON
    return JSONResponse(content=result)


@app.get("/metrics", dependencies=[Depends(verify_auth)])
async def metrics(hours: int = 24):
    logger.info("Metrics request: hours=%s", hours)
    summary = await get_cost_summary(hours)
    return summary
