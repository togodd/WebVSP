"""Backend helpers for the component library and its bundled Python SSOT.

This module intentionally imports only low-level API dependencies. The browser Python
catalog is data-only and is loaded by file location without importing the native VSP
runtime or mutating the process-wide module search path.
"""
from __future__ import annotations

import ast
import hashlib
import json
import os
import re
import sys
import tempfile
import threading
from datetime import UTC, datetime
from functools import lru_cache
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from app.api.deps import MAX_KNOWLEDGE_BYTES

COMPONENT_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
PROJECT_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,127}$")
AIRFOIL_NAME_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.-]{0,119}$")
_COMPONENT_LOCK = threading.RLock()


def _resolve_ssot_dir() -> Path:
    here = Path(__file__).resolve()
    candidates = [here.parents[1] / "agent3" / "design" / "python_surface"]
    if len(here.parents) > 4:
        candidates.append(here.parents[4] / "web/frontend/src/python/python")
    for path in candidates:
        if (path / "vspkit_catalog.py").is_file():
            return path
    return candidates[0]


REFERENCE_AIRCRAFT: list[dict[str, Any]] = [
    {
        "id": "ref_b777_9x",
        "name": {"zh": "波音 777-9X 宽体客机", "en": "Boeing 777-9X Widebody"},
        "configuration": "Twin-engine widebody",
        "span_m": 71.8,
        "length_m": 76.7,
        "parts": 15,
        "source": "Public reference model; verify source terms before redistribution",
        "license": "Public reference model; verify source terms before redistribution",
        "license_url": "https://github.com/OpenVSP/OpenVSP",
    },
    {
        "id": "ref_twin_prop_52",
        "name": {"zh": "双发通航 52 部件关联模型", "en": "Twin-Prop Commuter · 52 Parts"},
        "configuration": "Linked parametric commuter",
        "span_m": 17.2,
        "length_m": 14.2,
        "parts": 52,
        "source": "OpenVSP example/reference",
        "license": "OpenVSP example/reference",
        "license_url": "https://github.com/OpenVSP/OpenVSP",
    },
    {
        "id": "ref_ecrm_evtol",
        "name": {"zh": "NASA/Uber eCRM-002 eVTOL", "en": "NASA/Uber eCRM-002 eVTOL"},
        "configuration": "Lift + cruise eVTOL",
        "span_m": 8.6,
        "length_m": 6.2,
        "parts": 24,
        "source": "NASA public reference",
        "license": "NASA public reference",
        "license_url": "https://www.nasa.gov/",
    },
]


def _load_ssot(module_name: str) -> Any:
    """Execute only the SSOT's declarative data and its small query functions.

    The browser catalog module also defines native geometry builders. Importing that
    whole module would require openvsp, so this loader resolves the dependency closure
    of the public data/query symbols and excludes native and vspkit imports entirely.
    The catalog values and query behavior still come directly from the Python SSOT.
    """
    path = _resolve_ssot_dir() / f"{module_name}.py"
    if not path.is_file() or path.is_symlink():
        raise RuntimeError(f"Component library SSOT is unavailable: {path}")
    source = path.read_text(encoding="utf-8")
    tree = ast.parse(source, filename=str(path))
    public_names = (
        ("COMPONENT_CATALOG", "list_components", "get_component")
        if module_name == "vspkit_catalog"
        else ("AIRFOIL_PRESETS", "list_airfoil_presets", "get_airfoil_preset")
    )
    definitions: dict[str, ast.stmt] = {}
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            definitions[node.name] = node
        elif isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name):
                    definitions[target.id] = node
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and node.value is not None:
            definitions[node.target.id] = node
    selected: dict[str, ast.stmt] = {}
    pending = list(public_names)
    while pending:
        name = pending.pop()
        if name in selected:
            continue
        node = definitions.get(name)
        if node is None:
            raise RuntimeError(f"Component library SSOT is missing {name}")
        selected[name] = node
        pending.extend(
            child.id for child in ast.walk(node)
            if isinstance(child, ast.Name) and isinstance(child.ctx, ast.Load) and child.id in definitions
        )
    # Keep only standard-library imports (e.g. copy.deepcopy in the airfoil SSOT).
    # Never import openvsp, vspkit_* or mutate sys.path in the backend process.
    safe_imports = []
    for node in tree.body:
        roots: list[str] = []
        if isinstance(node, ast.Import):
            roots = [alias.name.split(".")[0] for alias in node.names]
        elif isinstance(node, ast.ImportFrom) and node.module:
            roots = [node.module.split(".")[0]]
        if roots and all(root == "__future__" or root in sys.stdlib_module_names for root in roots):
            safe_imports.append(node)
    namespace: dict[str, Any] = {"__name__": f"_webvsp_backend_{module_name}", "__file__": str(path)}
    executable = ast.Module(
        body=[*safe_imports, *(node for name, node in definitions.items() if name in selected)],
        type_ignores=[],
    )
    ast.fix_missing_locations(executable)
    exec(compile(executable, str(path), "exec"), namespace)
    return SimpleNamespace(**namespace)


