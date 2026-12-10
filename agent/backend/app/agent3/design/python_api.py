"""Read the shipped browser Python surface without importing or running it."""
from __future__ import annotations

import ast
from functools import lru_cache
from pathlib import Path

from app.agent3.tools import ToolError


def _public_functions(module: ast.Module):
    return {
        node.name: node for node in module.body
        if isinstance(node, ast.FunctionDef) and not node.name.startswith("_")
    }


@lru_cache(maxsize=1)
def _catalogue():
    here = Path(__file__).resolve()
    paths = [here.with_name("python_surface")]
    if len(here.parents) > 5:
        paths.append(here.parents[5] / "web/frontend/src/python/python")
    root = next((path for path in paths if path.is_dir()), None)
    if root is None:
        raise ToolError("The browser Python API sources are unavailable.", code="ACTION_UNAVAILABLE")

    def parse(name):
        return ast.parse((root / (name + ".py")).read_text(encoding="utf-8"))

    def describe(node, exported):
        raw_doc = ast.get_docstring(node) or ""
        cleaned = " ".join(line.strip() for line in raw_doc.splitlines() if line.strip())
        return {
            "name": exported,
            "signature": f"{exported}({ast.unparse(node.args)})",
            "description": cleaned[:4000],
        }

    def resolve_module(stem: str, raw_modules: dict[str, ast.Module], cache: dict[str, dict[str, ast.FunctionDef]], visiting: set[str]) -> dict[str, ast.FunctionDef]:
        if stem in cache:
            return cache[stem]
        if stem in visiting or stem not in raw_modules:
            return {}
        visiting.add(stem)
        tree = raw_modules[stem]
        exported = _public_functions(tree)
        for node in tree.body:
            if isinstance(node, ast.ImportFrom) and node.module in raw_modules:
                sub = resolve_module(node.module, raw_modules, cache, visiting)
                for item in node.names:
                    name = item.asname or item.name
                    if not name.startswith("_") and item.name in sub:
                        exported[name] = sub[item.name]
            elif isinstance(node, ast.Assign) and isinstance(node.value, ast.Name) and node.value.id in exported:
                for target in node.targets:
                    if isinstance(target, ast.Name) and not target.id.startswith("_"):
                        exported[target.id] = exported[node.value.id]
        visiting.remove(stem)
        cache[stem] = exported
        return exported

    raw_modules = {"vspkit": parse("vspkit")}
    for path in sorted(root.glob("vspkit_*.py")):
        raw_modules[path.stem] = ast.parse(path.read_text(encoding="utf-8"))
    helpers = resolve_module("vspkit", raw_modules, {}, set())
    native = {}
    table = parse("live_api_table")
    for node in table.body:
        if isinstance(node, ast.Assign) and any(isinstance(target, ast.Name) and target.id == "FUNCTIONS" for target in node.targets):
            native.update((name, {"name": name}) for name in ast.literal_eval(node.value))
    # Handwritten overloads and compatibility functions share the same import name.
    native.update((name, describe(node, name)) for name, node in _public_functions(parse("openvsp_live")).items())
    return {"vspkit": {name: describe(node, name) for name, node in helpers.items()}, "openvsp": native}


_TIER0_GROUPS: tuple[tuple[str, tuple[str, ...]], ...] = (
    (
        "Bodies & Wings",
        ("batch", "add_fuselage", "add_loft_body", "add_wing", "add_wing_panels", "add_multi_wing", "set_airfoil"),
    ),
    (
        "Empennage & Propulsion",
        ("add_tail_assembly", "add_prop_unit", "add_pod", "add_prop", "add_flow_duct"),
    ),
    (
        "Packaging, Kinematics & Controls",
        ("add_packaging_bay", "add_hinge", "add_control_surface", "add_var_preset", "apply_var_preset", "geometry_set"),
    ),
    (
        "Component Reuse & Airfoils",
        ("insert_component", "get_airfoil_preset", "apply_airfoil_preset", "insert_vsp3_component"),
    ),
    (
        "Mass, Finalize & Audit",
        ("set_mass_props", "finalize_aircraft", "configure_vspaero", "audit_geometry", "model_summary"),
    ),
)

_TIER0_HELPERS: tuple[str, ...] = tuple(name for _, names in _TIER0_GROUPS for name in names)


