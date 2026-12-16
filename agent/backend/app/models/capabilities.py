"""Explicit & single-source provider/model capabilities; unknown models remain text-only."""
from __future__ import annotations

import json
import re

from app.config import model_capabilities_env


def infer_model_capabilities(model_id: str) -> list[str]:
    """Single-source capability inference shared by provider API/UI and runtime vision gating."""
    value = (model_id or "").strip().lower()
    if not value:
        return ["chat", "tools"]
    if any(token in value for token in ("embed", "bge", "nomic")):
        return ["embedding"]
    result = ["chat", "tools"]
    if re.search(r"(^|[-/:])(?:r1|o[134])(?:$|[-:])|reasoning|deepseek-v4", value):
        result.append("reasoning")
    if re.search(
        r"(^|[-/])vl|vision|gpt-4o|gpt-5|gpt-6|claude|gemini|deepseek-v4\.1-flash|hy4-flash|glm-5\.3-flash|qwen3\.8-flash",
        value,
    ):
        result.append("vision")
    return result


def capabilities(model: str, base_url: str | None = "") -> dict[str, bool]:
    raw_catalog, override = model_capabilities_env()
    model_key = (model or "").strip()
    base_key = (base_url or "").strip().rstrip("/")
    vision = "vision" in infer_model_capabilities(model_key)
    try:
        catalog = json.loads(raw_catalog)
        if isinstance(catalog, dict):
            key = f"{base_key}|{model_key}"
            if key in catalog and isinstance(catalog[key], dict) and "vision" in catalog[key]:
                vision = catalog[key]["vision"] is True
            elif model_key in catalog and isinstance(catalog[model_key], dict) and "vision" in catalog[model_key]:
                vision = catalog[model_key]["vision"] is True
    except (ValueError, AttributeError, TypeError):
        pass
    override_val = (override or "").strip()
    if override_val in {"0", "1"}:
        vision = override_val == "1"
    return {"vision": vision}
