"""Artifact inspection and legacy sweep HTML report operations."""

from __future__ import annotations

import difflib
import html
import json
import re
from typing import Any
from uuid import uuid4

from app.agent3.convergence import STANDARD_MAX_LOG10_RESIDUAL
from app.agent3.evidence import read_verified_bytes, sweep_evidence
from app.agent3.models import ToolResult
from app.domain.schemas import Artifact

from .common import (
    _MAX_TEXT_BYTES,
    ScopeError,
    _case,
    _descriptor,
    _result,
    sweep_quality,
)
from .live_contracts import ArtifactGet, ArtifactRange, ReportBuild

_JSON_PATH = re.compile(r"[A-Za-z_][\w-]*(?:\.[A-Za-z_][\w-]*|\[\d+\])*$")


def _split_ident_tokens(name: str) -> set[str]:
    parts = re.findall(r"[A-Z]+(?=[A-Z][a-z]|\d|$)|[A-Z]?[a-z]+|\d+", name.replace("-", "_"))
    return {p.lower() for p in parts if p}


def _suggest_keys(missing: str, available: list[str], limit: int = 8) -> list[str]:
    """Suggest matching dict keys using both edit distance and token-order-insensitive overlap."""
    if not missing or not available:
        return []
    target_lower = missing.lower()
    target_tokens = _split_ident_tokens(missing)
    scored: list[tuple[float, str]] = []
    for key in available:
        k_lower = key.lower()
        k_tokens = _split_ident_tokens(key)
        seq_ratio = difflib.SequenceMatcher(None, target_lower, k_lower).ratio()
        token_score = 0.0
        if target_tokens and k_tokens:
            hits = 0.0
            for t in target_tokens:
                if t in k_tokens:
                    hits += 1.0
                elif any(kt.startswith(t) or t.startswith(kt) for kt in k_tokens if min(len(t), len(kt)) >= 2):
                    hits += 0.75
            token_score = hits / max(len(target_tokens), len(k_tokens))
        score = max(seq_ratio, token_score)
        if score >= 0.45:
            scored.append((score, key))
    scored.sort(key=lambda item: (-item[0], len(item[1]), item[1]))
    return [key for _, key in scored[:limit]]


class _JsonPathMiss(Exception):
    def __init__(self, code: str, message: str, matched_path: str, missing_segment: str, parent_node: Any):
        super().__init__(message)
        self.code = code
        self.matched_path = matched_path
        self.missing_segment = missing_segment
        self.parent_node = parent_node


def _json_path(document: Any, query: str) -> Any:
    """A deliberately small dotted path; no eval, filters or wildcards."""
    normalized = re.sub(r"\.(\d+)(?=\.|$)", r"[\1]", query.strip())
    if not _JSON_PATH.fullmatch(normalized):
        raise _JsonPathMiss(
            "INVALID_QUERY",
            "Use a dotted JSON path with optional array indices (e.g. data.stability[0].fields.Alpha_CMm).",
            "",
            query,
            document,
        )
    value = document
    matched = ""
    for name, index in re.findall(r"([A-Za-z_][\w-]*)|\[(\d+)\]", normalized):
        if name:
            if not isinstance(value, dict) or name not in value:
                raise _JsonPathMiss(
                    "INVALID_QUERY",
                    f"JSON path not found: {name}",
                    matched,
                    name,
                    value,
                )
            matched = f"{matched}.{name}" if matched else name
            value = value[name]
        else:
            position = int(index)
            if not isinstance(value, list) or position >= len(value):
                raise _JsonPathMiss(
                    "INVALID_QUERY",
                    f"JSON array index not found: [{position}]",
                    matched,
                    f"[{position}]",
                    value,
                )
            matched = f"{matched}[{position}]"
            value = value[position]
    return value