@lru_cache(maxsize=1)
def tier0_vspkit_card() -> str:
    """Auto-generated static SSOT vspkit core API card for Turn-1 component composition."""
    try:
        vspkit_cat = _catalogue()["vspkit"]
    except Exception:
        return ""
    lines = [
        "<vspkit_core_api>",
        "Auto-generated SSOT signatures (import openvsp as vsp, vspkit as vk). "
        "Do NOT call python_api one function per turn; call vsp_inspect(action='python_api', module='vspkit', query='') ONCE for all helpers:",
    ]
    for group_label, names in _TIER0_GROUPS:
        lines.append(f"[{group_label}]")
        for name in names:
            entry = vspkit_cat.get(name)
            if not entry:
                continue
            lines.append(f"- vk.{entry['signature']}")
    lines.extend([
        "Invariants: vk.add_* returns dict (use ['geom_id']; pure geom dicts auto-unwrap in vsp.*); "
        "add_wing_panels/add_multi_wing panels use 'semi_span' (recommended for sym='xz') or 'span' (FULL-SPAN), plus sweep_le_deg/dihedral_deg/twist_deg; "
        "add_prop_unit puts mass on nacelle (NEVER PointMass on PROP — avoids 5x jump) and returns hinge_parm_id for ONE unified vk.add_var_preset('FlightMode', ...); "
        "NEVER call vsp.ExecAnalysis('MassProp') in scripts (hides geoms) — call vk.finalize_aircraft(...) at script end to wire External_OML/Lifting/Packaging sets, native MAC, stored mass/CG, VSPAERO, and SI units; "
        "SYM_XZ=2 (left-right), NEVER Sym_Planar_Flag=1; loft endpoints never set skinning.continuity>0; "
        "patch scripts via vsp_python(script_ref=..., edits=[...]) (auto-replays on original base snapshot).",
        "</vspkit_core_api>",
    ])
    return "\n".join(lines)


@lru_cache(maxsize=1)
def all_vspkit_signatures() -> dict[str, str]:
    """Compact {name: signature} map for every exported vspkit helper."""
    try:
        vspkit_cat = _catalogue()["vspkit"]
    except Exception:
        return {}
    return {name: entry["signature"] for name, entry in sorted(vspkit_cat.items()) if entry.get("signature")}


def inspect_python_api(args):
    catalogue = _catalogue()[args["module"]]
    def _strip_prefix(token: str) -> str:
        t = token.strip().casefold()
        for pfx in ("vk.", "vsp."):
            if t.startswith(pfx):
                t = t[len(pfx):]
        return t

    raw = args.get("query", "").strip()
    parts = [_strip_prefix(p) for p in raw.split(",") if p.strip()]
    if len(parts) > 1:
        seen = set()
        names = []
        for part in parts:
            matches = sorted(
                (name for name in catalogue if part in name.casefold()),
                key=lambda name: (name.casefold() != part, not name.casefold().startswith(part), name),
            )
            for name in matches[:4]:
                if name not in seen:
                    seen.add(name)
                    names.append(name)
    else:
        single = parts[0] if parts else ""
        names = sorted(
            (name for name in catalogue if single in name.casefold()),
            key=lambda name: (name.casefold() != single, not name.casefold().startswith(single), name),
        )
        if not names and single:
            tokens = [_strip_prefix(tok) for tok in single.replace(",", " ").split() if len(tok) >= 2]
            tokens = [tok for tok in tokens if len(tok) >= 2]
            if tokens:
                scored = []
                for name, entry in catalogue.items():
                    hay = f"{name} {entry.get('description', '')}".casefold()
                    hits = sum(1 for tok in tokens if tok in hay)
                    if hits:
                        scored.append((-hits, not any(name.casefold().startswith(tok) for tok in tokens), name))
                names = [name for _, _, name in sorted(scored)]
    limit = 128 if args["module"] == "vspkit" else 32
    result = {"module": args["module"], "matches": [catalogue[name] for name in names[:limit]], "total": len(names)}
    if names and args["module"] == "vspkit" and raw and len(parts) == 1:
        result["tip"] = (
            "Tip: pass comma-separated names (e.g. query='add_loft_body,add_flow_duct') or query='' "
            "to inspect all vspkit helpers in ONE call instead of one function per turn."
        )
    if not names and args["module"] == "vspkit":
        result["available_names"] = sorted(catalogue)
        result["hint"] = (
            "No vspkit helper matched this query. Do not retry synonyms; "
            "run native analyses (comp_mass, parasite_drag, vspaero_sweep, wave_drag) via vsp_analyze."
        )
    return result