@lru_cache(maxsize=1)
def _catalog_module() -> Any:
    module = _load_ssot("vspkit_catalog")
    for symbol in ("COMPONENT_CATALOG", "list_components", "get_component"):
        if not hasattr(module, symbol):
            raise RuntimeError(f"vspkit_catalog is missing {symbol}")
    return module


@lru_cache(maxsize=1)
def _airfoil_module() -> Any:
    module = _load_ssot("vspkit_airfoil_presets")
    for symbol in ("AIRFOIL_PRESETS", "list_airfoil_presets", "get_airfoil_preset"):
        if not hasattr(module, symbol):
            raise RuntimeError(f"vspkit_airfoil_presets is missing {symbol}")
    return module


def catalog() -> dict[str, Any]:
    module = _catalog_module()
    components = list(module.COMPONENT_CATALOG)
    if len(components) != 24:
        raise RuntimeError("Component catalog SSOT must contain 24 records")
    regimes: set[str] = set()
    for item in components:
        raw_regime = item.get("regime")
        if isinstance(raw_regime, (list, tuple)):
            regimes.update(str(r) for r in raw_regime if r)
        elif raw_regime:
            regimes.add(str(raw_regime))
    return {
        "components": components,
        "airfoil_presets": _compact_airfoils(),
        "reference_aircraft": REFERENCE_AIRCRAFT,
        "domains": sorted({str(item.get("domain")) for item in components if item.get("domain")}),
        "regimes": sorted(regimes),
    }


def filter_components(domain: str | None, regime: str | None, query: str | None) -> list[dict[str, Any]]:
    return _catalog_module().list_components(domain=domain, regime=regime, query=query)


def get_component(component_id: str) -> dict[str, Any]:
    return _catalog_module().get_component(component_id)


def _compact_airfoils() -> list[dict[str, Any]]:
    return [
        {key: value for key, value in dict(item).items() if key != "preview_xy"}
        for item in _airfoil_module().list_airfoil_presets()
    ]


def _uiuc_database() -> Path | None:
    try:
        import aerosandbox
    except ImportError:
        return None
    root = Path(aerosandbox.__file__).resolve().parent / "geometry" / "airfoil" / "airfoil_database"
    if root.is_dir() and not root.is_symlink():
        return root
    return None


@lru_cache(maxsize=1)
def _uiuc_names() -> dict[str, str]:
    root = _uiuc_database()
    if root is None:
        return {}
    return {
        path.stem.casefold(): path.stem
        for path in sorted(root.glob("*.dat"))
        if path.is_file() and not path.is_symlink() and AIRFOIL_NAME_RE.fullmatch(path.stem)
    }


def _resolve_uiuc(name: str) -> Path | None:
    if not AIRFOIL_NAME_RE.fullmatch(name) or ".." in name:
        return None
    canonical = _uiuc_names().get(name.casefold())
    if canonical is None:
        return None
    root = _uiuc_database()
    if root is None:
        return None
    path = root / f"{canonical}.dat"
    if path.is_symlink() or path.resolve().parent != root.resolve() or not path.is_file():
        return None
    return path


def list_airfoils(query: str | None, category: str | None, limit: int | None = None) -> list[dict[str, Any]]:
    needle = (query or "").strip().casefold()
    builtin = _airfoil_module().list_airfoil_presets(category=category)
    results = []
    seen: set[str] = set()
    for item in builtin:
        name = str(item.get("name", ""))
        searchable = " ".join(str(item.get(key, "")) for key in ("id", "name", "display_name", "category", "description"))
        if needle and needle not in searchable.casefold():
            continue
        row = {key: value for key, value in dict(item).items() if key != "preview_xy"}
        row["source"] = "builtin"
        results.append(row)
        seen.add(name.casefold())
        if item.get("id"):
            seen.add(str(item["id"]).casefold())
    if not needle and not category:
        cap = 36 if limit is None else max(1, int(limit))
        return results[:cap]
    eff_limit = 30 if limit is None else max(1, int(limit))
    if not category:
        for folded, name in sorted(_uiuc_names().items()):
            if folded in seen or (needle and needle not in name.casefold()):
                continue
            results.append({"name": name, "category": "uiuc_database", "source": "uiuc_database"})
            if len(results) >= eff_limit:
                break
    return results[:eff_limit]


