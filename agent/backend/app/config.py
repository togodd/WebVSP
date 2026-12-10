"""Single source of truth for backend runtime configuration and environment variables.

Every application environment variable in `agent/backend/app/` is read and validated here
(standard HTTP proxy variables remain in `app/models/proxy.py`). Accessors read live
from `os.environ` so tests and startup `.env` loading work consistently without stale globals.
"""
from __future__ import annotations

import math
import os
from dataclasses import dataclass
from pathlib import Path

DEFAULT_HOME = Path(__file__).resolve().parents[2] / ".data"
DEFAULT_LLM_BASE_URL = "https://api.deepseek.com"
DEFAULT_LLM_MODEL = "deepseek-flash"
DEFAULT_EMBED_BASE_URL = "http://127.0.0.1:11434"
DEFAULT_EMBED_MODEL = "bge-m3"


@dataclass(frozen=True)
class Settings:
    home: Path

    @property
    def cors_origins(self) -> list[str]:
        default = ",".join(
            f"http://{host}:{port}" for port in (5173, 4173, 8090) for host in ("127.0.0.1", "localhost")
        )
        return [
            origin.strip()
            for origin in os.environ.get("WEBVSP_AGENT_CORS_ORIGINS", default).split(",")
            if origin.strip()
        ]

    @property
    def database_path(self) -> Path:
        return self.home / "agent.db"

    @property
    def artifacts_dir(self) -> Path:
        return self.home / "artifacts"

    @property
    def knowledge_dir(self) -> Path:
        return self.home / "knowledge"

    @property
    def jobs_dir(self) -> Path:
        return self.home / "jobs"

    def project_workspace_dir(self, project_id: str) -> Path:
        safe_id = project_id.strip()
        if not safe_id or "/" in safe_id or "\\" in safe_id or safe_id in {".", ".."} or "\0" in safe_id:
            raise ValueError("Invalid project_id for workspace directory")
        return self.home / "projects" / safe_id / "workspace"

    def ensure(self) -> Settings:
        for path in (self.home, self.artifacts_dir, self.knowledge_dir, self.jobs_dir):
            path.mkdir(parents=True, exist_ok=True)
        return self


def load_env_file(path: Path | None = None) -> None:
    """Load agent/.env into the environment once (never overrides real env vars)."""
    candidate = path or (Path(__file__).resolve().parents[2] / ".env")
    if not candidate.exists():
        return
    for line in candidate.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip())


def load_settings(home: str | Path | None = None) -> Settings:
    """Resolve the data directory: explicit argument, then env, then default."""
    if home is None:
        home = os.environ.get("WEBVSP_AGENT_HOME")
    return Settings(Path(home) if home else DEFAULT_HOME)


def agent_workers() -> int:
    raw = os.environ.get("WEBVSP_AGENT_WORKERS", "4")
    try:
        value = int(raw)
    except ValueError as error:
        raise ValueError("WEBVSP_AGENT_WORKERS must be an integer") from error
    if not 1 <= value <= 8:
        raise ValueError("WEBVSP_AGENT_WORKERS must be within 1..8")
    return value


def fixed_provider_enabled() -> bool:
    return os.environ.get("WEBVSP_AGENT_FIXED_PROVIDER") == "1"


def _int_env(name: str, default: int, *, minimum: int = 1) -> int:
    raw = os.environ.get(name, str(default)).strip()
    try:
        value = int(raw)
    except ValueError as error:
        raise ValueError(f"{name} must be an integer") from error
    if value < minimum:
        raise ValueError(f"{name} must be >= {minimum}")
    return value


def context_tokens() -> int:
    return _int_env("WEBVSP_CONTEXT_TOKENS", 88000, minimum=1000)


def task_prompt_token_limit() -> int:
    return _int_env("WEBVSP_TASK_PROMPT_TOKEN_LIMIT", 8_000_000, minimum=10_000)


def context_keep_messages() -> int:
    return _int_env("WEBVSP_CONTEXT_KEEP", 10, minimum=1)


