"""FastAPI app with lifespan-managed shared httpx clients."""

import logging
import secrets
from contextlib import asynccontextmanager

import httpx
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse

from src import db
from src.config import ANTHROPIC, OPENROUTER, PROXY_AUTH_TOKEN
from src.metrics import get_cost_summary
from src.providers.anthropic import AnthropicProvider
from src.providers.openrouter import OpenRouterProvider
from src.router import init_providers, route_inference
from src.schemas import ChatRequest

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(name)-25s %(levelname)-5s %(message)s",
)
logger = logging.getLogger("proxy.main")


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


@app.get("/health")
async def health():
    return {"status": "ok", "service": "llm-routing-proxy"}


@app.post("/v1/messages", dependencies=[Depends(verify_auth)])
async def messages(request_data: ChatRequest, request: Request):
    headers = dict(request.headers)
    result = await route_inference(request_data, headers)

    # If result is a StreamingResponse, return directly
    if hasattr(result, "body_iterator"):
        return result

    # Otherwise it's a dict — return as JSON
    return JSONResponse(content=result)


@app.get("/metrics", dependencies=[Depends(verify_auth)])
async def metrics(hours: int = 24):
    summary = await get_cost_summary(hours)
    return summary