def get_builtin_airfoil(name: str) -> dict[str, Any] | None:
    try:
        preset = _airfoil_module().get_airfoil_preset(name)
    except (KeyError, ValueError):
        return None
    if not isinstance(preset, dict):
        return None
    return dict(preset)


@lru_cache(maxsize=128)
def fit_uiuc_airfoil(name: str) -> dict[str, Any]:
    """Fit a bounded local UIUC .dat file to an eight-weight Kulfan representation."""
    path = _resolve_uiuc(name)
    if path is None:
        raise KeyError(name)
    if path.stat().st_size > MAX_KNOWLEDGE_BYTES:
        raise ValueError("UIUC airfoil file is too large")
    import aerosandbox as asb
    import numpy as np

    airfoil = asb.Airfoil(name=path.stem, coordinates=str(path))
    if airfoil.coordinates is None or len(airfoil.coordinates) < 5:
        raise ValueError("UIUC airfoil has insufficient coordinates")
    kulfan = airfoil.to_kulfan_airfoil(n_weights_per_side=8)
    parameters = kulfan.kulfan_parameters
    # 20 upper + 21 lower points: exactly 41 samples from trailing edge to trailing edge.
    cosine_spacing = (1.0 - np.cos(np.linspace(0.0, np.pi, 21))) / 2.0
    x_upper = cosine_spacing[::-1][:-1]
    x_lower = cosine_spacing
    preview = np.concatenate((kulfan.upper_coordinates(x_upper), kulfan.lower_coordinates(x_lower)))
    if preview.shape != (41, 2) or not np.all(np.isfinite(preview)):
        raise ValueError("Kulfan fit produced invalid coordinates")
    weights_upper = [round(float(value), 8) for value in np.asarray(parameters["upper_weights"]).ravel()]
    weights_lower = [round(float(value), 8) for value in np.asarray(parameters["lower_weights"]).ravel()]
    if len(weights_upper) != 8 or len(weights_lower) != 8:
        raise ValueError("Kulfan fit must produce eight weights per side")
    te = round(float(np.asarray(parameters["TE_thickness"]).ravel()[0]), 8)
    leading = round(float(np.asarray(parameters["leading_edge_weight"]).ravel()[0]), 8)
    kulfan = {
        "upper_weights": weights_upper,
        "lower_weights": weights_lower,
        "TE_thickness": te,
        "leading_edge_weight": leading,
    }
    return {
        "name": path.stem,
        "source": "uiuc_database",
        "kulfan": dict(kulfan),
        "kulfan_parameters": kulfan,
        "upper_weights": weights_upper,
        "lower_weights": weights_lower,
        "TE_thickness": te,
        "leading_edge_weight": leading,
        "preview_xy": preview.round(8).tolist(),
    }


def airfoil_2d_summary(name: str, coordinates: list[list[float]]) -> dict[str, Any]:
    """Optional NeuralFoil analysis; unavailable model/runtime failures are non-fatal."""
    try:
        from app.engineering.airfoil_2d import analyze_airfoil_2d

        result = analyze_airfoil_2d({"name": name, "coordinates": coordinates})
        return {key: result.get(key) for key in ("status", "method", "condition", "summary", "warnings", "fidelity")}
    except Exception as exc:
        return {"status": "unavailable", "error": str(exc)[:500]}


def validate_component_id(value: str) -> str:
    if not COMPONENT_ID_RE.fullmatch(value):
        raise ValueError("Invalid component_id; use lowercase letters, digits, '_' or '-' (max 64)")
    return value


def validate_project_id(value: str | None) -> str | None:
    if value is None:
        return None
    if not PROJECT_ID_RE.fullmatch(value):
        raise ValueError("Invalid project_id")
    return value


def _component_file_url(scope: str, component_id: str, project_id: str | None) -> str:
    base = f"/api/components/user/{scope}/{component_id}/file"
    return f"{base}?project_id={project_id}" if scope == "project" and project_id else base


def component_root(home: Path, scope: str, project_id: str | None, *, create: bool = True) -> Path | None:
    validate_project_id(project_id)
    if scope == "global":
        root = home / "components"
    elif scope == "project":
        if project_id is None:
            raise ValueError("project_id is required for project scope")
        root = home / "projects" / project_id / "components"
    else:
        raise ValueError("scope must be 'global' or 'project'")
    # Walk from the configured home so no parent or component root may be a symlink.
    current = home
    if current.is_symlink():
        raise ValueError("Component storage home must not be a symlink")
    if create:
        current.mkdir(parents=True, exist_ok=True)
    elif not current.is_dir():
        return None
    cursor = current.resolve()
    for part in root.relative_to(home).parts:
        candidate = cursor / part
        if candidate.is_symlink():
            raise ValueError("Component storage paths must not be symlinks")
        if create:
            candidate.mkdir(exist_ok=True)
        elif not candidate.is_dir():
            return None
        resolved = candidate.resolve()
        if resolved.parent != cursor:
            raise ValueError("Component storage path escapes its root")
        cursor = resolved
    return cursor


