"""Thin per-job subprocess entrypoint for the Linux native headless OpenVSP 3.55.0 worker."""
from __future__ import annotations

import json
import os
import sys
import tempfile
import traceback
from pathlib import Path
from typing import Any

import openvsp as vsp

from native_worker.common import sanitize_json
from native_worker.ops_analysis import GENERIC_ANALYSES, run_comp_mass, run_generic_analysis
from native_worker.ops_inspect import run_inspect
from native_worker.ops_model import run_blank, run_candidate_create, run_python
from native_worker.ops_render import run_render_views
from native_worker.ops_vspaero import run_vspaero


def _dispatch(
    op: str, args: dict[str, Any], snapshot_file: str | None, snapshot_sha: str, workdir: Path,
) -> dict[str, Any]:
    if op == "blank_base":
        return run_blank(workdir)
    if not snapshot_file or not Path(snapshot_file).is_file():
        raise ValueError("Missing frozen .vsp3 snapshot file")
    case_path = workdir / "case.vsp3"
    case_path.write_bytes(Path(snapshot_file).read_bytes())
    if op == "python":
        return run_python(case_path, args, workdir)

    vsp.ClearVSPModel()
    vsp.ReadVSPFile(str(case_path))
    vsp.SetVSP3FileName(str(case_path))
    vsp.Update()
    if op == "candidate_inspect":
        return run_inspect(snapshot_sha, args)
    if op == "candidate_create":
        return run_candidate_create(case_path, snapshot_sha, args, workdir)
    if op == "render_views":
        return run_render_views(snapshot_sha, args, workdir)
    if op == "native_analysis":
        options = args.get("options") or {}
        analysis = options.get("analysis")
        if analysis == "comp_mass":
            return run_comp_mass(snapshot_sha, options, workdir)
        if analysis == "vspaero_sweep":
            return run_vspaero(snapshot_sha, options, workdir, stability=False)
        if analysis == "vspaero_stability":
            return run_vspaero(snapshot_sha, options, workdir, stability=True)
        if analysis in GENERIC_ANALYSES:
            return run_generic_analysis(snapshot_sha, options, workdir)
        raise ValueError(f"Unsupported native_worker analysis: {analysis}")
    raise ValueError(f"Unsupported native_worker operation: {op}")


def main() -> int:
    req = json.loads(sys.stdin.read())
    output_file = req.get("output_file")

    def _emit(payload: dict[str, Any]) -> None:
        encoded = json.dumps(sanitize_json(payload), allow_nan=False)
        if output_file:
            Path(output_file).write_text(encoded, encoding="utf-8")
        else:
            sys.stdout.write(encoded)

    requested_workdir = req.get("workdir")
    if requested_workdir:
        workdir = Path(requested_workdir)
        workdir.mkdir(parents=True, exist_ok=True)
        os.chdir(workdir)
        try:
            out = _dispatch(
                req["operation"],
                req.get("args") or {},
                req.get("snapshot_file"),
                req.get("snapshot_sha256") or "",
                workdir,
            )
            _emit(out)
            return 0
        except Exception as exc:
            _emit({
                "ok": False,
                "code": "NATIVE_WORKER_FAILED",
                "message": str(exc),
                "effect_state": "no_change",
                "trace": traceback.format_exc()[-800:],
            })
            return 0

    with tempfile.TemporaryDirectory(prefix="vsp-job-") as tmp:
        workdir = Path(tmp)
        os.chdir(workdir)
        try:
            out = _dispatch(
                req["operation"],
                req.get("args") or {},
                req.get("snapshot_file"),
                req.get("snapshot_sha256") or "",
                workdir,
            )
            _emit(out)
            return 0
        except Exception as exc:
            _emit({
                "ok": False,
                "code": "NATIVE_WORKER_FAILED",
                "message": str(exc),
                "effect_state": "no_change",
                "trace": traceback.format_exc()[-800:],
            })
            return 0


if __name__ == "__main__":
    raise SystemExit(main())
