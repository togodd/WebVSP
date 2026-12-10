"""Operations operations for design tools."""

from __future__ import annotations

import base64
import binascii
import hashlib
from tempfile import SpooledTemporaryFile
from typing import Any

from app.agent3.models import ToolResult

from .common import ScopeError, _bind_model, _descriptor, _result
from .limits import _BASE_TYPE, _CANDIDATE_TYPE, _MAX_BYTES
from .operation_schemas import Snapshot
from .receipt_schemas import BuiltSnapshot, NativeSnapshot, SnapshotChunk
from .request_schemas import BlankBase, EditComponent, NewBase
from .validation import _archive_candidate, _decode, _invalid_host, _verify_readback

_SNAPSHOT_CHUNK = 1024 * 1024


class OperationsTools:
    def _snapshot_bytes(self, receipt: Any) -> bytes:
        """Inline bytes for small receipts; bounded page reads for large ones."""
        encoded = getattr(receipt, "snapshot_base64", None)
        if encoded:
            return _decode(encoded, receipt.snapshot_sha256)
        digest = receipt.snapshot_sha256
        size = getattr(receipt, "snapshot_size", None)
        if not isinstance(size, int) or not 0 < size <= _MAX_BYTES:
            raise _invalid_host()
        try:
            existing = self.state.artifacts.read_bytes(digest)
        except OSError:
            existing = None
        if existing is not None and len(existing) == size and hashlib.sha256(existing).hexdigest() == digest:
            return existing
        hasher = hashlib.sha256()
        offset = 0
        # Spill large transfers to a temporary file instead of retaining every
        # base64 chunk and another full concatenation in the Agent runtime.
        with SpooledTemporaryFile(max_size=_SNAPSHOT_CHUNK) as output:
            while offset < size:
                length = min(_SNAPSHOT_CHUNK, size - offset)
                reply = self.browser("snapshot_read", {
                    "snapshot_sha256": digest, "offset": offset, "length": length,
                }, SnapshotChunk)
                if reply.size != size or len(reply.data_base64) > 4 * ((length + 2) // 3):
                    raise _invalid_host()
                try:
                    chunk = base64.b64decode(reply.data_base64, validate=True)
                except (ValueError, binascii.Error) as error:
                    raise _invalid_host() from error
                if len(chunk) != length or reply.eof != (offset + length == size):
                    raise _invalid_host()
                hasher.update(chunk)
                output.write(chunk)
                offset += length
            if hasher.hexdigest() != digest:
                raise _invalid_host()
            output.seek(0)
            return output.read()


    def snapshot(self, args: Snapshot) -> ToolResult:
        # The browser adapter captures the native file and checks identity + revision
        # before and after capture; the model_ref is validated before storing bytes.
        receipt: NativeSnapshot = self.browser("snapshot", {}, NativeSnapshot)
        if (
            receipt.identity.sessionId != receipt.context.sessionId
            or receipt.identity.sessionId != self.runtime._browser_session
        ):
            raise _invalid_host()
        bound_ref = _bind_model(self.project_id, receipt.identity)
        if args.model_ref is not None and args.model_ref != bound_ref:
            raise ScopeError(
                "STALE_MODEL",
                "The model reference no longer identifies the bound tab's model.",
                "Call vsp_inspect(action=live), then workspace(action=freeze_live) again.",
            )
        result = {
            "base_revision": receipt.context.engineRevision,
            "model_ref": bound_ref,
            "model_name": receipt.model_name,
            **({"label": args.name} if args.name else {}),
            "geometry_count": receipt.geometry_count,
            "geometry_types": receipt.geometry_types,
        }
        model = self.live_model()
        if (
            model.identity != receipt.identity
            or model.context.engineRevision != receipt.context.engineRevision
        ):
            raise ScopeError(
                "STALE_MODEL",
                "The model changed between snapshot and geometry signature capture.",
                "Read the model again and take a new isolated snapshot.",
            )
        result["geometry_ids"] = [geom.id for geom in model.geometries]
        result["geometries"] = [
            {
                "id": geom.id,
                "name": geom.name,
                "type": geom.type,
                "parent_id": geom.parentId,
                "children": geom.childIds[:32],
            }
            for geom in model.geometries[:128]
        ]
        item = self.save(
            _BASE_TYPE,
            self._snapshot_bytes(receipt),
            {
                **result,
                "identity": receipt.identity.model_dump(),
            },
        )
        return _result(
            "Captured an isolated design base; the live model is unchanged",
            {
                **result,
                "base_ref": item.id,
                "snapshot_sha256": item.content_hash,
            },
            effect="committed",
        )

    def new_base(self, args: NewBase) -> ToolResult:
        """A genuinely empty native base, independent of the tab's current model."""
        receipt: BlankBase = self.browser("blank_base", {}, BlankBase)
        data = self._snapshot_bytes(receipt)
        description = {
            "source": "blank",
            "base_revision": 0,
            "model_ref": "blank",
            "model_name": args.name or "New model",
            "geometry_count": 0,
            "geometry_types": receipt.geometry_types,
            "identity": None,
        }
        item = self.save(_BASE_TYPE, data, description)
        return _result(
            "Created an empty isolated design base; the tab's current model was not read or changed",
            {
                "base_ref": item.id,
                "source": "blank",
                "snapshot_sha256": item.content_hash,
                "geometry_count": 0,
                "geometry_types": receipt.geometry_types,
                "hint": "Build candidates from this base_ref; promote the chosen one with workspace(action='apply_live') to create the new model.",
            },
            effect="committed",
        )

    def edit(self, args: EditComponent) -> ToolResult:
        """Apply an atomic patch with native previous and effective values."""
        item = self.project_snapshot(args.candidate_ref)
        is_base = item.type == _BASE_TYPE
        base = item if is_base else self.project_artifact(item.metadata["base_ref"], _BASE_TYPE)
        patch = bool(base.metadata.get("identity")) if is_base else item.metadata.get("apply_mode") == "patch_edit"
        operations = [op.model_dump(exclude_none=True) for op in args.operations]
        built: BuiltSnapshot = self.browser(
            "candidate_create",
            {
                **self.payload(item),
                "model_name": item.metadata.get("model_name") or "candidate",
                "operations": operations,
                "label": args.label or item.metadata.get("label"),
            },
            BuiltSnapshot,
        )
        _verify_readback(args.operations, built.readback)
        if built.geometry_count != item.metadata["geometry_count"]:
            raise _invalid_host()
        data = self._snapshot_bytes(built)
        if built.snapshot_sha256 == item.content_hash:
            # Say what this means, not what was skipped: the candidate already IS the
            # requested state, so the next step is analysis or saving, not another edit.
            return _result(
                f"Candidate {item.id[:8]} already had the requested values; no new version was created",
                {
                    "candidate_ref": item.id,
                    "snapshot_sha256": item.content_hash,
                    "artifact": _descriptor(item),
                    "analysis_status": "not_run",
                    "changed": False,
                    "no_change": True,
                    "no_new_version": True,
                    "already_at_value": built.already_at_value or [],
                    "hint": "Continue from this candidate with analysis, comparison, saving, or a genuinely different edit.",
                },
            )
        adv_link_count = int((built.configuration_counts or {}).get("adv_links") or 0)
        has_adv_links = bool(built.adv_link_readback) or adv_link_count > 0
        # Carry forward geometries metadata (updating renamed parts) so working_set_brief
        # never loses active_geometries after a vsp_edit turn.
        prior_geoms = item.metadata.get("geometries")
        carried_geoms = None
        if isinstance(prior_geoms, list):
            renames = {
                str((op.get("target") or {}).get("geometry_id") or ""): str(op.get("name"))
                for op in operations
                if isinstance(op, dict) and op.get("kind") == "rename_geometry" and op.get("name")
            }
            carried_geoms = [
                ({**g, "name": renames[g["id"]]} if isinstance(g, dict) and g.get("id") in renames else dict(g))
                if isinstance(g, dict)
                else g
                for g in prior_geoms
            ]
        prior_script_ref = item.metadata.get("script_ref") or item.metadata.get("script_diverged_from")
        description = {
            "base_ref": base.id,
            "parent_candidate_id": item.id,
            **({"derived_from": item.id} if not is_base else {}),
            **({"decision_note": args.decision_note} if args.decision_note else {}),
            **self.apply_binding(base, "patch_edit" if patch else "full_model"),
            "model_ref": item.metadata.get("model_ref"),
            "label": args.label,
            "geometry_count": built.geometry_count,
            **({"geometries": carried_geoms} if carried_geoms is not None else {}),
            **({"script_diverged_from": prior_script_ref} if prior_script_ref else {}),
            "operations": operations,
            **(
                {"totals": [entry.model_dump() for entry in built.totals]}
                if built.totals
                else {}
            ),
            **(
                {"planform": [entry.model_dump() for entry in built.planform]}
                if built.planform
                else {}
            ),
            **({"has_adv_links": True} if has_adv_links else {}),
            **({"adv_link_readback": built.adv_link_readback} if built.adv_link_readback else {}),
            **({"configuration_counts": built.configuration_counts} if built.configuration_counts else {}),
            "readback": [
                entry.model_dump(exclude_none=True) for entry in built.readback
            ],
        }
        created = self.save(_CANDIDATE_TYPE, data, description, item.id)
        archived = _archive_candidate(
            self.runtime, created, data, args.label or item.metadata.get("label"), project_id=self.project_id
        )
        recomputed = [
            {
                "name": parameter.name,
                "requested": parameter.requested,
                "effective": parameter.actual,
                "geometry_id": entry.geometry_id,
            }
            for entry in built.readback
            for parameter in (entry.parameters or [])
            if parameter.recomputed
        ]
        drifted = [item.model_dump() for item in built.changed_after_write]
        return _result(
            "Edited the candidate in an isolated engine; a new version was stored"
            + (
                f"; {len(drifted)} value(s) changed after being written"
                if drifted
                else ""
            )
,
            {
                **description,
                "candidate_ref": created.id,
                "snapshot_sha256": created.content_hash,
                "artifact": _descriptor(created),
                "analysis_status": "not_run",
                "changed": True,
                **archived,
                **(
                    {
                        "script_divergence_note": (
                            f"This vsp_edit candidate now diverges from earlier script_ref='{prior_script_ref}'; "
                            "continue with vsp_edit or inspect before scripting so you do not overwrite these edits."
                        )
                    }
                    if prior_script_ref
                    else {}
                ),
                **({"warnings": built.warnings} if built.warnings else {}),
                **(
                    {"planform": [item.model_dump() for item in built.planform]}
                    if built.planform
                    else {}
                ),
                **(
                    {"totals": [item.model_dump() for item in built.totals]}
                    if built.totals
                    else {}
                ),
                **({"adv_link_readback": built.adv_link_readback} if built.adv_link_readback else {}),
                **({"configuration_counts": built.configuration_counts} if built.configuration_counts else {}),
                **({"recomputed_parameters": recomputed} if recomputed else {}),
                **(
                    {
                        "changed_after_write": drifted,
                        "changed_hint": "A later operation or driver rewrote these after they were set; report the effective values.",
                    }
                    if drifted
                    else {}
                ),
            },
            effect="committed",
        )
