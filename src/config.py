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


class _AutoTriageThresholdsConfig:
    def __init__(self, data: dict[str, Any]):
        self.low_max: int = int(data.get("low_max", 2))
        self.medium_max: int = int(data.get("medium_max", 5))
        if self.medium_max < self.low_max:
            self.medium_max = self.low_max


class _AutoTriageTierMapConfig:
    def __init__(self, data: dict[str, Any]):
        self.low: str = data.get("low", "proxy/cheap")
        self.medium: str = data.get("medium", "proxy/haiku")
        self.high: str = data.get("high", "proxy/high")


class _AutoTriageSignalsConfig:
    def __init__(self, data: dict[str, Any]):
        self.message_count: bool = bool(data.get("message_count", True))
        self.input_size: bool = bool(data.get("input_size", True))
        self.tool_use: bool = bool(data.get("tool_use", True))
        self.system_prompt: bool = bool(data.get("system_prompt", True))
        self.output_constraints: bool = bool(data.get("output_constraints", True))
        self.image_content: bool = bool(data.get("image_content", True))


class _AutoTriageConfig:
    def __init__(self, data: dict[str, Any]):
        self.enabled: bool = bool(data.get("enabled", False))
        self.alias: str = data.get("alias", "proxy/auto")
        self.thresholds = _AutoTriageThresholdsConfig(data.get("thresholds", {}))
        self.tier_map = _AutoTriageTierMapConfig(data.get("tier_map", {}))
        self.profile_ceiling: dict[str, str] = {
            str(profile).lower(): str(model)
            for profile, model in data.get("profile_ceiling", {}).items()
        }
        self.budget_aware: bool = bool(data.get("budget_aware", False))
        self.budget_pressure_threshold: float = float(
            data.get("budget_pressure_threshold", 80)
        )
        self.signals = _AutoTriageSignalsConfig(data.get("signals", {}))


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
DIRECT_MODEL_MAP: dict[str, str] = _routing.get("direct_model_map", {})

# --- Auto triage ---
AUTO_TRIAGE = _AutoTriageConfig(_raw.get("auto_triage", {}))
AUTO_TRIAGE_ENABLED: bool = AUTO_TRIAGE.enabled
AUTO_TRIAGE_ALIAS: str = AUTO_TRIAGE.alias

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


def resolve_direct_model(model: str) -> str:
    """Map direct-route aliases (for example proxy/high) to Anthropic model IDs."""
    return DIRECT_MODEL_MAP.get(model, model)


def estimate_cost(model: str, input_tokens: int, output_tokens: int) -> float:
    """Estimate cost in USD for a request."""
    rates = PRICING.get(model, {})
    input_rate = rates.get("input", 0)
    output_rate = rates.get("output", 0)
    return (input_tokens * input_rate + output_tokens * output_rate) / 1_000_000


def is_cheap_model(model: str) -> bool:
    """Check if a model name should route to the cheap provider."""
    return any(model.startswith(prefix) for prefix in CHEAP_PREFIXES)
