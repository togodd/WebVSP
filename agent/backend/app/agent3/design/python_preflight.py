"""Fast (<3 ms) multi-error static AST preflight for vsp_python scripts."""
from __future__ import annotations

import ast
import difflib
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

# Native SWIG symbols present on Linux C++ openvsp that may not appear in the browser
# generated live_api_table/enum_table pair.
_NATIVE_OPENVSP_EXTRAS = frozenset({
    "BoolVector",
    "DoubleVec",
    "DoubleVecVec",
    "DoubleVector",
    "ErrorCode",
    "ErrorMgr",
    "ErrorMgrSingleton",
    "ErrorObj",
    "FindGeomClones",
    "GetVSPExePath",
    "GetVSPVersion",
    "IntVec",
    "IntVecVec",
    "IntVector",
    "Matrix4d",
    "Matrix4dVec",
    "MirrorDuplicateGeoms",
    "MirrorMoveGeoms",
    "MirrorRotateGeoms",
    "SetVSPAEROPath",
    "StringVec",
    "StringVecVec",
    "StringVector",
    "VSPCheckSetup",
    "VSPRenew",
    "Vec2dVec",
    "Vec3dVec",
    "Vec3dVecVec",
    "vec2d",
    "vec3d",
})

_OPENVSP_TARGETED_HINTS: dict[str, str] = {
    "GetGeom": (
        "vsp.GetGeom does not exist in OpenVSP. Use vsp.SetParmVal(geom_id, name, group, val) "
        "directly or vk.geometry_readback(geom_id) / vsp.FindGeomsWithName(name)."
    ),
    "SetBasisUnits": (
        "vsp.SetBasisUnits does not exist in OpenVSP 3.55.0. Remove it and enter geometry/mass "
        "directly in your declared units (default meters/kg)."
    ),
    "SetVSPAERODefaults": (
        "vsp.SetVSPAERODefaults does not exist in OpenVSP 3.55.0. Use vk.configure_vspaero(...) "
        "or vsp.SetAnalysisInputDefaults('VSPAEROComputeGeometry')."
    ),
}

_PANEL_KEY_HINTS: dict[str, str] = {
    "sweep": "sweep_le_deg",
    "dihedral": "dihedral_deg",
    "twist": "twist_deg",
}

_CHEVRON_KEY_HINTS: dict[str, str] = {
    "peak": "amplitude (or peak_radius)",
    "valley": "amplitude (or valley_radius)",
}

_MAX_ERRORS = 12


@dataclass(frozen=True)
class _FnSpec:
    name: str
    signature: str
    kw_names: frozenset[str]
    has_kwargs: bool


@dataclass(frozen=True)
class _SurfaceIndex:
    vspkit_fns: dict[str, _FnSpec]
    vspkit_symbols: frozenset[str]
    openvsp_symbols: frozenset[str]
    wing_panel_keys: frozenset[str]
    fuselage_section_keys: frozenset[str]
    loft_section_keys: frozenset[str]
    chevron_keys: frozenset[str]
    vspaero_settings: frozenset[str]
    vspaero_normalized: frozenset[str]


def _surface_root() -> Path | None:
    here = Path(__file__).resolve()
    candidates = [here.with_name("python_surface")]
    if len(here.parents) > 5:
        candidates.append(here.parents[5] / "web/frontend/src/python/python")
    return next((p for p in candidates if p.is_dir()), None)


def _extract_frozenset_constant(tree: ast.Module, const_name: str) -> frozenset[str]:
    for node in tree.body:
        if not isinstance(node, ast.Assign):
            continue
        if not any(isinstance(t, ast.Name) and t.id == const_name for t in node.targets):
            continue
        val = node.value
        if (
            isinstance(val, ast.Call)
            and isinstance(val.func, ast.Name)
            and val.func.id in {"frozenset", "set"}
            and len(val.args) == 1
        ):
            val = val.args[0]
        try:
            literal = ast.literal_eval(val)
        except Exception:
            return frozenset()
        if isinstance(literal, (set, frozenset, list, tuple)):
            return frozenset(str(item) for item in literal)
    return frozenset()