def component_paths(
    home: Path, scope: str, component_id: str, project_id: str | None, *, create: bool = True
) -> tuple[Path, Path] | None:
    validate_component_id(component_id)
    root = component_root(home, scope, project_id, create=create)
    if root is None:
        return None
    data = root / f"{component_id}.vsp3"
    meta = root / f"{component_id}.meta.json"
    for path in (data, meta):
        if path.is_symlink() or path.resolve().parent != root:
            raise ValueError("Component path is not a regular file inside its storage root")
    return data, meta


def list_user_components(home: Path, project_id: str | None) -> list[dict[str, Any]]:
    validate_project_id(project_id)
    roots: list[tuple[str, Path]] = []
    if project_id:
        p_root = component_root(home, "project", project_id, create=False)
        if p_root is not None:
            roots.append(("project", p_root))
    g_root = component_root(home, "global", None, create=False)
    if g_root is not None:
        roots.append(("global", g_root))
    records = []
    for scope, root in roots:
        for path in sorted(root.glob("*.meta.json")):
            if path.is_symlink() or path.resolve().parent != root:
                continue
            try:
                record = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if not isinstance(record, dict):
                continue
            data = path.with_name(path.name.removesuffix(".meta.json") + ".vsp3")
            if data.is_symlink() or not data.is_file():
                continue
            cid = str(record.get("component_id") or "")
            record.setdefault("scope", scope)
            record.setdefault("project_id", project_id if scope == "project" else None)
            record["file_url"] = _component_file_url(scope, cid, record.get("project_id"))
            records.append(record)
    return sorted(records, key=lambda item: str(item.get("updated_at", "")), reverse=True)


def save_user_component(
    home: Path, *, scope: str, project_id: str | None, component_id: str, name: str,
    domain: str, description: str, tags: list[str], geom_count: int | None,
    source_geom_name: str | None, params: Any, data: bytes,
) -> dict[str, Any]:
    validate_component_id(component_id)
    paths = component_paths(home, scope, component_id, project_id, create=True)
    assert paths is not None
    path, meta_path = paths
    previous: dict[str, Any] = {}
    if meta_path.is_file():
        try:
            loaded = json.loads(meta_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                previous = loaded
        except (OSError, ValueError):
            previous = {}
    now = datetime.now(UTC).isoformat()
    effective_project = project_id if scope == "project" else None
    record = {
        "component_id": component_id,
        "id": component_id,
        "name": name,
        "scope": scope,
        "project_id": effective_project,
        "domain": domain,
        "description": description,
        "tags": tags,
        "geom_count": geom_count,
        "source_geom_name": source_geom_name,
        "params": params,
        "file_name": f"{component_id}.vsp3",
        "size_bytes": len(data),
        "sha256": hashlib.sha256(data).hexdigest(),
        "created_at": previous.get("created_at", now),
        "updated_at": now,
        "file_url": _component_file_url(scope, component_id, effective_project),
    }
    with _COMPONENT_LOCK:
        _atomic_write(path, data)
        _atomic_write(meta_path, json.dumps(record, ensure_ascii=False, allow_nan=False, indent=2).encode("utf-8"))
    return record


def _atomic_write(path: Path, data: bytes) -> None:
    fd, temporary = tempfile.mkstemp(prefix=".webvsp_component_", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def read_user_component(home: Path, scope: str, component_id: str, project_id: str | None) -> Path:
    paths = component_paths(home, scope, component_id, project_id, create=False)
    if paths is None:
        raise FileNotFoundError(component_id)
    path, _ = paths
    if not path.is_file():
        raise FileNotFoundError(component_id)
    return path


def delete_user_component(home: Path, scope: str, component_id: str, project_id: str | None) -> None:
    paths = component_paths(home, scope, component_id, project_id, create=False)
    if paths is None:
        raise FileNotFoundError(component_id)
    path, meta_path = paths
    with _COMPONENT_LOCK:
        if not path.is_file() and not meta_path.is_file():
            raise FileNotFoundError(component_id)
        for target in (path, meta_path):
            if target.is_file():
                target.unlink()
