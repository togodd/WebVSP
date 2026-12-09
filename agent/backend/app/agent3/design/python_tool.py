"""Isolated Python produces a candidate, never edits the bound page model."""
from __future__ import annotations

import json
from typing import Any

from pydantic import Field

from .common import Identifier, ScopeError, Strict, _descriptor, _result
from .limits import _BASE_TYPE, _CANDIDATE_TYPE
from .receipt_schemas import CatalogGeometry


class PythonInput(Strict):
    snapshot_ref: Identifier
    code: str = Field(min_length=1, max_length=64_000)
    label: str | None = Field(default=None, min_length=1, max_length=120)
    decision_note: str | None = Field(default=None, max_length=400)
    max_solver_launches: int = Field(default=0, ge=0, le=40, description='Explicit upper bound for native solver launches. Reads/modeling need zero.')


class PythonReceipt(Strict):
    solver_launches: int | None = Field(default=None, ge=0, le=40)
    snapshot_sha256: str
    snapshot_base64: str | None = None
    snapshot_size: int | None = Field(default=None, ge=1)
    geometry_count: int = Field(ge=0, le=4096)
    geometry_types: list[str]
    geometries: list[CatalogGeometry] = Field(max_length=4096)
    stdout: str = Field(max_length=80_000)
    value: str = Field(max_length=80_000)
    profile: dict | None = None
    model_summary: dict[str, Any] | None = None
    summary_error: str | None = Field(default=None, max_length=4000)


def compact_python_data(data: dict[str, Any]) -> dict[str, Any]:
    """Bound the model-facing view; complete data is hash-bound in evidence."""
    result = dict(data)
    result['geometries'] = [
        {key: str(row[key])[:80] for key in ('id', 'type', 'name') if key in row}
        for row in data['geometries'][:8]
    ]
    summary = data.get('model_summary') or {}
    result['model_summary'] = {key: summary[key] for key in ('vspaero', 'units') if key in summary}
    result['model_summary']['wings'] = [
        {key: row[key] for key in ('id', 'span', 'area', 'ar', 'mac') if key in row}
        for row in summary.get('wings', [])[:4]
    ]
    result['model_summary']['control_groups'] = [
        {**{key: row[key] for key in ('id', 'name') if key in row},
         'parameters': dict(list((row.get('parameters') or {}).items())[:6])}
        for row in summary.get('control_groups', [])[:4]
    ]
    stdout = data['stdout'].encode('utf-8')
    short_stdout = len(stdout) <= 2400
    result['stdout'] = stdout[:3600].decode('utf-8', errors='ignore')
    result['value'] = data['value'][:300]
    result['profile'] = None
    result['summary_error'] = (data.get('summary_error') or '')[:200] or None
    result['details_scope'] = 'Compact view; use vsp_inspect(action=artifact, artifact_ref=python_evidence.artifact_ref, query=stdout|value|model_summary) for full details.'
    result['stdout_chars'] = len(data['stdout'])
    result['stdout_truncated'] = len(result['stdout']) < len(data['stdout'])
    def size():
        return len(json.dumps(result, ensure_ascii=False, separators=(',', ':')).encode())
    # Drop complete fields progressively; never cut a serialized JSON document.
    if size() > 6000:
        if not short_stdout:
            result['stdout'] = result['stdout'][:1800]
        result['model_summary'] = {}
        result['geometries'] = result['geometries'][:4]
    if size() > 6000:
        result['geometries'] = []
        result['value'] = result['value'][:80]
        result['summary_error'] = None
        result['details_scope'] = 'Full output: vsp_inspect artifact, python_evidence.artifact_ref'
    # Keep useful stdout even when fixed descriptors dominate the budget.
    while not short_stdout and size() > 6000 and len(result['stdout']) > 160:
        result['stdout'] = result['stdout'][:max(160, len(result['stdout']) - 80)]
    result['stdout_truncated'] = len(result['stdout']) < len(data['stdout'])
    if result['stdout_truncated']:
        result['next_action'] = (
            'stdout was truncated; do NOT re-run the same script to see more output. '
            'Read full stdout via vsp_inspect(action="artifact", artifact_ref=python_evidence.artifact_ref, query="stdout") '
            'or use vsp_inspect(action="python_api") for signatures.'
        )
    return result