def _fn_spec(node: ast.FunctionDef, exported_name: str) -> _FnSpec:
    kw_names = frozenset(arg.arg for arg in (*node.args.args, *node.args.kwonlyargs))
    return _FnSpec(
        name=exported_name,
        signature=f"{exported_name}({ast.unparse(node.args)})",
        kw_names=kw_names,
        has_kwargs=node.args.kwarg is not None,
    )


@lru_cache(maxsize=1)
def _load_surface_index() -> _SurfaceIndex | None:
    root = _surface_root()
    if root is None:
        return None

    def parse(filename: str) -> ast.Module | None:
        path = root / filename
        if not path.is_file():
            return None
        return ast.parse(path.read_text(encoding="utf-8"))

    raw_modules: dict[str, ast.Module] = {}
    vspkit_tree = parse("vspkit.py")
    if vspkit_tree is None:
        return None
    raw_modules["vspkit"] = vspkit_tree
    for path in sorted(root.glob("vspkit_*.py")):
        raw_modules[path.stem] = ast.parse(path.read_text(encoding="utf-8"))

    def resolve_module(
        stem: str,
        cache: dict[str, tuple[dict[str, ast.FunctionDef], set[str]]],
        visiting: set[str],
    ) -> tuple[dict[str, ast.FunctionDef], set[str]]:
        if stem in cache:
            return cache[stem]
        if stem in visiting or stem not in raw_modules:
            return {}, set()
        visiting.add(stem)
        tree = raw_modules[stem]
        exported: dict[str, ast.FunctionDef] = {
            node.name: node
            for node in tree.body
            if isinstance(node, ast.FunctionDef) and not node.name.startswith("_")
        }
        symbols: set[str] = set(exported)
        for node in tree.body:
            if isinstance(node, ast.ClassDef) and not node.name.startswith("_"):
                symbols.add(node.name)
            elif isinstance(node, ast.ImportFrom) and node.module in raw_modules:
                sub_fns, sub_syms = resolve_module(node.module, cache, visiting)
                for item in node.names:
                    alias = item.asname or item.name
                    if not alias.startswith("_"):
                        if item.name in sub_fns:
                            exported[alias] = sub_fns[item.name]
                            symbols.add(alias)
                        elif item.name in sub_syms or item.asname:
                            # Covers classes (e.g. AirfoilCoordinates) and re-exported module aliases (e.g. _openvsp as vsp)
                            symbols.add(alias)
            elif isinstance(node, ast.Assign):
                if isinstance(node.value, ast.Name) and node.value.id in exported:
                    for target in node.targets:
                        if isinstance(target, ast.Name) and not target.id.startswith("_"):
                            exported[target.id] = exported[node.value.id]
                            symbols.add(target.id)
                else:
                    for target in node.targets:
                        if isinstance(target, ast.Name) and not target.id.startswith("_"):
                            symbols.add(target.id)
        visiting.remove(stem)
        cache[stem] = (exported, symbols)
        return exported, symbols

    helpers, vk_symbols = resolve_module("vspkit", {}, set())
    vspkit_fns = {name: _fn_spec(node, name) for name, node in helpers.items()}

    vsp_syms: set[str] = set(_NATIVE_OPENVSP_EXTRAS)
    live_table = parse("live_api_table.py")
    if live_table is not None:
        for node in live_table.body:
            if isinstance(node, ast.Assign) and any(
                isinstance(t, ast.Name) and t.id == "FUNCTIONS" for t in node.targets
            ):
                try:
                    vsp_syms.update(ast.literal_eval(node.value))
                except Exception:
                    pass

    enum_table = parse("enum_table.py")
    if enum_table is not None:
        for node in enum_table.body:
            if isinstance(node, ast.Assign) and any(
                isinstance(t, ast.Name) and t.id == "ENUMS" for t in node.targets
            ):
                try:
                    enums = ast.literal_eval(node.value)
                    if isinstance(enums, dict):
                        vsp_syms.update(str(k) for k in enums)
                except Exception:
                    pass

    openvsp_live = parse("openvsp_live.py")
    if openvsp_live is not None:
        for node in openvsp_live.body:
            if isinstance(node, (ast.FunctionDef, ast.ClassDef)) and not node.name.startswith("_"):
                vsp_syms.add(node.name)
            elif isinstance(node, ast.Assign):
                for target in node.targets:
                    if isinstance(target, ast.Name) and not target.id.startswith("_"):
                        vsp_syms.add(target.id)
            elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
                if not node.target.id.startswith("_"):
                    vsp_syms.add(node.target.id)

    geom_tree = raw_modules.get("vspkit_geometry")
    comp_tree = raw_modules.get("vspkit_components")
    wing_panel_keys = (
        _extract_frozenset_constant(geom_tree, "_WING_PANEL_ALLOWED_KEYS")
        if geom_tree is not None
        else frozenset()
    )
    fuselage_section_keys = (
        _extract_frozenset_constant(geom_tree, "_FUSELAGE_SECTION_ALLOWED_KEYS")
        if geom_tree is not None
        else frozenset()
    )
    loft_section_keys = (
        _extract_frozenset_constant(comp_tree, "_LOFT_SECTION_ALLOWED_KEYS")
        if comp_tree is not None
        else frozenset()
    )
    chevron_keys = (
        _extract_frozenset_constant(comp_tree, "_CHEVRON_ALLOWED_KEYS")
        if comp_tree is not None
        else frozenset()
    )
    aero_tree = raw_modules.get("vspkit_aero")
    vspaero_settings: set[str] = set()
    vspaero_norm: set[str] = set()
    if aero_tree is not None:
        for node in aero_tree.body:
            if not isinstance(node, ast.Assign):
                continue
            for target in node.targets:
                if not isinstance(target, ast.Name):
                    continue
                if target.id == "_VSPAERO_SETTINGS":
                    try:
                        vals = ast.literal_eval(node.value)
                        if isinstance(vals, (tuple, list, set)):
                            for v in vals:
                                s = str(v)
                                vspaero_settings.add(s)
                                vspaero_norm.add("".join(ch for ch in s.lower() if ch.isalnum()))
                    except Exception:
                        pass
                elif target.id == "_VSPAERO_ALIASES":
                    try:
                        vals = ast.literal_eval(node.value)
                        if isinstance(vals, dict):
                            for k in vals:
                                vspaero_norm.add(str(k).lower())
                                vspaero_norm.add("".join(ch for ch in str(k).lower() if ch.isalnum()))
                    except Exception:
                        pass

    return _SurfaceIndex(
        vspkit_fns=vspkit_fns,
        vspkit_symbols=frozenset(vk_symbols),
        openvsp_symbols=frozenset(vsp_syms),
        wing_panel_keys=wing_panel_keys,
        fuselage_section_keys=fuselage_section_keys,
        loft_section_keys=loft_section_keys,
        chevron_keys=chevron_keys,
        vspaero_settings=frozenset(vspaero_settings),
        vspaero_normalized=frozenset(vspaero_norm),
    )