class ReportsTools:
    def get_artifact(self, ref: str) -> Artifact:
        if ref.startswith("task_"):
            raise ScopeError(
                "ARTIFACT_NOT_FOUND",
                f"'{ref}' is an engineering task ID, not a project artifact_ref.",
                "Do NOT pass task_* IDs to vsp_inspect(action='artifact'). Project ledger outputs "
                "(tradeoff, airfoil kulfan_parameters, buildup, dynamics) are returned directly by "
                "design_ledger(action='get') without an artifact_ref.",
            )
        if ref.startswith("base_"):
            raise ScopeError(
                "ARTIFACT_NOT_FOUND",
                f"'{ref}' is a frozen base snapshot ref, not a text artifact.",
                "Inspect frozen snapshots via vsp_inspect(action='candidate', candidate_ref=...) "
                "rather than action='artifact'.",
            )
        artifact = self.state.database.get_artifact(ref)
        if artifact is None or artifact.project_id != self.project_id:
            raise ScopeError(
                "ARTIFACT_NOT_FOUND",
                "That artifact is not available in this project.",
                "Use an artifact_ref explicitly returned by vsp_analyze or vsp_python (python_evidence.artifact_ref).",
            )
        return artifact

    def build_report(
        self, args: ReportBuild, *, include_historical: bool = False
    ) -> ToolResult:
        included: list[dict[str, Any]] = []
        missing: list[dict[str, str]] = []
        evidence: list[dict[str, Any]] = []
        for ref in dict.fromkeys(args.evidence_refs):
            try:
                artifact = self.get_artifact(ref)
                receipt = sweep_evidence(
                    self.state, self.project_id, artifact, include_historical=include_historical
                )
                if receipt is None:
                    raise ScopeError(
                        "INVALID_EVIDENCE",
                        "The selected artifact has no readable sweep cases.",
                        "",
                    )
            except ScopeError as error:
                missing.append({"evidence_ref": ref, "code": error.code, "reason": str(error)})
                continue
            _, record, cases, bound = receipt
            included.append(_descriptor(artifact))
            observations = [_case(row) for row in cases]
            inputs = record.get("effective_inputs")
            verified_input = bound and bool(inputs) and bool(record.get("solver_build"))
            quality = sweep_quality(observations, snapshot_bound=verified_input)
            evidence.append({
                "source": _descriptor(artifact),
                "inputs": inputs or record.get("inputs"),
                "reference": (record.get("data") or {}).get("reference") if bound else record.get("reference"),
                "recorded_case_count": len(observations),
                "snapshot_verified": bound,
                "effective_config_verified": verified_input,
                "quality": quality,
                "convergence_threshold": STANDARD_MAX_LOG10_RESIDUAL if verified_input else None,
                "recorded_cases": observations[:41],
                "cases_truncated": len(observations) > 41,
            })
        if not included:
            raise ScopeError(
                "AVAILABLE_EVIDENCE_REQUIRED",
                "No selected sweep evidence was available for a report.",
                "Choose a sweep artifact reference from vsp_analyze.",
                included=included,
                missing=missing,
            )
        report = "".join((
            "<!doctype html><html><head><meta charset='utf-8'><title>WebVSP evidence report</title></head><body>",
            "<h1>Selected WebVSP sweep evidence</h1><p>Each result identifies its evidence artifact, snapshot verification, residual threshold and sampled angles.</p>",
            "<pre>",
            html.escape(json.dumps({"evidence": evidence, "missing": missing}, ensure_ascii=False, indent=2)),
            "</pre></body></html>",
        ))
        verified = bool(evidence) and all(item["quality"]["grade"] == "verified" for item in evidence)
        artifact = self.state.artifacts.create(
            artifact_id=uuid4().hex,
            project_id=self.project_id,
            artifact_type="report_html",
            data=report.encode("utf-8"),
            metadata={
                "included": included,
                "missing": missing,
                "verified": verified,
                "scope": "explicit_evidence_refs",
            },
        )
        self.state.database.save_artifact(artifact)
        return _result(
            "Created a report from the selected sweep evidence",
            {
                **_descriptor(artifact),
                "included": included,
                "missing": missing,
                "verified": verified,
                "quality_grades": [item["quality"]["grade"] for item in evidence],
            },
            effect="committed",
        )

    def open_artifact(self, args: ArtifactGet) -> ToolResult:
        artifact = self.get_artifact(args.artifact_ref)
        data = _descriptor(artifact)
        text_types = {
            "report_html",
            "native_analysis_json",
            "native_python_json",
            "native_study_json",
            "engineering_physics_json",
            "python_script_draft",
        }
        text_suffixes = (".txt", ".csv", ".bem", ".polar", ".stab", ".lod", ".dat", ".json", ".md")
        product_name = str((artifact.metadata or {}).get("name") or getattr(artifact, "path", "") or "")
        is_text_product = (
            artifact.type in {"native_analysis_product", "native_product"}
            and product_name.lower().endswith(text_suffixes)
        )
        if (artifact.type not in text_types and not is_text_product) or artifact.size_bytes > _MAX_TEXT_BYTES:
            ignored: dict[str, Any] = {}
            if args.query is not None:
                ignored["query"] = args.query
            if args.range is not None:
                ignored["range"] = args.range.model_dump()
            return _result(
                "Artifact metadata only; no bounded text preview is available",
                {
                    **data,
                    "preview_available": False,
                    **({"ignored_preview_request": ignored} if ignored else {}),
                    "warnings": [
                        "Binary, oversized or non-text artifacts expose metadata without content. "
                        "Use the project artifact interface to open the full file."
                    ],
                    "next_action": "Use the project's download or artifact-open interface for the full file.",
                },
            )
        try:
            text = read_verified_bytes(self.state.artifacts, artifact, max_bytes=_MAX_TEXT_BYTES).decode("utf-8")
        except UnicodeError as error:
            raise ScopeError(
                "UNSUPPORTED_PREVIEW",
                "The selected artifact is not UTF-8 text.",
                "Use the project's artifact interface to open the full file.",
            ) from error
        except (ValueError, OSError) as error:
            raise ScopeError("ARTIFACT_UNAVAILABLE", str(error), "Choose an intact project artifact.") from error
        if args.query is not None:
            try:
                document = json.loads(text)
            except json.JSONDecodeError:
                q = args.query.strip()
                limits = args.range or ArtifactRange(length=4000)
                start = max(0, int(limits.start))
                length = min(8000, max(1, int(limits.length)))
                is_raw_preview = q.lower() in {"text", "content", "stdout", "preview", ""}
                if is_raw_preview:
                    target = text
                    matched_lines: int | None = None
                else:
                    hits = [line for line in text.splitlines() if q.lower() in line.lower()]
                    target = "\n".join(hits)
                    matched_lines = len(hits)
                if start > len(target):
                    raise ScopeError(
                        "INVALID_RANGE",
                        "The range starts after the end of the artifact.",
                        "Use an offset between zero and the reported total character count.",
                        total_chars=len(target),
                    ) from None
                end = min(start + length, len(target))
                excerpt = target[start:end]
                next_start = end if end < len(target) else None
                payload_out: dict[str, Any] = {
                    **data,
                    "preview_available": True,
                    "query": args.query,
                    "content": excerpt,
                    "start": start,
                    "end": end,
                    "next_start": next_start,
                    "truncated": next_start is not None,
                    "total_chars": len(target),
                }
                if matched_lines is not None:
                    payload_out["matched_lines"] = matched_lines
                    payload_out["source_total_chars"] = len(text)
                return _result(
                    "Read bounded text preview of native product artifact",
                    payload_out,
                )
            try:
                value = _json_path(document, args.query)
            except _JsonPathMiss as miss:
                top_keys = [str(k) for k in list(document)[:40]] if isinstance(document, dict) else []
                parent = miss.parent_node
                parent_label = miss.matched_path or "<root>"
                if isinstance(parent, dict):
                    avail_keys = [str(k) for k in list(parent)[:80]]
                    suggestions = _suggest_keys(miss.missing_segment, avail_keys)
                    parent_text = json.dumps(parent, ensure_ascii=False, default=str)
                    preview = parent_text[:3000]
                    truncated = len(parent_text) > len(preview)
                elif isinstance(parent, list):
                    avail_keys = []
                    suggestions = []
                    parent_text = json.dumps(parent[:3], ensure_ascii=False, default=str)
                    preview = parent_text[:3000]
                    truncated = len(parent) > 3 or len(parent_text) > len(preview)
                else:
                    avail_keys = top_keys
                    suggestions = []
                    preview = text[:2000]
                    truncated = len(text) > len(preview)
                dym_clause = f"; did you mean: {', '.join(suggestions[:4])}?" if suggestions else ""
                next_hint = (
                    f"Use the parent content above directly or query '{miss.matched_path}.{suggestions[0]}' "
                    f"(if nested) — do NOT repeat missing path '{args.query}'."
                    if suggestions and miss.matched_path
                    else (
                        f"Use available_keys / content at '{parent_label}' directly — "
                        f"do NOT repeat missing path '{args.query}'."
                    )
                )
                return _result(
                    f"JSON path '{args.query}' not found at '{parent_label}' (missing '{miss.missing_segment}'{dym_clause}); returned parent keys and preview",
                    {
                        **data,
                        "query": args.query,
                        "query_available": False,
                        "query_error": miss.code,
                        "matched_path": parent_label,
                        "missing_segment": miss.missing_segment,
                        "available_keys": avail_keys,
                        **({"did_you_mean": suggestions} if suggestions else {}),
                        **({"array_length": len(parent)} if isinstance(parent, list) else {}),
                        "available_top_level_keys": top_keys,
                        "content": preview,
                        "truncated": truncated,
                        "next_action": next_hint,
                    },
                )
            text = json.dumps(value, ensure_ascii=False, default=str)
            data = {**data, "query": args.query, "query_type": type(value).__name__}
        default_len = 8000 if (args.query is not None or artifact.type == "python_script_draft") else 2000
        limits = args.range or ArtifactRange(length=default_len)
        if limits.line_start is not None:
            all_lines = text.splitlines()
            total_lines = len(all_lines)
            if limits.line_start > max(1, total_lines):
                raise ScopeError(
                    "INVALID_RANGE",
                    f"line_start={limits.line_start} exceeds total_lines={total_lines}.",
                    f"Use line_start between 1 and {max(1, total_lines)}.",
                    total_lines=total_lines,
                )
            count = limits.line_count or 80
            lo_idx = limits.line_start - 1
            hi_idx = min(lo_idx + count, total_lines)
            sliced = "\n".join(f"L{i + 1}: {all_lines[i]}" for i in range(lo_idx, hi_idx))
            if len(sliced) > 8000:
                sliced = sliced[:8000]
            return _result(
                "Read project artifact lines",
                {
                    **data,
                    "content": sliced,
                    "line_start": limits.line_start,
                    "line_end": hi_idx,
                    "total_lines": total_lines,
                    "next_line_start": (hi_idx + 1) if hi_idx < total_lines else None,
                    "preview_available": True,
                    "media_type": "text/plain" if artifact.type == "python_script_draft" else "application/json",
                },
            )
        start = limits.start
        if start > len(text):
            raise ScopeError(
                "INVALID_RANGE",
                "The range starts after the end of the artifact.",
                "Use an offset between zero and the reported total character count.",
                total_chars=len(text),
            )
        end = min(start + limits.length, len(text))
        return _result(
            "Read project artifact text" if args.query is None else "Read project artifact JSON path",
            {
                **data,
                "content": text[start:end],
                "start": start,
                "end": end,
                "total_chars": len(text),
                "next_start": end if end < len(text) else None,
                "preview_available": True,
                "media_type": "text/html" if artifact.type == "report_html" else "application/json",
                "range": {
                    "start": start,
                    "length": limits.length,
                    "returned_chars": end - start,
                },
            },
        )
