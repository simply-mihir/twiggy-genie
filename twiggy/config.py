"""All runtime configuration, read once from the environment."""

import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")


def _env(name: str, default: str = "") -> str:
    return os.environ.get(name, "").strip() or default


def _db_url() -> str:
    url = _env("DATABASE_URL", f"sqlite:///{ROOT / 'twiggy.db'}")
    # Hosts hand out postgres:// URLs; SQLAlchemy wants the driver named.
    for prefix in ("postgres://", "postgresql://"):
        if url.startswith(prefix):
            return "postgresql+psycopg://" + url[len(prefix):]
    return url


@dataclass(frozen=True)
class Settings:
    database_url: str = field(default_factory=_db_url)
    public_url: str = field(
        default_factory=lambda: _env("PUBLIC_URL", _env("RENDER_EXTERNAL_URL", "http://127.0.0.1:8000")).rstrip("/")
    )
    port: int = field(default_factory=lambda: int(_env("PORT", "8000")))
    # Genie reaches MCP over real HTTP, by default on this same process.
    mcp_url: str = field(
        default_factory=lambda: _env("MCP_URL", f"http://127.0.0.1:{_env('PORT', '8000')}/mcp")
    )

    # Business rules
    reconfirm_above: int = 2000
    confirmation_ttl_s: int = field(default_factory=lambda: int(_env("CONFIRMATION_TTL_S", "600")))
    max_quantity: int = 50
    default_budget: int = 500

    # ETA model: straight-line km * road factor at city speed
    road_factor: float = 1.3
    city_kmph: float = 25.0

    # Order simulator, in real seconds
    sim_accept_s: float = field(default_factory=lambda: float(_env("SIM_ACCEPT_S", "20")))
    sim_prepare_s: float = field(default_factory=lambda: float(_env("SIM_PREPARE_S", "90")))
    sim_seconds_per_minute: float = field(default_factory=lambda: float(_env("SIM_SECONDS_PER_MINUTE", "3")))

    # Auth
    session_days: int = 7
    mcp_token_days: int = 30
    eval_token_hours: int = 24
    rate_limits: bool = field(default_factory=lambda: _env("RATE_LIMITS", "on") != "off")

    # LLM: any OpenAI-compatible endpoint (Gemini, Groq, OpenRouter, ...)
    llm_base_url: str = field(default_factory=lambda: _env("LLM_BASE_URL"))
    llm_api_key: str = field(default_factory=lambda: _env("LLM_API_KEY"))
    llm_model: str = field(default_factory=lambda: _env("LLM_MODEL"))
    llm_price_in: float = field(default_factory=lambda: float(_env("LLM_PRICE_IN_PER_M", "0")))
    llm_price_out: float = field(default_factory=lambda: float(_env("LLM_PRICE_OUT_PER_M", "0")))
    llm_timeout_s: float = field(default_factory=lambda: float(_env("LLM_TIMEOUT_S", "10")))
    llm_max_retries: int = field(default_factory=lambda: int(_env("LLM_MAX_RETRIES", "1")))
    max_tool_rounds: int = 8

    @property
    def llm_models(self) -> list[str]:
        """LLM_MODEL may list backups: "first-choice,backup"."""
        return [m.strip() for m in self.llm_model.split(",") if m.strip()]

    @property
    def llm_enabled(self) -> bool:
        return bool(self.llm_api_key and self.llm_model)


settings = Settings()

# Centres double as the default delivery point when a profile has only a city.
CITIES: dict[str, tuple[float, float]] = {
    "Bengaluru": (12.9716, 77.5946),
    "Mumbai": (19.0760, 72.8777),
    "Delhi": (28.6139, 77.2090),
    "Hyderabad": (17.3850, 78.4867),
    "Pune": (18.5204, 73.8567),
    "Chennai": (13.0827, 80.2707),
}
CITY_ALIASES = {
    "bangalore": "Bengaluru", "bengaluru": "Bengaluru", "bombay": "Mumbai", "mumbai": "Mumbai",
    "delhi": "Delhi", "new delhi": "Delhi", "hyderabad": "Hyderabad", "pune": "Pune",
    "madras": "Chennai", "chennai": "Chennai",
}