def _context_lines(lines: list[str], lineno: int | None, radius: int = 2) -> list[str]:
    if not lineno or lineno < 1 or not lines:
        return []
    start = max(1, lineno - radius)
    end = min(len(lines), lineno + radius)
    return [
        f"{'>' if idx == lineno else ' '} {idx:4d}: {lines[idx - 1]}"
        for idx in range(start, end + 1)
    ]


def _extract_hasattr_guards(test: ast.expr, aliases: set[str]) -> set[tuple[str, str]]:
    """Collect (alias, attr) pairs guarded by `hasattr(alias, 'attr')` in an `if` test."""
    guarded: set[tuple[str, str]] = set()
    for node in ast.walk(test):
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == "hasattr"
            and len(node.args) == 2
            and isinstance(node.args[0], ast.Name)
            and node.args[0].id in aliases
            and isinstance(node.args[1], ast.Constant)
            and isinstance(node.args[1].value, str)
        ):
            guarded.add((node.args[0].id, node.args[1].value))
    return guarded


def _is_vsp_parm_call(node: ast.expr, vsp_aliases: set[str]) -> bool:
    if not isinstance(node, ast.Call):
        return False
    if (
        isinstance(node.func, ast.Attribute)
        and isinstance(node.func.value, ast.Name)
        and node.func.value.id in vsp_aliases
        and node.func.attr in {"GetParm", "FindParm", "GetGeomParmIDs"}
    ):
        return True
    return False


