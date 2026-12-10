#!/usr/bin/env python3
"""Cross-language contract & SSOT parity gate across Backend, Frontend, Native Worker, Nginx, and vspkit."""
from __future__ import annotations

import ast
import re
import subprocess
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]


def _extract_literal_strings(path: Path, target_name: str) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    for node in tree.body:
        value = None
        if isinstance(node, ast.Assign):
            if any(isinstance(t, ast.Name) and t.id == target_name for t in node.targets):
                value = node.value
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and node.target.id == target_name:
            value = node.value
        if value is not None and isinstance(value, ast.Subscript):
            sl = value.slice
            elts = sl.elts if isinstance(sl, ast.Tuple) else [sl]
            out: set[str] = set()
            for elt in elts:
                if isinstance(elt, ast.Constant) and isinstance(elt.value, str):
                    out.add(elt.value)
            if out:
                return out
    raise RuntimeError(f"Could not extract Literal strings for {target_name} in {path}")


def _extract_dict_string_keys(path: Path, target_name: str) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    for node in tree.body:
        value = None
        if isinstance(node, ast.Assign):
            if any(isinstance(t, ast.Name) and t.id == target_name for t in node.targets):
                value = node.value
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and node.target.id == target_name:
            value = node.value
        if isinstance(value, ast.Dict):
            return {k.value for k in value.keys if isinstance(k, ast.Constant) and isinstance(k.value, str)}
    raise RuntimeError(f"Could not extract dict keys for {target_name} in {path}")


def _strip_ts_comments(text: str) -> str:
    text = re.sub(r"/\*[\s\S]*?\*/", "", text)
    return re.sub(r"//[^\n]*", "", text)


def _extract_ts_string_literals(text: str) -> set[str]:
    return set(re.findall(r"['\"]([^'\"]+)['\"]", _strip_ts_comments(text)))


def check_event_type_parity(errors: list[str]) -> None:
    backend_events = _extract_literal_strings(
        REPO_ROOT / "agent/backend/app/agent3/models.py", "EventType",
    )
    fe_text = (REPO_ROOT / "web/frontend/src/agent/workbench/eventTypes.ts").read_text(encoding="utf-8")
    m = re.search(r"export\s+const\s+AGENT_EVENT_TYPES\s*=\s*\[(.*?)\]\s*as\s+const", fe_text, re.DOTALL)
    if not m:
        errors.append("[events] Could not parse AGENT_EVENT_TYPES in eventTypes.ts")
        return
    fe_events = _extract_ts_string_literals(m.group(1))
    if not fe_events:
        errors.append("[events] Parsed empty AGENT_EVENT_TYPES in eventTypes.ts")
        return
    if backend_events != fe_events:
        only_be = sorted(backend_events - fe_events)
        only_fe = sorted(fe_events - backend_events)
        errors.append(f"[events] EventType mismatch: backend-only={only_be}, frontend-only={only_fe}")