def context_keep_tokens() -> int:
    default_keep = min(16000, max(4000, context_tokens() // 5))
    return _int_env("WEBVSP_CONTEXT_KEEP_TOKENS", default_keep, minimum=1000)


def context_keep_policy() -> tuple[str, int]:
    """Return ('messages', n) when WEBVSP_CONTEXT_KEEP is explicitly set, else token-bounded tail retention."""
    if os.environ.get("WEBVSP_CONTEXT_KEEP"):
        return ("messages", context_keep_messages())
    return ("tokens", context_keep_tokens())


def trace_audit_enabled() -> bool:
    return os.environ.get("WEBVSP_AGENT_TRACE_AUDIT") == "1"


def auto_memory_disabled() -> bool:
    return os.environ.get("WEBVSP_DISABLE_AUTO_MEMORY") == "1"


def native_worker_config() -> tuple[str, str]:
    url = (os.environ.get("WEBVSP_NATIVE_WORKER_URL") or "").strip().rstrip("/")
    mode = (os.environ.get("WEBVSP_ENGINE_EXECUTOR") or "").strip().lower()
    if mode not in {"browser", "auto", "native"}:
        mode = "auto" if url else "browser"
    return url, mode


def embed_config() -> tuple[str, str, str]:
    base_url = os.environ.get("WEBVSP_EMBED_BASE_URL", DEFAULT_EMBED_BASE_URL)
    model = os.environ.get("WEBVSP_EMBED_MODEL", DEFAULT_EMBED_MODEL)
    provider = os.environ.get("WEBVSP_EMBED_PROVIDER", "ollama")
    return base_url, model, provider


def embed_provider_label(default: str = "configured") -> str:
    return os.environ.get("WEBVSP_EMBED_PROVIDER", default)


def langsmith_tracing_enabled() -> bool:
    value = os.environ.get("LANGSMITH_TRACING", os.environ.get("LANGCHAIN_TRACING_V2", "false"))
    return value.strip().lower() in {"true", "1"}


def agent_variant() -> str:
    return os.environ.get("WEBVSP_AGENT_VARIANT", "platform-v4")


def eval_case_id() -> str:
    return os.environ.get("WEBVSP_EVAL_CASE_ID", "")


def eval_run_id() -> str:
    return os.environ.get("WEBVSP_LANGSMITH_EVAL_RUN_ID", "")


def render_context_keep_images() -> int:
    raw = os.environ.get("WEBVSP_RENDER_CONTEXT_KEEP_IMAGES", "2").strip()
    try:
        return max(0, min(4, int(raw)))
    except ValueError:
        return 2


def vision_max_rounds() -> int:
    raw = os.environ.get("WEBVSP_VISION_MAX_ROUNDS", "6").strip()
    try:
        return max(1, min(10, int(raw)))
    except ValueError:
        return 6


def llm_env_values() -> tuple[str, str, str, str | None]:
    base_url = os.environ.get("WEBVSP_AGENT_LLM_BASE_URL", DEFAULT_LLM_BASE_URL).rstrip("/")
    api_key = os.environ.get("WEBVSP_AGENT_LLM_API_KEY", "")
    model = os.environ.get("WEBVSP_AGENT_LLM_MODEL", DEFAULT_LLM_MODEL)
    session = os.environ.get("WEBVSP_AGENT_LLM_SESSION")
    return base_url, api_key, model, session


def model_capabilities_env() -> tuple[str, str | None]:
    return (
        os.environ.get("WEBVSP_AGENT_MODEL_CAPABILITIES", "{}"),
        os.environ.get("WEBVSP_AGENT_VISION"),
    )


def vision_override_env() -> tuple[str, str | None, str | None]:
    return (
        os.environ.get("WEBVSP_VISION_MODEL", "").strip(),
        os.environ.get("WEBVSP_VISION_BASE_URL"),
        os.environ.get("WEBVSP_VISION_API_KEY"),
    )


def output_token_limit_env() -> tuple[str, str]:
    return (
        os.environ.get("WEBVSP_AGENT_MAX_OUTPUT_TOKENS", "").strip(),
        os.environ.get("WEBVSP_AGENT_OUTPUT_TOKEN_FIELD", "max_completion_tokens").strip(),
    )


def reasoning_effort_env() -> str | None:
    return os.environ.get("WEBVSP_AGENT_REASONING_EFFORT")


def housekeeping_disabled() -> bool:
    return os.environ.get("WEBVSP_DISABLE_HOUSEKEEPING") == "1"


def housekeeping_interval_s() -> float:
    raw = os.environ.get("WEBVSP_HOUSEKEEPING_INTERVAL_S", "21600")
    try:
        val = float(raw)
    except ValueError:
        return 21600.0
    if not math.isfinite(val):
        return 21600.0
    return max(1.0, val)


def context_window_limit() -> int:
    raw = os.environ.get("WEBVSP_CONTEXT_LIMIT", "").strip()
    if raw.isdigit() and int(raw) >= 16_000:
        return int(raw)
    return 128_000


def agent_max_steps() -> int:
    raw = os.environ.get("WEBVSP_AGENT_MAX_STEPS", "40").strip()
    if raw.isdigit() and 1 <= int(raw) <= 200:
        return int(raw)
    return 40
