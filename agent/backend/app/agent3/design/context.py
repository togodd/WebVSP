"""Context operations for design tools."""

from __future__ import annotations

import base64
import hashlib
from typing import Any
from uuid import uuid4

from pydantic import BaseModel, ValidationError

from app.agent3.tools import ToolError
from app.compute.host import Cancelled
from app.domain.schemas import Artifact

from .common import ScopeError
from .limits import _BASE_TYPE, _CANDIDATE_TYPE, _MAX_BYTES, _SHA256
from .live_contracts import BrowserModel
from .validation import _invalid_host


class ContextTools:
    def browser(
        self,
        api: str,
        args: dict[str, Any],
        schema: type[BaseModel],
        *,
        mutates: bool = False,
    ):
        from .error_detail import bounded_error_detail
        executor = self.runtime.executor
        offline_ok = getattr(executor, "handles_offline", lambda *_a: False)(api, args)
        if not offline_ok and (
            not getattr(self.runtime, "_browser_session", None)
            or not getattr(self.runtime, "_browser_run", None)
        ):
            if getattr(executor, "native", None) is not None and getattr(executor, "mode", None) in {"native", "auto"}:
                raise ScopeError(
                    "NATIVE_WORKER_UNAVAILABLE",
                    "Native OpenVSP sidecar is unreachable or does not support this operation.",
                    "Check the native-worker sidecar health or connect a live WebVSP browser tab.",
                )
            raise ScopeError(
                "BROWSER_UNAVAILABLE",
                "No live WebVSP browser tab is bound to this headless run.",
                "Use isolated native tools (vsp_python, vsp_edit, vsp_render, vsp_analyze, workspace save_candidate).",
            )
        effect = "unknown" if mutates else "no_change"
        try:
            if api == "python":
                result = executor.run_python(args)
            elif api == "native_analysis":
                result = executor.run_analysis(args)
            elif api == "render_views":
                result = executor.render_views(args)
            elif api in {"candidate_create", "candidate_apply", "blank_base"}:
                result = executor.apply_patch(api, args)
            else:
                result = executor.inspect(api, args)
        except Cancelled:
            raise
        except ToolError as error:
            data = error.data
            state = data.get("effect_state", effect)
            code = data.get("code", "BROWSER_TOOL_FAILED")
            action = data.get(
                "next_action",
                "inspect_original_tab" if state == "unknown" else "reconnect_browser",
            )
            raise ScopeError(
                code,
                bounded_error_detail(error),
                action,
                effect=state,
                retryable=state == "no_change"
                and code in {"HOST_OFFLINE", "HOST_TIMEOUT"},
                **({"diagnostic": data["diagnostic"]} if isinstance(data.get("diagnostic"), dict) else {}),
            ) from error
        except Exception as error:
            detail = (
                bounded_error_detail(error, 300) if str(error) else "No confirmed browser response."
            )
            raise ScopeError(
                "OUTCOME_UNKNOWN" if mutates else "BROWSER_TOOL_FAILED",
                detail,
                "Inspect the live model before retrying."
                if mutates
                else "Reopen this conversation in the WebVSP tab, then retry.",
                effect=effect,
            ) from error
        if isinstance(result, dict) and result.get("ok") is False:
            code = str(result.get("code", "BROWSER_TOOL_FAILED"))[:64]
            if result.get("effect_state") == "no_change":
                effect = "no_change"
            message = bounded_error_detail(
                result.get("message", "The browser could not complete the request.")
            )
            if (
                "Sweep_Location equal to Sec_Sweep_Location" in message
                or "PARAMETER_CONSTRAINT" in message
            ):
                raise ScopeError(
                    "PARAMETER_CONSTRAINT",
                    message,
                    "Sweep_Location and Sec_Sweep_Location must differ (0=leading edge, 1=trailing edge). "
                    "Inspect both current values; change the conflicting input. A new snapshot or identical retry will not fix this.",
                    effect=effect,
                )
            structured = {
                key: result[key] for key in (
                    "stage", "retryable", "solver_launches", "solver_usage_verified",
                    "analysis_launches", "analysis_usage_verified",
                    "python_executions", "python_usage_verified", "diagnostic",
                ) if key in result
            }
            if isinstance(result.get("trace"), str) and result["trace"].strip():
                diag = structured.get("diagnostic")
                if not isinstance(diag, dict):
                    structured["diagnostic"] = {"trace": result["trace"].strip()[-600:]}
                elif "traceback" not in diag and "trace" not in diag:
                    structured["diagnostic"] = {**diag, "trace": result["trace"].strip()[-600:]}
            diag_obj = structured.get("diagnostic")
            if isinstance(diag_obj, dict):
                log_tail = str(diag_obj.get("solver_log_tail") or "").strip()
                if log_tail and "solver_log_tail" not in message and code.startswith("VSPAERO"):
                    lines = [ln.strip() for ln in log_tail.splitlines() if ln.strip()]
                    hard = [
                        ln for ln in lines
                        if any(tok in ln.lower() for tok in ("error code:", "fatal", "error:", "exception", "nan", "invalid", "failed", "cannot"))
                    ]
                    warns = [ln for ln in lines if "warning:" in ln.lower() and ln not in hard]
                    hot = (hard[-3:] + warns[-1:])[:3]
                    if hot:
                        picked = list(dict.fromkeys(hot + lines[-2:]))
                        tail_line = " | ".join(picked)[:320]
                    else:
                        tail_line = " | ".join(lines[-3:])[-320:]
                    if tail_line:
                        message = bounded_error_detail(f"{message} [solver log: {tail_line}]", 620)
            if api in {'python', 'study'} and effect == 'no_change' and type(result.get('solver_launches')) is int \
                    and 0 <= result['solver_launches'] <= 40:
                structured.setdefault('solver_launches', result['solver_launches'])
                structured.setdefault('solver_usage_verified', True)
            default_next = (
                "Take a fresh snapshot and re-run against the updated snapshot_ref."
                if code == "STALE_BASE"
                else "Inspect the error message and diagnostic fields above and fix the offending arguments, script line, or model geometry before retrying."
            )
            raise ScopeError(
                code,
                message,
                "Inspect the live model; do not retry an uncertain apply."
                if effect == "unknown"
                else result.get("next_action") or default_next,
                effect=effect,
                **structured,
            )
        try:
            return schema.model_validate(result)
        except ValidationError as error:
            # Name the offending fields: "not a valid receipt" alone hides whether the
            # page or the request is wrong, and the caller cannot fix what it cannot see.
            detail = "; ".join(
                f"{'.'.join(map(str, item['loc'])) or 'receipt'}: {item['msg']}"
                for item in error.errors(include_input=False, include_url=False)[:4]
            )
            raise _invalid_host(effect, detail=detail) from error

    def project_artifact(self, ref: str, kind: str) -> Artifact:
        item = self.state.database.get_artifact(ref)
        if item is None or item.project_id != self.project_id or item.type != kind:
            # A label such as "v1_baseline" is not a reference. Resolve it when it is
            # unambiguous instead of failing with a message the caller cannot act on.
            wanted = item is None and kind == _CANDIDATE_TYPE and str(ref).strip().casefold()
            if wanted:
                all_matches = [
                    candidate
                    for candidate in self.state.database.list_artifacts(self.project_id)
                    if candidate.project_id == self.project_id
                    and candidate.type == kind
                    and str((candidate.metadata or {}).get("label") or "").casefold()
                    == wanted
                ]
                active_tid = getattr(self.runtime, "_thread_id", None)
                thread_matches = (
                    [c for c in all_matches if (c.metadata or {}).get("thread_id") == active_tid]
                    if active_tid
                    else []
                )
                matches = thread_matches or all_matches
                if len(matches) == 1:
                    return matches[0]
                if len(matches) > 1:
                    raise ScopeError(
                        "AMBIGUOUS_REFERENCE",
                        f"Several candidates are labelled {ref}.",
                        "Pass the exact candidate_ref from <working_set> or vsp_inspect(action='candidates'), not the label.",
                    )
            raise ScopeError(
                "DESIGN_NOT_FOUND",
                "That snapshot or candidate is not in this project.",
                "Use the candidate_ref from <working_set>, base_ref from workspace(action='freeze_live'), or build from snapshot_ref='blank'.",
            )
        return item

    def project_snapshot(self, ref: str) -> Artifact:
        """A base or candidate snapshot: both are frozen .vsp3 bytes and read-only."""
        item = self.state.database.get_artifact(str(ref))
        if (
            item is not None
            and item.project_id == self.project_id
            and item.type in {_BASE_TYPE, _CANDIDATE_TYPE}
        ):
            return item
        try:
            return self.project_artifact(ref, _CANDIDATE_TYPE)
        except ScopeError as error:
            if error.code == "AMBIGUOUS_REFERENCE":
                raise
            raise ScopeError(
                "DESIGN_NOT_FOUND",
                "That snapshot or candidate is not in this project.",
                "Use the base_ref from workspace(action='freeze_live') or a candidate_ref from vsp_inspect(action='candidates').",
            ) from error

    def snapshot_label(self, item: Artifact) -> str:
        return str(
            item.metadata.get("label") or item.metadata.get("model_name") or item.id[:8]
        )

    def candidate_role(self, item: Artifact) -> str:
        """The frozen base is the baseline; a built candidate is a variant of it.

        A candidate with no `derived_from` is still derived from its `base_ref` by its
        operations, so it is not the original baseline merely because its lineage field
        is empty. Only an explicit `role: baseline` can override this.
        """
        explicit = (item.metadata or {}).get("role")
        if explicit in {"baseline", "improvement"}:
            return explicit
        return "baseline" if item.type == _BASE_TYPE else "improvement"

    def apply_binding(self, base: Artifact, mode: str) -> dict[str, Any]:
        identity = base.metadata.get("identity") or {}
        return {
            "apply_mode": mode,
            "base_sha256": base.content_hash,
            "base_epoch": identity.get("modelEpoch"),
            "base_session": identity.get("sessionId"),
            "base_revision": base.metadata.get("base_revision", 0),
        }

    def candidate_summary(self, item: Artifact) -> dict[str, Any]:
        metadata = item.metadata or {}
        return {
            "candidate_ref": item.id,
            "label": self.snapshot_label(item),
            "role": self.candidate_role(item),
            "apply_mode": metadata.get("apply_mode", "full_model"),
            "derived_from": metadata.get("derived_from"),
            "snapshot_sha256": item.content_hash,
            **({"totals": metadata["totals"]} if metadata.get("totals") else {}),
        }

    def payload(self, item: Artifact, *, api: str | None = None) -> dict[str, str]:
        if (
            not _SHA256.fullmatch(item.content_hash)
            or not 0 < item.size_bytes <= _MAX_BYTES
        ):
            raise ScopeError(
                "SNAPSHOT_UNAVAILABLE",
                "Invalid snapshot artifact.",
                "Capture a fresh model snapshot.",
            )
        executor = getattr(self.runtime, "executor", None)
        has_snapshot = getattr(executor, "has_snapshot", None)
        cached = False
        if callable(has_snapshot):
            try:
                cached = bool(has_snapshot(item.content_hash, api)) if api is not None else bool(has_snapshot(item.content_hash))
            except TypeError:
                cached = bool(has_snapshot(item.content_hash))
        if cached or item.size_bytes > 3 * 1024 * 1024:
            # Handle reuse avoids redundant disk read and multi-MB base64 transfer;
            # on cache miss the executor hydrates or streams from project artifact storage.
            return {"snapshot_sha256": item.content_hash, "snapshot_artifact": item.id}
        try:
            data = self.state.artifacts.read_bytes(item.content_hash)
        except OSError as error:
            raise ScopeError(
                "SNAPSHOT_UNAVAILABLE",
                "Snapshot bytes are unavailable.",
                "Capture a fresh model snapshot.",
            ) from error
        if (
            len(data) != item.size_bytes
            or hashlib.sha256(data).hexdigest() != item.content_hash
        ):
            raise ScopeError(
                "SNAPSHOT_UNAVAILABLE",
                "Snapshot bytes failed integrity verification.",
                "Capture a fresh model snapshot.",
            )
        return {
            "snapshot_sha256": item.content_hash,
            "snapshot_base64": base64.b64encode(data).decode("ascii"),
        }

    def live_model(self):
        if not getattr(self.runtime, "_browser_session", None) or not getattr(
            self.runtime, "_browser_run", None
        ):
            raise ScopeError(
                "BROWSER_UNAVAILABLE",
                "No live WebVSP browser tab is bound to this headless run.",
                "Use isolated candidate tools (workspace freeze_blank, vsp_python, vsp_inspect candidate).",
            )
        result = self.runtime.browser_call("engineering_model_inspect", {})
        try:
            return BrowserModel.model_validate(result)
        except ValidationError as error:
            raise ScopeError(
                "INVALID_HOST_RESPONSE",
                "The browser returned an invalid model hierarchy.",
                "Reconnect WebVSP and inspect the model again.",
            ) from error

    def save(
        self, kind: str, data: bytes, meta: dict[str, Any], parent: str | None = None
    ) -> Artifact:
        ref = ("base_" if kind == _BASE_TYPE else "") + uuid4().hex
        tid = getattr(self.runtime, "_thread_id", None)
        stamped_meta = {**meta, "thread_id": tid} if (tid and "thread_id" not in meta) else meta
        artifact = self.state.artifacts.create(
            artifact_id=ref,
            project_id=self.project_id,
            artifact_type=kind,
            data=data,
            metadata=stamped_meta,
            parent_artifact_id=parent,
        )
        return self.state.database.save_artifact(artifact)