def check_sandbox_csp_parity(errors: list[str]) -> None:
    policy_mjs = REPO_ROOT / "web/frontend/scripts/build/sandbox-policy.mjs"
    nginx_conf = (REPO_ROOT / "deploy/docker/nginx.conf").read_text(encoding="utf-8")
    proc = subprocess.run(
        [
            "node",
            "--input-type=module",
            "-e",
            f"import {{ sandboxPolicy }} from {policy_mjs.as_uri()!r}; "
            "console.log(sandboxPolicy('http://ORIGIN', '/', false))",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        errors.append(f"[csp] Failed to execute sandbox-policy.mjs: {proc.stderr.strip()}")
        return
    expected_csp = proc.stdout.strip()
    m = re.search(
        r"~\^/assets/sandbox\\\.worker-\[\\w-\]\+\\\.js\$\s+\"([^\"]+)\";",
        nginx_conf,
    )
    if not m:
        errors.append("[csp] Could not find sandbox.worker CSP map entry in deploy/docker/nginx.conf")
        return
    nginx_csp = m.group(1).replace("$scheme://$http_host", "http://origin").strip()
    if expected_csp != nginx_csp:
        errors.append(f"[csp] nginx.conf CSP drifted from sandbox-policy.mjs:\n  expected: {expected_csp}\n  nginx:    {nginx_csp}")


def check_vspkit_parity(errors: list[str]) -> None:
    py_dir = REPO_ROOT / "web/frontend/src/python/python"
    on_disk = {p.name for p in py_dir.glob("vspkit*.py")}
    if not on_disk:
        errors.append("[vspkit] No vspkit*.py files found on disk")
        return

    worker_ts = (REPO_ROOT / "web/frontend/src/python/pythonWorker.ts").read_text(encoding="utf-8")
    imported_raw = set(re.findall(r"from\s+['\"]\./python/(vspkit[a-z0-9_]*\.py)\?raw['\"]", worker_ts))
    mounted_keys = set(re.findall(r"['\"](vspkit[a-z0-9_]*\.py)['\"]\s*:", worker_ts))
    if imported_raw != on_disk:
        errors.append(
            f"[vspkit] pythonWorker.ts ?raw imports drift: missing={sorted(on_disk - imported_raw)}, "
            f"extra={sorted(imported_raw - on_disk)}"
        )
    if mounted_keys != on_disk:
        errors.append(
            f"[vspkit] pythonWorker.ts mounted map drift: missing={sorted(on_disk - mounted_keys)}, "
            f"extra={sorted(mounted_keys - on_disk)}"
        )

    # Ensure _VSPKIT_MODULES in vspkit.py matches vspkit*.py stems on disk
    vspkit_tree = ast.parse((py_dir / "vspkit.py").read_text(encoding="utf-8"), filename="vspkit.py")
    declared_stems: set[str] | None = None
    for node in vspkit_tree.body:
        if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "_VSPKIT_MODULES" for t in node.targets):
            if isinstance(node.value, ast.Call) and node.value.args and isinstance(node.value.args[0], (ast.Set, ast.List, ast.Tuple)):
                declared_stems = {
                    elt.value for elt in node.value.args[0].elts
                    if isinstance(elt, ast.Constant) and isinstance(elt.value, str)
                }
    expected_stems = {p.stem for p in py_dir.glob("vspkit*.py")}
    if declared_stems != expected_stems:
        errors.append(
            f"[vspkit] vspkit.py _VSPKIT_MODULES drift: missing={sorted(expected_stems - (declared_stems or set()))}, "
            f"extra={sorted((declared_stems or set()) - expected_stems)}"
        )

    # Ensure no vspkit module other than vspkit_core.py directly imports openvsp (or openvsp.*)
    for path in sorted(py_dir.glob("vspkit*.py")):
        if path.name == "vspkit_core.py":
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import) and any(
                alias.name == "openvsp" or alias.name.startswith("openvsp.")
                for alias in node.names
            ):
                errors.append(f"[vspkit] {path.name}:{node.lineno} directly imports openvsp; use vspkit_core.vsp")
            elif isinstance(node, ast.ImportFrom) and (
                node.module == "openvsp" or (node.module or "").startswith("openvsp.")
            ):
                errors.append(f"[vspkit] {path.name}:{node.lineno} directly imports from openvsp; use vspkit_core.vsp")

    # Verify completions generator stays in sync
    proc = subprocess.run(
        ["node", str(REPO_ROOT / "web/frontend/scripts/build/gen-python-completions.mjs"), "--check"],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        errors.append(f"[vspkit] gen-python-completions --check failed: {(proc.stderr or proc.stdout).strip()}")


def check_native_analysis_and_export_parity(errors: list[str]) -> None:
    primitives = REPO_ROOT / "agent/backend/app/primitives.py"
    ops_analysis = REPO_ROOT / "agent/native_worker/ops_analysis.py"
    vsp_runner = REPO_ROOT / "agent/native_worker/vsp_runner.py"
    fe_analyses = REPO_ROOT / "web/frontend/src/agent/isolated/analyses.ts"
    fe_types = REPO_ROOT / "web/frontend/src/agent/isolated/types.ts"
    fe_export = REPO_ROOT / "web/frontend/src/features/export/cadExportClient.ts"

    backend_analyses = _extract_literal_strings(primitives, "NativeAnalysisName")
    worker_generic = _extract_dict_string_keys(ops_analysis, "GENERIC_ANALYSES")
    runner_src = vsp_runner.read_text(encoding="utf-8")
    worker_special = set(re.findall(r'\banalysis\s*==\s*["\']([^"\']+)["\']', runner_src))
    worker_analyses = worker_generic | worker_special
    if backend_analyses != worker_analyses:
        errors.append(
            f"[analyses] Backend vs native_worker mismatch: backend-only={sorted(backend_analyses - worker_analyses)}, "
            f"worker-only={sorted(worker_analyses - backend_analyses)}"
        )

    fe_src = _strip_ts_comments(fe_analyses.read_text(encoding="utf-8"))
    m = re.search(r"const\s+analyses\s*=\s*\{(.*?)\}\s*as\s+const", fe_src, re.DOTALL)
    if not m:
        errors.append("[analyses] Could not parse `const analyses = {...}` in agent/isolated/analyses.ts")
    else:
        fe_generic = set(re.findall(r"([A-Za-z0-9_]+)\s*:", m.group(1)))
        fe_special = set(re.findall(r"options\.analysis\s*===\s*['\"]([^'\"]+)['\"]", fe_src))
        fe_all = fe_generic | fe_special
        if not fe_all:
            errors.append("[analyses] Parsed empty analysis set in agent/isolated/analyses.ts")
        elif backend_analyses != fe_all:
            errors.append(
                f"[analyses] Backend vs frontend isolated analyses mismatch: "
                f"backend-only={sorted(backend_analyses - fe_all)}, frontend-only={sorted(fe_all - backend_analyses)}"
            )

    fe_types_src = _strip_ts_comments(fe_types.read_text(encoding="utf-8"))
    m_types_an = re.search(r"interface\s+NativeAnalysisOptions\s*\{[\s\S]*?\banalysis\s*:\s*([^\n;]+)", fe_types_src)
    if not m_types_an:
        errors.append("[analyses] Could not parse NativeAnalysisOptions.analysis in agent/isolated/types.ts")
    else:
        fe_type_analyses = _extract_ts_string_literals(m_types_an.group(1))
        if not fe_type_analyses or fe_type_analyses != backend_analyses:
            errors.append(
                f"[analyses] NativeAnalysisOptions.analysis mismatch: "
                f"backend-only={sorted(backend_analyses - fe_type_analyses)}, "
                f"types-only={sorted(fe_type_analyses - backend_analyses)}"
            )

    backend_formats = _extract_literal_strings(primitives, "CadExportFormat")
    worker_export_types = _extract_dict_string_keys(ops_analysis, "EXPORT_TYPES")
    worker_export_exts = _extract_dict_string_keys(ops_analysis, "_EXPORT_EXT")
    if worker_export_types != worker_export_exts:
        errors.append(
            f"[cad-export] native_worker EXPORT_TYPES vs _EXPORT_EXT mismatch: "
            f"types-only={sorted(worker_export_types - worker_export_exts)}, "
            f"ext-only={sorted(worker_export_exts - worker_export_types)}"
        )
    worker_formats = worker_export_types | {"degen_geom"}
    if backend_formats != worker_formats:
        errors.append(
            f"[cad-export] Backend vs native_worker format mismatch: "
            f"backend-only={sorted(backend_formats - worker_formats)}, "
            f"worker-only={sorted(worker_formats - backend_formats)}"
        )

    m_types_exp = re.search(r"interface\s+NativeAnalysisOptions\s*\{[\s\S]*?\bexport_format\?\s*:\s*([^\n;]+)", fe_types_src)
    if not m_types_exp:
        errors.append("[cad-export] Could not parse NativeAnalysisOptions.export_format in agent/isolated/types.ts")
    else:
        fe_type_formats = _extract_ts_string_literals(m_types_exp.group(1))
        if not fe_type_formats or fe_type_formats != backend_formats:
            errors.append(
                f"[cad-export] NativeAnalysisOptions.export_format mismatch: "
                f"backend-only={sorted(backend_formats - fe_type_formats)}, "
                f"types-only={sorted(fe_type_formats - backend_formats)}"
            )

    fe_export_src = _strip_ts_comments(fe_export.read_text(encoding="utf-8"))
    m_exp = re.search(
        r"export\s+type\s+CadExportFormat\s*=(.*?)(?:\n\n|\n(?:export|type|interface|const|function)\s|;)",
        fe_export_src,
        re.DOTALL,
    )
    if not m_exp:
        errors.append("[cad-export] Could not parse CadExportFormat in cadExportClient.ts")
    else:
        fe_formats = _extract_ts_string_literals(m_exp.group(1))
        if not fe_formats:
            errors.append("[cad-export] Parsed empty CadExportFormat in cadExportClient.ts")
        else:
            unknown = sorted(fe_formats - backend_formats)
            if unknown:
                errors.append(f"[cad-export] Frontend CadExportFormat contains formats absent from backend SSOT: {unknown}")


def check_vehicle_taxonomy_parity(errors: list[str]) -> None:
    contracts = REPO_ROOT / "agent/backend/app/agent3/ledger/contracts.py"
    taxonomy = REPO_ROOT / "agent/backend/app/engineering/taxonomy.py"
    fe_ledger = REPO_ROOT / "web/frontend/src/agent/transport/ledgerTypes.ts"
    fe_src = _strip_ts_comments(fe_ledger.read_text(encoding="utf-8"))

    checks = (
        (contracts, "VehicleClass"),
        (contracts, "VehiclePropulsion"),
        (taxonomy, "AirframeTopology"),
        (taxonomy, "VtolMode"),
        (taxonomy, "PropulsionArchitecture"),
        (taxonomy, "SpeedRegime"),
    )
    for py_path, type_name in checks:
        backend_vals = _extract_literal_strings(py_path, type_name)
        m = re.search(
            rf"export\s+type\s+{type_name}\s*=(.*?)(?:\n(?:export|type|interface|const|function)\s|;|\Z)",
            fe_src,
            re.DOTALL,
        )
        if not m:
            errors.append(f"[taxonomy] Could not parse `export type {type_name}` in ledgerTypes.ts")
            continue
        fe_vals = _extract_ts_string_literals(m.group(1))
        if not fe_vals or backend_vals != fe_vals:
            errors.append(
                f"[taxonomy] {type_name} mismatch: backend-only={sorted(backend_vals - fe_vals)}, "
                f"frontend-only={sorted(fe_vals - backend_vals)}"
            )


def check_skills_and_tier0_ssot(errors: list[str]) -> None:
    """Verify every bundled skill & reference loads in 1 single call and Tier-0 vspkit card stays in SSOT sync (stdlib-only)."""
    skills_dir = REPO_ROOT / "agent/skills"
    if not skills_dir.is_dir():
        errors.append("[skills] agent/skills directory missing")
        return

    # Extract MAX_DOC_TOOL_MESSAGE_BYTES from tool_output.py via AST
    to_tree = ast.parse((REPO_ROOT / "agent/backend/app/agent3/tool_output.py").read_text(encoding="utf-8"))
    max_doc_bytes = 512_000
    for node in to_tree.body:
        if isinstance(node, ast.Assign) and any(
            isinstance(t, ast.Name) and t.id == "MAX_DOC_TOOL_MESSAGE_BYTES" for t in node.targets
        ):
            if isinstance(node.value, ast.Constant) and isinstance(node.value.value, int):
                max_doc_bytes = node.value.value

    skill_dirs = sorted(p for p in skills_dir.iterdir() if p.is_dir() and (p / "SKILL.md").is_file())
    if not skill_dirs:
        errors.append("[skills] No bundled skills found")
        return

    for sdir in skill_dirs:
        skill_file = sdir / "SKILL.md"
        raw = skill_file.read_text(encoding="utf-8")
        if not raw.startswith("---\n"):
            errors.append(f"[skills] {sdir.name}/SKILL.md missing YAML frontmatter")
            continue
        parts = raw.split("\n---\n", 1)
        if len(parts) != 2 or not parts[1].strip():
            errors.append(f"[skills] {sdir.name}/SKILL.md missing body after frontmatter")
            continue
        if len(raw.encode("utf-8")) > max_doc_bytes:
            errors.append(f"[skills] {sdir.name}/SKILL.md exceeds {max_doc_bytes} B safety guard")
        refs_dir = sdir / "references"
        actual_refs = {p.name for p in refs_dir.glob("*.md")} if refs_dir.is_dir() else set()
        for ref_name in sorted(actual_refs):
            ref_text = (refs_dir / ref_name).read_text(encoding="utf-8")
            if not ref_text.strip():
                errors.append(f"[skills] {sdir.name}/references/{ref_name} is empty")
            if len(ref_text.encode("utf-8")) > max_doc_bytes:
                errors.append(f"[skills] {sdir.name}/references/{ref_name} exceeds {max_doc_bytes} B safety guard")
        m_refs = re.search(r"^References:\s*(.+)$", parts[1], re.MULTILINE)
        if m_refs:
            listed = {tok.strip().rstrip(".") for tok in m_refs.group(1).split(",") if tok.strip()}
            missing_refs = sorted(listed - actual_refs)
            if missing_refs:
                errors.append(f"[skills] {sdir.name}/SKILL.md lists missing references: {missing_refs}")
            unlisted_refs = sorted(actual_refs - listed)
            if unlisted_refs:
                errors.append(f"[skills] {sdir.name}/references has unlisted files not in SKILL.md References: {unlisted_refs}")
        elif actual_refs:
            errors.append(f"[skills] {sdir.name}/SKILL.md missing `References:` line for {sorted(actual_refs)}")

    # Verify _TIER0_GROUPS / _TIER0_HELPERS in python_api.py are all re-exported by vspkit.py
    py_api_tree = ast.parse((REPO_ROOT / "agent/backend/app/agent3/design/python_api.py").read_text(encoding="utf-8"))
    tier0: list[str] = []
    for node in py_api_tree.body:
        targets = (
            [node.target]
            if isinstance(node, ast.AnnAssign)
            else (list(node.targets) if isinstance(node, ast.Assign) else [])
        )
        t_names = {t.id for t in targets if isinstance(t, ast.Name)}
        if "_TIER0_GROUPS" in t_names and node.value is not None:
            groups = ast.literal_eval(node.value)
            if isinstance(groups, (list, tuple)):
                for _, names in groups:
                    tier0.extend(str(x) for x in names)
        elif "_TIER0_HELPERS" in t_names and not tier0 and node.value is not None:
            try:
                val = ast.literal_eval(node.value)
                if isinstance(val, (list, tuple)):
                    tier0 = [str(x) for x in val]
            except Exception:
                pass
    if not tier0:
        errors.append("[skills] Could not parse _TIER0_GROUPS / _TIER0_HELPERS in python_api.py")
        return

    py_dir = REPO_ROOT / "web/frontend/src/python/python"
    vspkit_tree = ast.parse((py_dir / "vspkit.py").read_text(encoding="utf-8"), filename="vspkit.py")
    reexported_fns: set[str] = set()
    for node in vspkit_tree.body:
        if isinstance(node, ast.FunctionDef) and not node.name.startswith("_"):
            reexported_fns.add(node.name)
        elif isinstance(node, ast.ImportFrom):
            for alias in node.names:
                name = alias.asname or alias.name
                if not name.startswith("_"):
                    reexported_fns.add(name)
        elif isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name) and not target.id.startswith("_"):
                    reexported_fns.add(target.id)
    missing_helpers = [h for h in tier0 if h not in reexported_fns]
    if missing_helpers:
        errors.append(f"[skills] _TIER0_HELPERS contains symbols not re-exported by vspkit.py: {missing_helpers}")


def main() -> int:
    errors: list[str] = []
    check_event_type_parity(errors)
    check_sandbox_csp_parity(errors)
    check_vspkit_parity(errors)
    check_native_analysis_and_export_parity(errors)
    check_vehicle_taxonomy_parity(errors)
    check_skills_and_tier0_ssot(errors)
    if errors:
        for err in errors:
            print(err)
        return 1
    print(
        "check-contracts passed: EventType, sandbox CSP, vspkit modules/completions, "
        "native analyses, CAD export formats, vehicle taxonomy, and skills/Tier-0 SSOT verified."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
