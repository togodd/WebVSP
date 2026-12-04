"""Operations operations for design tools."""

from __future__ import annotations

import base64
import binascii
import hashlib
from typing import Any
from tempfile import SpooledTemporaryFile

from app.agent3.engineering_tools import (
    ScopeError,
    _bind_model,
    _descriptor,
    _failure,
    _result,
)


from app.agent3.models import ToolResult


from app.agent3.design.contracts import (
    _BASE_TYPE,
    _CANDIDATE_TYPE,
    _MAX_BYTES,
    Snapshot,
    ExistingTarget,
    NewTarget,
    NamedTarget,
    ParameterId,
    AddGeometry,
    SetParameter,
    DeleteGeometry,
    CreateCandidate,
    EditComponent,
    NewBase,
    BlankBase,
    NativeSnapshot,
    SnapshotChunk,
    BuiltSnapshot,
    _invalid_host,
    _decode,
    _verify_readback,
    _archive_candidate,
)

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
        if args.model_ref != _bind_model(self.project_id, receipt.identity):
            raise ScopeError(
                "STALE_MODEL",
                "The model reference no longer identifies the bound tab's model.",
                "Call vsp_inspect(action=live), then vsp_base(action=live) again.",
            )
        result = {
            "base_revision": receipt.context.engineRevision,
            "model_ref": args.model_ref,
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

    def create(self, args: CreateCandidate, *, edit: bool = False) -> ToolResult:
        base = self.project_artifact(args.base_ref, _BASE_TYPE)
        metadata = base.metadata or {}
        hierarchy = metadata.get("geometries")
        existing_ids = set(metadata.get("geometry_ids", []))
        additions: set[str] = set()
        for index, op in enumerate(args.operations):
            target = getattr(op, "target", None)
            if isinstance(target, NamedTarget) and isinstance(hierarchy, list):
                requested = target.name.casefold()
                base_matches = [
                    geometry
                    for geometry in hierarchy
                    if str(geometry.get("name") or "").casefold() == requested
                ]
                already_added = requested in {name.casefold() for name in additions}
                if (
                    len(base_matches) > 1
                    or already_added
                    and not any(
                        isinstance(x, AddGeometry)
                        and str(x.name or "").casefold() == requested
                        for x in args.operations[:index]
                    )
                ):
                    return _failure(
                        ScopeError(
                            "AMBIGUOUS_TARGET",
                            f"More than one geometry is named {target.name}.",
                            "Read the hierarchy and use the selected geometry_id; do not select by name.",
                        )
                    )
                if len(base_matches) == 0 and not already_added:
                    return _failure(
                        ScopeError(
                            "TARGET_NOT_FOUND",
                            f"No geometry is named {target.name} in the frozen model.",
                            "Inspect the frozen model and pass a geometry_id or a preceding local add_geometry ref.",
                        )
                    )
            if isinstance(op, AddGeometry) and op.name:
                additions.add(op.name)
            if isinstance(op, SetParameter) and isinstance(op.parameter, ParameterId):
                # A ref names one parameter in one model build. It cannot belong to a part
                # this same candidate creates, and an explicit geometry must be a part of
                # the frozen base. A unique name is resolved by the page within that part.
                if isinstance(target, NewTarget) or (
                    isinstance(target, ExistingTarget)
                    and existing_ids
                    and target.geometry_id not in existing_ids
                ):
                    return _failure(
                        ScopeError(
                            "PARAMETER_REF_OUT_OF_SCOPE",
                            "A parameter_ref can only address an existing geometry of the frozen model.",
                            "Re-inspect that part and use its returned parameter_ref with its geometry_id; "
                            "for a part created in this build, address the parameter by name and group.",
                        )
                    )
        operations = [op.model_dump(exclude_none=True) for op in args.operations]
        built: BuiltSnapshot = self.browser(
            "candidate_create",
            {
                **self.payload(base),
                "model_name": base.metadata["model_name"],
                "operations": operations,
                "label": args.label,
            },
            BuiltSnapshot,
        )
        _verify_readback(args.operations, built.readback)
        expected_count = (
            base.metadata["geometry_count"]
            + sum(isinstance(op, AddGeometry) for op in args.operations)
            - sum(isinstance(op, DeleteGeometry) for op in args.operations)
        )
        if built.geometry_count != expected_count:
            raise _invalid_host(
                detail=f"geometry count {built.geometry_count}, expected {expected_count}"
            )
        data = self._snapshot_bytes(built)
        if built.snapshot_sha256 == base.content_hash:
            raise ScopeError(
                "NO_DESIGN_CHANGE",
                "The isolated operations did not change the captured model.",
                "Choose a changed value or use vsp_analyze on the unchanged snapshot.",
            )
        # Creating the same geometry twice adds a duplicate wing to the project and makes
        # the next round slower. Point at the candidate that already holds this result.
        existing = next(
            (
                item
                for item in self.state.database.list_artifacts(self.project_id)
                if item.project_id == self.project_id
                and item.type == _CANDIDATE_TYPE
                and item.content_hash == built.snapshot_sha256
            ),
            None,
        )
        if existing is not None:
            raise ScopeError(
                "DUPLICATE_CANDIDATE",
                f"Candidate {existing.id[:8]} already holds exactly this geometry; a second copy was not stored.",
                f"Iterate on that candidate with vsp_design(action='edit', candidate_ref='{existing.id}', ...) "
                "instead of rebuilding from the base. Create again only for a genuinely different layout, "
                "and then change more than a label.",
            )
        description = {
            "base_ref": base.id,
            **self.apply_binding(base, "patch_edit" if edit and base.metadata.get("identity") else "full_model"),
            "model_ref": base.metadata["model_ref"],
            "label": args.label,
            "geometry_count": built.geometry_count,
            "operations": operations,
            **(
                {"totals": [item.model_dump() for item in built.totals]}
                if built.totals
                else {}
            ),
            **(
                {"planform": [item.model_dump() for item in built.planform]}
                if built.planform
                else {}
            ),
            "readback": [item.model_dump(exclude_none=True) for item in built.readback],
        }
        item = self.save(_CANDIDATE_TYPE, data, description, base.id)
        archived = _archive_candidate(self.runtime, item, data, args.label)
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
            "Built and checked a native candidate in an isolated OpenVSP engine; no solver run or live edits"
            + (
                f"; OpenVSP recomputed {len(recomputed)} derived value(s)"
                if recomputed
                else ""
            )
            + (
                f"; {len(drifted)} value(s) changed after being written"
                if drifted
                else ""
            ),
            {
                **description,
                "candidate_ref": item.id,
                "snapshot_sha256": item.content_hash,
                "artifact": _descriptor(item),
                "analysis_status": "not_run",
                **archived,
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
                "keep_this_version": f"workspace(action='save_candidate', candidate_ref='{item.id}', "
                f"path='<project>/{item.metadata.get('label') or item.id[:8]}.vsp3')",
                **(
                    {
                        "recomputed_parameters": recomputed,
                        "recomputed_hint": "These values are derived in the current driver selection; change the "
                        "driving parameter, or accept the effective values explicitly.",
                    }
                    if recomputed
                    else {}
                ),
                **(
                    {
                        "changed_after_write": drifted,
                        "changed_hint": "A later operation or driver rewrote these after they were set; inspect the "
                        "candidate and report the effective values.",
                    }
                    if drifted
                    else {}
                ),
                **(
                    {
                        "changed_after_write_airfoil": [
                            item.model_dump()
                            for item in built.changed_after_write_airfoil
                        ]
                    }
                    if built.changed_after_write_airfoil
                    else {}
                ),
            },
            effect="committed",
        )

    def edit(self, args: EditComponent) -> ToolResult:
        """Apply parameter/airfoil changes on top of an existing candidate."""
        item = self.project_snapshot(args.candidate_ref)
        if item.type == _BASE_TYPE:
            return self.create(CreateCandidate(base_ref=item.id, operations=args.operations, label=args.label), edit=True)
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
        expected = (
            item.metadata["geometry_count"]
            + sum(isinstance(op, AddGeometry) for op in args.operations)
            - sum(isinstance(op, DeleteGeometry) for op in args.operations)
        )
        if built.geometry_count != expected:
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
        description = {
            "base_ref": item.metadata["base_ref"],
            "derived_from": item.id,
            **self.apply_binding(
                self.project_artifact(item.metadata["base_ref"], _BASE_TYPE),
                "patch_edit" if item.metadata.get("apply_mode") == "patch_edit" else "full_model",
            ),
            "model_ref": item.metadata.get("model_ref"),
            "label": args.label,
            "geometry_count": built.geometry_count,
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
            "readback": [
                entry.model_dump(exclude_none=True) for entry in built.readback
            ],
        }
        created = self.save(_CANDIDATE_TYPE, data, description, item.id)
        archived = _archive_candidate(
            self.runtime, created, data, args.label or item.metadata.get("label")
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
        airfoil_drift = [
            item.model_dump() for item in built.changed_after_write_airfoil
        ]
        return _result(
            "Edited the candidate in an isolated engine; a new version was stored"
            + (
                f"; {len(drifted)} value(s) changed after being written"
                if drifted
                else ""
            )
            + (
                f"; {len(airfoil_drift)} airfoil value(s) changed after being written"
                if airfoil_drift
                else ""
            ),
            {
                **description,
                "candidate_ref": created.id,
                "snapshot_sha256": created.content_hash,
                "artifact": _descriptor(created),
                "analysis_status": "not_run",
                "changed": True,
                **archived,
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
                **({"recomputed_parameters": recomputed} if recomputed else {}),
                **(
                    {
                        "changed_after_write": drifted,
                        "changed_hint": "A later operation or driver rewrote these after they were set; report the effective values.",
                    }
                    if drifted
                    else {}
                ),
                **(
                    {"changed_after_write_airfoil": airfoil_drift}
                    if airfoil_drift
                    else {}
                ),
            },
            effect="committed",
        )
