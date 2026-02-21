"""Configuration loader — merges config.yaml with environment variables."""

import os
from pathlib import Path
from typing import Any

import yaml
from dotenv import load_dotenv

load_dotenv()

_CONFIG_PATH = Path(__file__).resolve().parent.parent / "config.yaml"


def _load_yaml() -> dict[str, Any]:
    with open(_CONFIG_PATH) as f:
        return yaml.safe_load(f)


_raw = _load_yaml()


# --- Provider config ---
class _ProviderConfig:
    def __init__(self, data: dict[str, Any]):
        self.base_url: str = data["base_url"]
        self.timeout: int = data.get("timeout", 120)
        self.api_version: str | None = data.get("api_version")
        self.app_name: str | None = data.get("app_name")
        self.app_url: str | None = data.get("app_url")


ANTHROPIC = _ProviderConfig(_raw["providers"]["anthropic"])
OPENROUTER = _ProviderConfig(_raw["providers"]["openrouter"])

# --- API keys (from env only, never from yaml) ---
ANTHROPIC_API_KEY: str = os.getenv("ANTHROPIC_API_KEY", "")
OPENROUTER_API_KEY: str = os.getenv("OPENROUTER_API_KEY", "")

# --- Optional proxy auth (from env only) ---
_auth = _raw.get("auth", {})
PROXY_AUTH_TOKEN_ENV: str = _auth.get("token_env", "PROXY_AUTH_TOKEN")
PROXY_AUTH_TOKEN: str | None = os.getenv(PROXY_AUTH_TOKEN_ENV) or None

# --- Model routing ---
_routing = _raw["model_routing"]
CHEAP_PREFIXES: list[str] = _routing["cheap_prefixes"]
DEFAULT_CHEAP_MODEL: str = _routing["default_cheap_model"]
FALLBACK_MODEL: str = _routing["fallback_model"]
MODEL_MAP: dict[str, str] = _routing.get("model_map", {})

# --- Quality gate ---
_qg = _raw["quality_gate"]
QUALITY_GATE_ENABLED: bool = _qg["enabled"]
QUALITY_GATE_THRESHOLD: float = _qg["threshold"]

# --- Circuit breaker ---
_cb = _raw["circuit_breaker"]
CB_FAILURE_THRESHOLD: int = _cb["failure_threshold"]
CB_RECOVERY_TIMEOUT: int = _cb["recovery_timeout"]
CB_HALF_OPEN_MAX_CALLS: int = _cb["half_open_max_calls"]

# --- Pricing (cost per 1M tokens) ---
PRICING: dict[str, dict[str, float]] = _raw.get("pricing", {})


def resolve_openrouter_model(proxy_model: str) -> str:
    """Map a proxy/ model name to an OpenRouter model ID."""
    return MODEL_MAP.get(proxy_model, DEFAULT_CHEAP_MODEL)


def estimate_cost(model: str, input_tokens: int, output_tokens: int) -> float:
    """Estimate cost in USD for a request."""
    rates = PRICING.get(model, {})
    input_rate = rates.get("input", 0)
    output_rate = rates.get("output", 0)
    return (input_tokens * input_rate + output_tokens * output_rate) / 1_000_000


def is_cheap_model(model: str) -> bool:
    """Check if a model name should route to the cheap provider."""
    return any(model.startswith(prefix) for prefix in CHEAP_PREFIXES)
