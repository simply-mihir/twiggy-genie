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
    url = _env("DATABASE_URL", "postgresql://twiggy:twiggy@localhost:5433/twiggy")  # compose.yaml
    # Hosts hand out postgres:// URLs; SQLAlchemy wants the driver named.
    for prefix in ("postgres://", "postgresql://"):
        if url.startswith(prefix):
            return "postgresql+psycopg://" + url[len(prefix):]
    return url


_PRICES = {"gemini-3.5-flash-lite": (0.30, 2.50)}  # USD per million tokens in and out, on the paid tier


def _price() -> tuple[float, float]:
    return _PRICES.get(_env("LLM_MODEL").split(",")[0].strip(), (0, 0))


def _names(models: str) -> tuple[str, ...]:
    return tuple(m.strip() for m in models.split(",") if m.strip())


@dataclass(frozen=True)
class Provider:
    """Someone who runs language models for us, with limits of its own."""

    name: str
    base_url: str
    api_key: str
    models: tuple[str, ...]
    per_minute: int = 0  # requests, for each model; 0: it tells us itself


@dataclass(frozen=True)
class Settings:
    database_url: str = field(default_factory=_db_url)
    public_url: str = field(
        default_factory=lambda: _env("PUBLIC_URL", _env("RENDER_EXTERNAL_URL", f"http://localhost:{_env('PORT', '8080')}")).rstrip("/")
    )
    port: int = field(default_factory=lambda: int(_env("PORT", "8080")))
    # Genie reaches MCP over real HTTP, by default on this same process.
    mcp_url: str = field(
        default_factory=lambda: _env("MCP_URL", f"http://127.0.0.1:{_env('PORT', '8080')}/mcp")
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

    # Group orders
    group_ttl_s: int = 3 * 3600
    group_max_members: int = 20
    group_max_quantity: int = 5  # of one dish, per friend

    weather: bool = field(default_factory=lambda: _env("WEATHER", "on") != "off")

    # Auth
    session_days: int = 7
    mcp_token_days: int = 30
    eval_token_hours: int = 24
    mcp_calls_per_minute: int = 300  # per token
    mcp_requests_per_minute: int = 1500  # per address, before the token is even looked at
    # Behind a proxy that sets this header itself, it names the real client. X-Forwarded-For can be made up.
    # Render serves everything through Cloudflare, which overwrites CF-Connecting-IP.
    client_ip_header: str = field(default_factory=lambda: _env("CLIENT_IP_HEADER", "cf-connecting-ip" if _env("RENDER") else ""))
    rate_limits: bool = field(default_factory=lambda: _env("RATE_LIMITS", "on") != "off")

    # Housekeeping
    keep_awake: bool = field(default_factory=lambda: _env("KEEP_AWAKE", "on" if _env("RENDER") else "off") != "off")
    guest_days: int = 7  # test users from /api/eval/token, and visitors who try the demo
    chat_days: int = 90
    sentry_dsn: str = field(default_factory=lambda: _env("SENTRY_DSN"))

    # LLM: any OpenAI-compatible endpoint (Gemini, Groq, OpenRouter, ...)
    llm_base_url: str = field(default_factory=lambda: _env("LLM_BASE_URL"))
    llm_api_key: str = field(default_factory=lambda: _env("LLM_API_KEY"))
    llm_model: str = field(default_factory=lambda: _env("LLM_MODEL"))
    # A second provider, with a quota of its own, for when the first one has none left.
    llm_backup_base_url: str = field(default_factory=lambda: _env("LLM_BACKUP_BASE_URL"))
    llm_backup_api_key: str = field(default_factory=lambda: _env("LLM_BACKUP_API_KEY"))
    llm_backup_model: str = field(default_factory=lambda: _env("LLM_BACKUP_MODEL"))
    # These two need only a key. NVIDIA's is free, and it counts requests rather than tokens.
    nvidia_api_key: str = field(default_factory=lambda: _env("NVIDIA_API_KEY"))
    nvidia_model: str = field(default_factory=lambda: _env("NVIDIA_MODEL", "nvidia/nemotron-3.5-super-vl-120b-a12b,nvidia/nemotron-3.5-lightning-30b-a3b"))
    nvidia_per_minute: int = field(default_factory=lambda: int(_env("NVIDIA_PER_MINUTE", "36")))  # it allows about 40, for each model
    # Ollama's cloud bills every token since December 2026. An Ollama of your own is free: OLLAMA_BASE_URL=http://localhost:11434/v1
    ollama_base_url: str = field(default_factory=lambda: _env("OLLAMA_BASE_URL"))
    ollama_api_key: str = field(default_factory=lambda: _env("OLLAMA_API_KEY"))
    ollama_model: str = field(default_factory=lambda: _env("OLLAMA_MODEL", "gpt-oss:20b"))
    llm_always: bool = field(default_factory=lambda: _env("LLM_ALWAYS", "off") != "off")  # even when the code is certain
    llm_price_in: float = field(default_factory=lambda: float(_env("LLM_PRICE_IN_PER_M", str(_price()[0]))))
    llm_price_out: float = field(default_factory=lambda: float(_env("LLM_PRICE_OUT_PER_M", str(_price()[1]))))
    llm_timeout_s: float = field(default_factory=lambda: float(_env("LLM_TIMEOUT_S", "10")))
    llm_hedge_s: float = field(default_factory=lambda: float(_env("LLM_HEDGE_S", "2")))  # then also ask the backup
    llm_turn_s: float = field(default_factory=lambda: float(_env("LLM_TURN_S", "15")))  # for all models together, per message; then the rules answer
    llm_wait_s: float = field(default_factory=lambda: float(_env("LLM_WAIT_S", "5")))  # for a turn, when we have used up a minute's requests
    model_turns_per_hour: int = field(default_factory=lambda: int(_env("MODEL_TURNS_PER_HOUR", "60")))  # per user: the free quotas are everyone's
    llm_max_retries: int = field(default_factory=lambda: int(_env("LLM_MAX_RETRIES", "1")))
    max_tool_rounds: int = 5
    max_message_tokens: int = 9_000  # a model that goes in circles is stopped here, and code finishes
    turns_at_once: int = field(default_factory=lambda: int(_env("TURNS_AT_ONCE", "1")))  # not counting those waiting for a model
    threads: int = field(default_factory=lambda: int(_env("THREADS", "4")))

    @property
    def llm_providers(self) -> list[Provider]:
        """In the order they are asked. The one that counts tokens comes after the one that does not, so that it lasts."""
        found = [Provider("first", self.llm_base_url, self.llm_api_key, _names(self.llm_model))]
        if self.nvidia_api_key:
            found.append(Provider("nvidia", "https://integrate.api.nvidia.com/v1", self.nvidia_api_key, _names(self.nvidia_model),
                                  per_minute=self.nvidia_per_minute))
        if self.llm_backup_api_key:
            found.append(Provider("backup", self.llm_backup_base_url, self.llm_backup_api_key, _names(self.llm_backup_model)))
        if self.ollama_api_key or self.ollama_base_url:
            found.append(Provider("ollama", self.ollama_base_url or "https://ollama.com/v1", self.ollama_api_key or "ollama", _names(self.ollama_model)))
        return found

    @property
    def llm_models(self) -> list[str]:
        """Every model, best first. LLM_MODEL and the others may list several: "first-choice,backup"."""
        return list(dict.fromkeys(m for p in self.llm_providers for m in p.models))

    @property
    def llm_backups(self) -> list[str]:
        """The models of every provider but the first."""
        return [m for m in self.llm_models if self.llm_provider(m).name != "first"]

    def llm_provider(self, model: str) -> Provider:
        """Who to ask for this model. If two offer it under one name, the first of them."""
        return next(p for p in self.llm_providers if model in p.models)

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

# Neighbourhoods with approximate centres, so an ETA can start from somewhere better than the city centre.
AREAS: dict[str, dict[str, tuple[float, float]]] = {
    "Bengaluru": {"Indiranagar": (12.9719, 77.6412), "Koramangala": (12.9352, 77.6245), "HSR Layout": (12.9116, 77.6474),
                  "Whitefield": (12.9698, 77.7500), "Jayanagar": (12.9250, 77.5938), "Malleshwaram": (13.0031, 77.5643)},
    "Mumbai": {"Andheri": (19.1197, 72.8464), "Bandra": (19.0596, 72.8295), "Dadar": (19.0178, 72.8478),
               "Powai": (19.1176, 72.9060), "Colaba": (18.9067, 72.8147), "Borivali": (19.2307, 72.8567)},
    "Delhi": {"Connaught Place": (28.6315, 77.2167), "Hauz Khas": (28.5494, 77.2001), "Saket": (28.5245, 77.2066),
              "Karol Bagh": (28.6514, 77.1907), "Dwarka": (28.5921, 77.0460), "Lajpat Nagar": (28.5677, 77.2433)},
    "Hyderabad": {"Banjara Hills": (17.4156, 78.4347), "Gachibowli": (17.4401, 78.3489), "Hitech City": (17.4435, 78.3772),
                  "Secunderabad": (17.4399, 78.4983), "Kukatpally": (17.4849, 78.4138), "Charminar": (17.3616, 78.4747)},
    "Pune": {"Koregaon Park": (18.5362, 73.8940), "Kothrud": (18.5074, 73.8077), "Hinjawadi": (18.5913, 73.7389),
             "Viman Nagar": (18.5679, 73.9143), "Shivajinagar": (18.5308, 73.8475), "Hadapsar": (18.5089, 73.9260)},
    "Chennai": {"T Nagar": (13.0418, 80.2341), "Adyar": (13.0012, 80.2565), "Anna Nagar": (13.0850, 80.2101),
                "Velachery": (12.9815, 80.2180), "Mylapore": (13.0368, 80.2676), "Nungambakkam": (13.0569, 80.2425)},
}
# Everywhere we deliver from, by name; "" is the city centre. Someone further than this from all of them is not served yet.
PLACES = {c: {"": centre, **AREAS[c]} for c, centre in CITIES.items()}
REACH_KM = 12
