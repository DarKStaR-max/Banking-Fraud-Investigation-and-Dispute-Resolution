from __future__ import annotations

import os
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

PACKAGE_DIR = Path(__file__).resolve().parent
PROJECT_DIR = PACKAGE_DIR.parent


def _load_dotenv() -> None:
    env_file = PROJECT_DIR / ".env"
    if not env_file.exists():
        return
    for line in env_file.read_text().splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, _, value = line.partition("=")
            if value.strip():
                os.environ.setdefault(key.strip(), value.strip())


_load_dotenv()


def _path(env: str, default: Path) -> str:
    value = os.getenv(env)
    if not value:
        return str(default)
    p = Path(value)
    return str(p if p.is_absolute() else PROJECT_DIR / p)


@dataclass(frozen=True)
class Settings:
    db_path: str = field(default_factory=lambda: _path("FINTRUST_DB", PROJECT_DIR / "var" / "fintrust.db"))
    checkpoint_db: str = field(
        default_factory=lambda: _path("FINTRUST_CHECKPOINT_DB", PROJECT_DIR / "var" / "checkpoints.db")
    )
    fixtures_path: str = field(
        default_factory=lambda: _path("FINTRUST_FIXTURES", PACKAGE_DIR / "data" / "fixtures.json")
    )
    policy_dir: str = field(default_factory=lambda: _path("FINTRUST_POLICY_DIR", PACKAGE_DIR / "data" / "policies"))
    llm_mode: str = field(default_factory=lambda: os.getenv("FINTRUST_LLM_MODE", "auto").lower())
    google_api_key: str | None = field(
        default_factory=lambda: os.getenv("GOOGLE_API_KEY") or os.getenv("GEMINI_API_KEY") or None
    )
    gemini_model: str = field(default_factory=lambda: os.getenv("FINTRUST_GEMINI_MODEL", "gemini-2.5-flash"))
    embedding_model: str = field(
        default_factory=lambda: os.getenv("FINTRUST_EMBEDDING_MODEL", "gemini-embedding-001")
    )
    default_runtime: str = field(default_factory=lambda: os.getenv("FINTRUST_DEFAULT_RUNTIME", "langgraph"))
    rag_min_score: float = field(default_factory=lambda: float(os.getenv("FINTRUST_RAG_MIN_SCORE", "0.12")))
    rag_min_score_gemini: float = field(
        default_factory=lambda: float(os.getenv("FINTRUST_RAG_MIN_SCORE_GEMINI", "0.55"))
    )
    rag_top_k: int = field(default_factory=lambda: int(os.getenv("FINTRUST_RAG_TOP_K", "3")))
    unavailable_tools: frozenset[str] = field(
        default_factory=lambda: frozenset(
            t.strip() for t in os.getenv("FINTRUST_UNAVAILABLE_TOOLS", "").split(",") if t.strip()
        )
    )
    users_json: str | None = field(default_factory=lambda: os.getenv("FINTRUST_USERS_JSON") or None)

    @property
    def use_gemini(self) -> bool:
        if self.llm_mode == "offline":
            return False
        return bool(self.google_api_key)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()


def reset_settings() -> None:
    get_settings.cache_clear()
