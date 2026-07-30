from functools import lru_cache
from pathlib import Path
import os


BASE_DIR = Path(__file__).resolve().parents[1]
DATA_DIR = BASE_DIR / "data"
DEFAULT_CHAT_HISTORY_TOKEN_BUDGET = 12_000


class Settings:
    def __init__(self) -> None:
        self.database_path = Path(os.getenv("DATABASE_PATH", DATA_DIR / "arxiv_wiki.sqlite3"))
        self.upload_dir = Path(os.getenv("UPLOAD_DIR", DATA_DIR / "uploads"))
        self.session_cookie_name = os.getenv("SESSION_COOKIE_NAME", "paperwiki_session").strip()
        self.session_ttl_seconds = int(os.getenv("SESSION_TTL_SECONDS", "604800"))
        self.session_cookie_secure = os.getenv("SESSION_COOKIE_SECURE", "false").lower() in {
            "1",
            "true",
            "yes",
        }
        self.llm_base_url = os.getenv("LLM_BASE_URL", "https://api.deepseek.com").rstrip("/")
        self.llm_api_key = os.getenv("LLM_API_KEY", "").strip()
        self.llm_chat_model = os.getenv("LLM_CHAT_MODEL", "deepseek-v4-flash")
        self.llm_json_response_format = os.getenv(
            "LLM_JSON_RESPONSE_FORMAT", "true"
        ).lower() in {"1", "true", "yes"}
        self.llm_streaming = os.getenv("LLM_STREAMING", "true").lower() in {
            "1",
            "true",
            "yes",
        }
        self.llm_context_window = int(os.getenv("LLM_CONTEXT_WINDOW", "131072"))
        self.llm_max_output_tokens = int(os.getenv("LLM_MAX_OUTPUT_TOKENS", "4096"))
        self.chat_history_token_budget = int(
            os.getenv("CHAT_HISTORY_TOKEN_BUDGET", str(DEFAULT_CHAT_HISTORY_TOKEN_BUDGET))
        )
        if not 0 <= self.chat_history_token_budget <= self.llm_context_window:
            raise ValueError(
                "CHAT_HISTORY_TOKEN_BUDGET must be between 0 and LLM_CONTEXT_WINDOW"
            )
        self.paper_processing_enabled = os.getenv(
            "PAPER_PROCESSING_ENABLED", "true"
        ).lower() in {"1", "true", "yes"}
        self.paper_processing_timeout_seconds = max(
            30, int(os.getenv("PAPER_PROCESSING_TIMEOUT_SECONDS", "600"))
        )
        self.workspace_build_max_workers = max(
            1,
            min(8, int(os.getenv("WORKSPACE_BUILD_MAX_WORKERS", "8"))),
        )
        categories = os.getenv("ARXIV_DEFAULT_CATEGORIES", "cs.AI,cs.CL,cs.LG")
        self.default_categories = [item.strip() for item in categories.split(",") if item.strip()]

    @property
    def llm_available(self) -> bool:
        return bool(self.llm_api_key)


@lru_cache
def get_settings() -> Settings:
    return Settings()