def _is_num_one(node: ast.expr) -> bool:
    return (
        isinstance(node, ast.Constant)
        and isinstance(node.value, (int, float))
        and not isinstance(node.value, bool)
        and node.value == 1
    )


def _collect_target_names(target: ast.AST, out: set[str]) -> None:
    if isinstance(target, ast.Name):
        out.add(target.id)
    elif isinstance(target, (ast.Tuple, ast.List)):
        for elem in target.elts:
            _collect_target_names(elem, out)
    elif isinstance(target, ast.Starred):
        _collect_target_names(target.value, out)


def _call_arg(call: ast.Call, pos: int, kw_name: str) -> ast.expr | None:
    for kw in call.keywords:
        if kw.arg == kw_name:
            return kw.value
    if pos < len(call.args):
        return call.args[pos]
    return None


def preflight_python_code(code: str) -> list[dict[str, Any]]:
    """Run static multi-error AST validation on a vsp_python script.

    Returns an empty list when the script passes all checks, or up to 12 structured
    error entries (line, kind, message, context_lines, fix/signature/did_you_mean).
    """
    lines = code.splitlines()
    try:
        tree = ast.parse(code)
    except SyntaxError as exc:
        return [
            {
                "line": exc.lineno or 1,
                "col": exc.offset or 0,
                "kind": "SyntaxError",
                "message": f"SyntaxError: {exc.msg}",
                "context_lines": _context_lines(lines, exc.lineno or 1),
                "fix": "Fix the Python syntax error on the indicated line.",
            }
        ]

    index = _load_surface_index()
    if index is None:
        return []

    vk_aliases: set[str] = {"vk", "vspkit"}
    vsp_aliases: set[str] = {"vsp", "openvsp"}
    shadowed: set[str] = set()

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                bound = alias.asname or alias.name.split(".")[0]
                if alias.name in {"vspkit", "vk"}:
                    vk_aliases.add(bound)
                elif alias.name in {"openvsp", "openvsp_live", "vsp"}:
                    vsp_aliases.add(bound)
                else:
                    shadowed.add(bound)
        elif isinstance(node, ast.ImportFrom):
            for alias in node.names:
                bound = alias.asname or alias.name
                shadowed.add(bound)
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            shadowed.add(node.name)
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                for arg in (*node.args.posonlyargs, *node.args.args, *node.args.kwonlyargs):
                    shadowed.add(arg.arg)
                if node.args.vararg:
                    shadowed.add(node.args.vararg.arg)
                if node.args.kwarg:
                    shadowed.add(node.args.kwarg.arg)
        elif isinstance(node, ast.Lambda):
            for arg in (*node.args.posonlyargs, *node.args.args, *node.args.kwonlyargs):
                shadowed.add(arg.arg)
            if node.args.vararg:
                shadowed.add(node.args.vararg.arg)
            if node.args.kwarg:
                shadowed.add(node.args.kwarg.arg)
        elif isinstance(node, ast.Assign):
            for target in node.targets:
                _collect_target_names(target, shadowed)
        elif isinstance(node, ast.AnnAssign):
            _collect_target_names(node.target, shadowed)
        elif isinstance(node, (ast.For, ast.AsyncFor)):
            _collect_target_names(node.target, shadowed)
        elif isinstance(node, (ast.With, ast.AsyncWith)):
            for item in node.items:
                if item.optional_vars is not None:
                    _collect_target_names(item.optional_vars, shadowed)
        elif isinstance(node, ast.comprehension):
            _collect_target_names(node.target, shadowed)
        elif isinstance(node, ast.NamedExpr):
            _collect_target_names(node.target, shadowed)
        elif isinstance(node, ast.ExceptHandler) and isinstance(node.name, str):
            shadowed.add(node.name)

    vk_aliases -= shadowed
    vsp_aliases -= shadowed
    all_aliases = vk_aliases | vsp_aliases

    errors: list[dict[str, Any]] = []
    seen_keys: set[tuple[int, str, str]] = set()

    def add_error(
        node: ast.AST,
        kind: str,
        message: str,
        *,
        fix: str | None = None,
        did_you_mean: list[str] | None = None,
        signature: str | None = None,
    ) -> None:
        if len(errors) >= _MAX_ERRORS:
            return
        lineno = getattr(node, "lineno", 1) or 1
        dedup = (lineno, kind, message[:80])
        if dedup in seen_keys:
            return
        seen_keys.add(dedup)
        entry: dict[str, Any] = {
            "line": lineno,
            "kind": kind,
            "message": message,
            "context_lines": _context_lines(lines, lineno, radius=1),
        }
        if did_you_mean:
            entry["did_you_mean"] = did_you_mean
        if signature:
            entry["signature"] = signature
        if fix:
            entry["fix"] = fix
        errors.append(entry)

    def check_dict_keys(
        dict_node: ast.Dict,
        allowed: frozenset[str],
        context_label: str,
        hints: dict[str, str] | None = None,
    ) -> None:
        if not allowed:
            return
        for key_node in dict_node.keys:
            if not (isinstance(key_node, ast.Constant) and isinstance(key_node.value, str)):
                continue
            key = key_node.value
            if key in allowed:
                continue
            hint = (hints or {}).get(key)
            close = difflib.get_close_matches(key, sorted(allowed), n=3, cutoff=0.5)
            fix_msg = (
                f"Replace '{key}' with '{hint}'."
                if hint
                else (
                    f"Use one of {close} (allowed: {sorted(allowed)})."
                    if close
                    else f"Allowed keys for {context_label}: {sorted(allowed)}."
                )
            )
            add_error(
                key_node,
                "InvalidDictKey",
                f"Unknown key '{key}' in {context_label}.",
                did_you_mean=close or None,
                fix=fix_msg,
            )

    def visit(node: ast.AST, guarded: set[tuple[str, str]]) -> None:
        if len(errors) >= _MAX_ERRORS:
            return

        if isinstance(node, ast.If):
            visit(node.test, guarded)
            branch_guards = guarded | _extract_hasattr_guards(node.test, all_aliases)
            for stmt in node.body:
                visit(stmt, branch_guards)
            for stmt in node.orelse:
                visit(stmt, guarded)
            return

        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
            alias = node.value.id
            attr = node.attr
            if not attr.startswith("__") and (alias, attr) not in guarded:
                if alias in vk_aliases and attr not in index.vspkit_symbols:
                    close = difflib.get_close_matches(attr, sorted(index.vspkit_symbols), n=3, cutoff=0.45)
                    sigs = [index.vspkit_fns[c].signature for c in close if c in index.vspkit_fns]
                    add_error(
                        node,
                        "UnknownVspkitSymbol",
                        f"vspkit has no helper '{attr}'.",
                        did_you_mean=close or None,
                        fix=(
                            f"Did you mean: {', '.join(sigs)}?"
                            if sigs
                            else "Inspect helpers via vsp_inspect(action='python_api', module='vspkit', query=...)."
                        ),
                    )
                elif alias in vsp_aliases and attr not in index.openvsp_symbols:
                    close = difflib.get_close_matches(attr, sorted(index.openvsp_symbols), n=3, cutoff=0.55)
                    hint = _OPENVSP_TARGETED_HINTS.get(attr)
                    add_error(
                        node,
                        "UnknownOpenVspSymbol",
                        f"openvsp has no attribute '{attr}'.",
                        did_you_mean=close or None,
                        fix=hint
                        or (
                            f"Use one of {close} or check vsp_inspect(action='python_api', module='openvsp', query='{attr[:16]}')."
                            if close
                            else "Check vsp_inspect(action='python_api', module='openvsp', query=...) for valid OpenVSP 3.55.0 symbols."
                        ),
                    )

        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and isinstance(node.func.value, ast.Name):
            alias = node.func.value.id
            fname = node.func.attr

            # 1) Check vspkit helper keyword arguments & structured literal args
            if alias in vk_aliases and fname in index.vspkit_fns:
                spec = index.vspkit_fns[fname]
                if not spec.has_kwargs:
                    for kw in node.keywords:
                        if kw.arg is None:
                            continue
                        if kw.arg not in spec.kw_names:
                            close = difflib.get_close_matches(kw.arg, sorted(spec.kw_names), n=3, cutoff=0.45)
                            add_error(
                                kw,
                                "UnknownKeywordArgument",
                                f"vk.{fname}() got unexpected keyword argument '{kw.arg}'.",
                                did_you_mean=close or None,
                                signature=spec.signature,
                                fix=(
                                    f"Replace '{kw.arg}=' with '{close[0]}=' (signature: {spec.signature})."
                                    if close
                                    else f"Check signature: {spec.signature}."
                                ),
                            )

                # Reversed add_adv_link dicts: {vsp.GetParm(...): "var"} instead of {"var": vsp.GetParm(...)}
                if fname == "add_adv_link":
                    for arg_pos, kw_name in ((1, "inputs"), (2, "outputs")):
                        arg_node = _call_arg(node, arg_pos, kw_name)
                        if isinstance(arg_node, ast.Dict):
                            for k_node, v_node in zip(arg_node.keys, arg_node.values, strict=False):
                                if (
                                    k_node is not None
                                    and _is_vsp_parm_call(k_node, vsp_aliases)
                                    and isinstance(v_node, ast.Constant)
                                    and isinstance(v_node.value, str)
                                ):
                                    add_error(
                                        arg_node,
                                        "ReversedAdvLinkDict",
                                        f"vk.add_adv_link {kw_name} dict is reversed: keys must be variable names (str) and values must be parm IDs.",
                                        fix=f"Use {{{v_node.value!r}: vsp.GetParm(...)}} instead of {{vsp.GetParm(...): {v_node.value!r}}}.",
                                    )
                                    break

                # Tuple station elements & literal dict key checks for panels / sections / chevron
                if fname in {"add_wing_panels", "add_multi_wing"}:
                    panels_node = _call_arg(node, 1, "panels") or _call_arg(node, 99, "sections")
                    if isinstance(panels_node, (ast.List, ast.Tuple)):
                        for elem in panels_node.elts:
                            if isinstance(elem, ast.Tuple):
                                add_error(
                                    elem,
                                    "InvalidStationElement",
                                    f"vk.{fname} panels entries must be dicts, not tuples.",
                                    fix="Pass dicts such as {'span': 2.0, 'root_chord': 1.2, 'tip_chord': 0.6, 'sweep_le_deg': 25}.",
                                )
                                break
                            if isinstance(elem, ast.Dict):
                                check_dict_keys(
                                    elem,
                                    index.wing_panel_keys,
                                    f"vk.{fname} panel",
                                    _PANEL_KEY_HINTS,
                                )

                if fname in {"add_loft_body", "add_flow_duct", "add_fuselage"}:
                    if fname == "add_fuselage":
                        sec_node = _call_arg(node, 9, "sections")
                        if (
                            sec_node is None
                            and len(node.args) > 1
                            and isinstance(node.args[1], (ast.List, ast.Tuple))
                        ):
                            sec_node = node.args[1]
                    else:
                        sec_node = _call_arg(node, 2 if fname == "add_loft_body" else 99, "sections")
                    allowed_sec = (
                        index.fuselage_section_keys
                        if fname == "add_fuselage"
                        else index.loft_section_keys
                    )
                    if isinstance(sec_node, (ast.List, ast.Tuple)):
                        sec_elts = sec_node.elts
                        last_idx = len(sec_elts) - 1
                        for idx, elem in enumerate(sec_elts):
                            if isinstance(elem, ast.Tuple):
                                add_error(
                                    elem,
                                    "InvalidStationElement",
                                    f"vk.{fname} sections entries must be dicts, not tuples.",
                                    fix="Pass dicts such as {'x': 0.0, 'shape': 'circle', 'width': 1.0, 'height': 1.0}.",
                                )
                                break
                            if isinstance(elem, ast.Dict):
                                check_dict_keys(elem, allowed_sec, f"vk.{fname} section")
                                # OpenVSP forces Continuity=0 at station 0 and the last station.
                                if idx == 0 or idx == last_idx:
                                    for sk_k, sk_v in zip(elem.keys, elem.values, strict=False):
                                        if (
                                            isinstance(sk_k, ast.Constant)
                                            and sk_k.value == "skinning"
                                            and isinstance(sk_v, ast.Dict)
                                        ):
                                            for ck, cv in zip(sk_v.keys, sk_v.values, strict=False):
                                                if (
                                                    isinstance(ck, ast.Constant)
                                                    and ck.value == "continuity"
                                                    and isinstance(cv, ast.Constant)
                                                    and cv.value in (1, 2, "1", "2", "C1", "C2", "c1", "c2")
                                                ):
                                                    add_error(
                                                        cv,
                                                        "EndpointContinuityError",
                                                        f"vk.{fname} section index {idx} (endpoint 0 or {last_idx}) sets continuity={cv.value!r}, but OpenVSP forces Continuity=0 at nose/tail endpoints.",
                                                        fix=f"Remove 'continuity' (or set 'continuity': 0) from section index {idx}; keep C1/C2 on interior stations 1..{max(1, last_idx - 1)} only.",
                                                    )

                if fname == "configure_vspaero" and index.vspaero_normalized:
                    for kw in node.keywords:
                        if kw.arg is None or kw.arg == "mode":
                            continue
                        norm_kw = "".join(ch for ch in kw.arg.lower() if ch.isalnum())
                        if kw.arg.lower() not in index.vspaero_normalized and norm_kw not in index.vspaero_normalized:
                            close = difflib.get_close_matches(kw.arg, sorted(index.vspaero_settings), n=3, cutoff=0.4)
                            add_error(
                                kw,
                                "UnknownVspaeroSetting",
                                f"vk.configure_vspaero() got unknown VSPAERO setting '{kw.arg}'.",
                                did_you_mean=close or None,
                                fix=(
                                    f"Replace '{kw.arg}=' with one of {close}, or remove it (valid settings include Sref, bref, cref, Xcg, MachStart, Vinf, ReCref, Rho, RefFlag, WakeNumIter, GeomSet, ThinGeomSet, Symmetry)."
                                    if close
                                    else f"Remove '{kw.arg}='; valid settings: {', '.join(sorted(index.vspaero_settings))}."
                                ),
                            )

                if fname == "add_prop":
                    ad_present: list[str] = []
                    ad_missing: list[str] = []
                    for pos_idx, ad_kw in ((7, "rpm"), (8, "ct"), (9, "cp")):
                        ad_node = _call_arg(node, pos_idx, ad_kw)
                        if ad_node is not None and not (isinstance(ad_node, ast.Constant) and ad_node.value is None):
                            ad_present.append(ad_kw)
                        else:
                            ad_missing.append(ad_kw)
                    if ad_present and ad_missing:
                        add_error(
                            node,
                            "IncompleteActuatorDisk",
                            f"vk.add_prop() passed {ad_present} without {ad_missing}: OpenVSP actuator disk requires rpm, ct, and cp together.",
                            fix=(
                                "Either omit rpm/ct/cp for a geometry-only propeller, OR pass all three (rpm, ct, cp) "
                                "together and include the propeller geom in ThinGeomSet/GeomSet when calling vk.configure_vspaero()."
                            ),
                        )

                if fname == "add_flow_duct":
                    chev_node = _call_arg(node, 99, "chevron")
                    if isinstance(chev_node, ast.Dict):
                        check_dict_keys(
                            chev_node,
                            index.chevron_keys,
                            "vk.add_flow_duct chevron",
                            _CHEVRON_KEY_HINTS,
                        )

            # 2) Raw vsp.SetParmVal(..., "Sym_Planar_Flag", "Sym", 1) trap
            if alias in vsp_aliases and fname in {"SetParmVal", "SetParmValUpdate"}:
                p_name = _call_arg(node, 1, "name")
                p_val = _call_arg(node, 3, "val") or _call_arg(node, 3, "value")
                if (
                    isinstance(p_name, ast.Constant)
                    and p_name.value == "Sym_Planar_Flag"
                    and p_val is not None
                    and _is_num_one(p_val)
                ):
                    add_error(
                        p_val,
                        "SymXYTrap",
                        "Literal Sym_Planar_Flag=1 means SYM_XY (vertical mirror across Z=0), NOT left-right symmetry.",
                        fix="Use vsp.SYM_XZ (2) for standard left-right mirror, or vsp.SYM_XY explicitly if vertical mirror is intentional.",
                    )

        for child in ast.iter_child_nodes(node):
            visit(child, guarded)

    visit(tree, set())
    return errors
