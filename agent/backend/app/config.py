"""Local configuration: where the agent keeps its state.

Everything is local by design (Phase 0): one SQLite file for the domain state,
one directory for artifacts, one for the knowledge index. The paths come from
the environment so tests and the app never share a directory by accident.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

DEFAULT_HOME = Path(__file__).resolve().parents[2] / ".data"


@dataclass(frozen=True)
class Settings:
    home: Path

    @property
    def cors_origins(self) -> list[str]:
        default = ",".join(f"http://{host}:{port}" for port in (5173, 4173, 8090)
                           for host in ("127.0.0.1", "localhost"))
        return [origin.strip() for origin in os.environ.get(
            "WEBVSP_AGENT_CORS_ORIGINS", default).split(",") if origin.strip()]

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

    def ensure(self) -> "Settings":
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
