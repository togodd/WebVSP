"""Zero-recomputation Design Review Engineering Package (.zip) exporter."""
from __future__ import annotations

import hashlib
import io
import json
import re
import zipfile
from typing import Any

from app.agent3.ledger.repo import SQLiteLedgerRepo
from app.agent3.ledger.service import LedgerService
from app.agent3.review_report import render_html_report, render_markdown_report

_CAD_SUFFIXES = (".stp", ".step", ".igs", ".iges", ".stl", ".tri", ".obj", ".bem", ".dxf", ".svg")


def _safe_slug(text: str, fallback: str = "model") -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", (text or "").strip()).strip("._")[:48]
    return cleaned or fallback


def _read_artifact_checked(state: Any, artifact: Any) -> bytes | None:
    try:
        raw = state.artifacts.read_bytes(artifact.content_hash)
    except OSError:
        return None
    if len(raw) != artifact.size_bytes or hashlib.sha256(raw).hexdigest() != artifact.content_hash:
        return None
    return raw


def _find_python_code(state: Any, project_id: str, start_ref: str) -> tuple[str | None, str | None]:
    """Walk candidate lineage up to 16 hops to find the reproducible vspkit Python script."""
    seen: set[str] = set()
    cur_ref: str | None = start_ref
    for _ in range(16):
        if not cur_ref or cur_ref in seen:
            break
        seen.add(cur_ref)
        art = state.database.get_artifact(cur_ref)
        if art is None or art.project_id != project_id:
            break
        meta = art.metadata or {}
        code = meta.get("code")
        if isinstance(code, str) and code.strip():
            return code, art.id
        cur_ref = meta.get("parent_candidate_id") or meta.get("derived_from")
    return None, None


def build_review_package(state: Any, project_id: str) -> tuple[bytes, str, str]:
    """Assemble an immutable .zip review package without running any solver or model recomputation."""
    project = state.database.get_project(project_id)
    if project is None:
        raise ValueError(f"Project not found: {project_id}")

    ledger = LedgerService(SQLiteLedgerRepo(state.database), state).report(project_id)
    artifacts = [a for a in state.database.list_artifacts(project_id) if a.project_id == project_id]
    by_id = {a.id: a for a in artifacts}

    baseline = ledger.get("baseline") or {}
    base_ref = baseline.get("snapshot_ref")
    base_sha = baseline.get("snapshot_sha256")
    base_art = by_id.get(base_ref) if base_ref else None
    if base_art is None:
        # Fall back to newest candidate/base snapshot in the project if baseline wasn't explicitly set.
        snaps = [a for a in artifacts if a.type in {"design_candidate_vsp3", "design_base_vsp3"}]
        snaps.sort(key=lambda a: a.created_at, reverse=True)
        base_art = snaps[0] if snaps else None
        if base_art is not None:
            base_ref = base_art.id
            base_sha = base_art.content_hash

    files: dict[str, bytes] = {}
    manifest_entries: list[dict[str, Any]] = []

    def add_file(archive_path: str, data: bytes, kind: str, artifact_ref: str | None = None) -> None:
        files[archive_path] = data
        manifest_entries.append({
            "archive_path": archive_path,
            "artifact_ref": artifact_ref,
            "kind": kind,
            "sha256": hashlib.sha256(data).hexdigest(),
            "size_bytes": len(data),
        })

    # 1. Baseline / adopted .vsp3
    model_slug = _safe_slug(
        (base_art.metadata or {}).get("label") if base_art else project.name,
        fallback="baseline",
    )
    if base_art is not None:
        raw_vsp3 = _read_artifact_checked(state, base_art)
        if raw_vsp3 is not None:
            add_file(f"model/{model_slug}.vsp3", raw_vsp3, "baseline_vsp3", base_art.id)

        # 2. Reproducible vspkit .py script (if generated via Python)
        code, code_ref = _find_python_code(state, project_id, base_art.id)
        if code:
            add_file(f"scripts/{model_slug}_build.py", code.encode("utf-8"), "vspkit_python_script", code_ref)

    # 3. Tradeoff verified candidate .vsp3 models (if distinct from baseline)
    for vc in (ledger.get("tradeoff") or {}).get("verified_candidates") or []:
        cref = vc.get("candidate_ref") if isinstance(vc, dict) else None
        if not cref or cref == base_ref:
            continue
        cart = by_id.get(cref)
        if cart is None:
            continue
        raw = _read_artifact_checked(state, cart)
        if raw is not None:
            cslug = _safe_slug(vc.get("label") or cref[:8], fallback=cref[:8])
            add_file(f"model/candidates/{cslug}_{cref[:8]}.vsp3", raw, "candidate_vsp3", cart.id)

    # 4. Native .des files & exported CAD products bound to the project / baseline
    for art in artifacts:
        meta = art.metadata or {}
        name = str(meta.get("name") or "")
        if art.type == "native_analysis_product" and name:
            low = name.lower()
            if low.endswith(".des") or low.endswith(_CAD_SUFFIXES):
                if base_sha and meta.get("snapshot_sha256") and meta.get("snapshot_sha256") != base_sha:
                    continue
                raw = _read_artifact_checked(state, art)
                if raw is not None:
                    folder = "model" if low.endswith(".des") else "cad"
                    safe_name = _safe_slug(name, fallback=f"{art.id[:8]}.dat")
                    if f"{folder}/{safe_name}" not in files:
                        add_file(f"{folder}/{safe_name}", raw, "des_file" if low.endswith(".des") else "cad_export", art.id)

    # 5. Record SHA-256 provenance of every referenced analysis artifact in ledger
    referenced_refs: set[str] = set()
    for src_ref in ((ledger.get("buildup") or {}).get("sources") or {}).values():
        if isinstance(src_ref, str):
            referenced_refs.add(src_ref)
    for vc in (ledger.get("tradeoff") or {}).get("verified_candidates") or []:
        if isinstance(vc, dict):
            for src_ref in (vc.get("sources") or {}).values():
                if isinstance(src_ref, str):
                    referenced_refs.add(src_ref)
    for ref in sorted(referenced_refs):
        art = by_id.get(ref)
        if art is not None:
            manifest_entries.append({
                "archive_path": None,
                "artifact_ref": art.id,
                "kind": f"evidence:{(art.metadata or {}).get('analysis') or art.type}",
                "sha256": art.content_hash,
                "size_bytes": art.size_bytes,
            })

    # 6. Reports (Markdown + Self-contained HTML with inline SVG charts) & SHA-256 Manifest
    md_text = render_markdown_report(project.name, project_id, ledger, manifest_entries)
    html_text = render_html_report(project.name, project_id, ledger, manifest_entries, md_text)
    add_file("design_review_report.md", md_text.encode("utf-8"), "review_report_markdown")
    add_file("design_review_report.html", html_text.encode("utf-8"), "review_report_html")

    manifest_doc = {
        "schema": "webvsp.review_package/1",
        "project_id": project_id,
        "project_name": project.name,
        "ledger_version": ledger.get("version", 0),
        "baseline_snapshot_ref": base_ref,
        "baseline_snapshot_sha256": base_sha,
        "entries": manifest_entries,
    }
    files["evidence/sha256_manifest.json"] = json.dumps(manifest_doc, indent=2, ensure_ascii=False).encode("utf-8")

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
        for path in sorted(files):
            zf.writestr(path, files[path])
    zip_bytes = buf.getvalue()
    pkg_sha = hashlib.sha256(zip_bytes).hexdigest()
    filename = f"{_safe_slug(project.name, fallback=project_id)}_design_review_package.zip"
    return zip_bytes, filename, pkg_sha
