"""Explicit provider/model capabilities; unknown models remain text-only."""
from __future__ import annotations

import json
from dataclasses import replace

from app.config import model_capabilities_env, vision_override_env
from app.primitives import same_origin_url


def capabilities(model: str, base_url: str = "") -> dict[str, bool]:
    raw_catalog, override = model_capabilities_env()
    try:
        catalog = json.loads(raw_catalog)
        entry = catalog.get(base_url.rstrip("/") + "|" + model, catalog.get(model, {}))
        vision = isinstance(entry, dict) and entry.get("vision") is True
    except (ValueError, AttributeError, TypeError):
        vision = False
    if override in {"0", "1"}:
        vision = override == "1"
    return {"vision": vision}


def vision_config(main):
    """Independent endpoint is opt-in; direct vision follows main capability policy."""
    model, raw_url, explicit_key = vision_override_env()
    if model:
        vision_url = (raw_url if raw_url is not None else main.base_url).rstrip("/")
        if explicit_key is not None:
            api_key = explicit_key
        else:
            api_key = main.api_key if same_origin_url(main.base_url, vision_url) else ""
        return replace(
            main,
            model=model,
            base_url=vision_url,
            api_key=api_key,
            session=main.session,
            timeout_s=main.timeout_s,
        )
    if capabilities(main.model, main.base_url)["vision"]:
        return main
    return None