def execute(tools, args: PythonInput, *, api: str = "python"):
    source = tools.project_snapshot(args.snapshot_ref)
    try:
        receipt = tools.browser(api, {
            **tools.payload(source), "code": args.code,
            "model_name": tools.snapshot_label(source), "max_solver_launches": args.max_solver_launches,
        }, PythonReceipt)
    except ScopeError as error:
        if error.code == 'ISOLATED_OPERATION_FAILED':
            message = str(error)
            if 'SetBasisUnits' in message and 'AttributeError' in message:
                error.next_action = 'Remove SetBasisUnits and retry the build on the same snapshot_ref. Enter geometry and mass in the declared units.'
            elif 'SetVSPAERODefaults' in message and 'AttributeError' in message:
                error.next_action = 'Remove SetVSPAERODefaults. Retry on the same snapshot_ref using vk.configure_vspaero with the required settings.'
            elif "Can't Find Control Surface Group" in message:
                error.next_action = 'For a new control surface group, call vk.add_control_surface with mode and omit cs_group.'
            elif 'GetTotalNumSurfs expects a string argument' in message:
                error.next_action = (
                    'vk.add_* returns a dict. Extract result["geom_id"] before passing it to controls, mass or sets. '
                    'Retry the whole build once on the same snapshot_ref.'
                )
            elif 'AttributeError' in message and ("module 'openvsp'" in message or "'str' object has no attribute" in message):
                error.next_action = (
                    'Retry on the same snapshot_ref with the documented vk build calls and only required known native calls. '
                    'Remove raw API probes, model clearing and file writes from the build. '
                    'Read frozen controls and gains with vsp_inspect(action="candidate", include=["summary"]). '
                    'For a mirrored pitch/roll surface build with vk.add_control_surface(..., mode="elevon").'
                )
        raise
    if receipt.geometry_count != len(receipt.geometries):
        from .validation import _invalid_host
        raise _invalid_host()
    data = tools._snapshot_bytes(receipt)
    metadata = {
        "base_ref": source.metadata.get("base_ref", source.id),
        **tools.apply_binding(
            tools.project_artifact(source.metadata.get("base_ref", source.id), _BASE_TYPE), "full_model",
        ),
        "model_ref": source.metadata.get("model_ref", "blank"),
        "derived_from": source.id,
        "parent_candidate_id": source.id,
        **({"decision_note": args.decision_note} if args.decision_note else {}),
        "label": args.label or "Python candidate",
        "geometry_count": receipt.geometry_count,
        "geometries": [item.model_dump() for item in receipt.geometries],
        "source": "isolated_python",
        "code": args.code,
    }
    if isinstance(receipt.model_summary, dict):
        if receipt.model_summary.get("modes"):
            metadata["configuration"] = {"modes": receipt.model_summary["modes"]}
        if receipt.model_summary.get("adv_links"):
            metadata["has_adv_links"] = True
    candidate = tools.save(_CANDIDATE_TYPE, data, metadata, source.id)
    unchanged = candidate.content_hash == source.content_hash
    result_data = {
        "candidate_ref": candidate.id, "snapshot_sha256": candidate.content_hash,
        "label": metadata["label"],
        "geometry_count": receipt.geometry_count, "geometries": metadata["geometries"],
        "apply_mode": "full_model",
        **({"has_adv_links": True} if metadata.get("has_adv_links") else {}),
        "stdout": receipt.stdout, "value": receipt.value, "profile": receipt.profile,
        "solver_launches": receipt.solver_launches,
        **(
            {"python_executions": 0, "python_usage_verified": True}
            if unchanged and (receipt.solver_launches or 0) == 0
            else {}
        ),
        "snapshot_unchanged": unchanged,
        **(
            {
                "effect_note": (
                    "Model bytes are identical to snapshot_ref (NO geometry or parameter edits were applied). "
                    "Do NOT treat this read-only run as a modified candidate if a geometry change was requested."
                )
            }
            if unchanged
            else {}
        ),
        "model_summary": receipt.model_summary,
        "summary_error": receipt.summary_error,
        "artifact": _descriptor(candidate), "analysis_status": "not_run",
        "runtime_scope": "Fresh native snapshot and Python globals; imported modules persist within this Agent run.",
    }
    if api == 'python':
        evidence = tools.save('native_python_json', json.dumps({
            **receipt.model_dump(exclude={'snapshot_base64'}),
            'candidate_ref': candidate.id,
            'code': args.code,
        }, ensure_ascii=False, allow_nan=False).encode(), {
            'source_ref': source.id, 'candidate_ref': candidate.id,
            'snapshot_sha256': candidate.content_hash, 'label': metadata['label'],
        }, source.id)
        result_data['python_evidence'] = _descriptor(evidence)
        result_data = compact_python_data(result_data)
    summary_text = (
        "Executed read-only Python on an isolated native model (NO geometry changes; snapshot unchanged)"
        if unchanged
        else "Executed Python on an isolated native model and saved its candidate"
    )
    return _result(summary_text, result_data, effect="committed")
