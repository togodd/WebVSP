"""Inspection operations for design tools."""

from __future__ import annotations


from app.agent3.engineering_tools import (
    ScopeError,
    _bind_model,
    _result,
)


from app.agent3.models import ToolResult





from app.agent3.design.contracts import (
    _BASE_TYPE,
    _CANDIDATE_TYPE,
    CandidateRef,
    InspectCandidate,
    InspectionReceipt,
    _ANALYSIS_READBACK_KEYS,
    ApplyReceipt,
    _invalid_host,
)


class InspectionTools:
    def inspect(self, args: InspectCandidate) -> ToolResult:
        item = self.project_snapshot(args.candidate_ref)
        reply: InspectionReceipt = self.browser(
            "candidate_inspect",
            {
                **self.payload(item),
                "model_name": self.snapshot_label(item),
                "query": args.model_dump(exclude={"candidate_ref"}, exclude_none=True),
            },
            InspectionReceipt,
        )
        if (reply.sets is not None) != ("sets" in (args.include or [])):
            raise _invalid_host(detail="Native named-set inspection did not match the request")
        if any(geom.summary and geom.summary.type.casefold() != geom.type.casefold() for geom in reply.geometries or []):
            raise _invalid_host(detail="Native part summary did not match the geometry")
        if reply.vehicle_summary is not None:
            known_ids = {geom["id"] for geom in item.metadata.get("geometries", [])}
            if args.geometry_ids is None and args.geometry_id is None and reply.geometries is not None and len(reply.geometries) == reply.total:
                known_ids = {geom.id for geom in reply.geometries}
            if len(known_ids) == item.metadata["geometry_count"]:
                member_ids = {identifier for named in reply.vehicle_summary.named_sets for identifier in named.geometry_ids}
                member_ids.update(geom.id for geom in reply.vehicle_summary.geometries or [])
                if not member_ids <= known_ids:
                    raise _invalid_host(detail="Native aircraft summary escaped the snapshot")
        if args.geometry_ids is not None:
            if reply.parts is None or reply.snapshot_sha256 != item.content_hash:
                raise _invalid_host(detail="batch read returned no parts")
            returned = [part.geometry.id for part in reply.parts]
            if not set(returned) <= set(args.geometry_ids) or (
                reply.geometries is not None and [geom.id for geom in reply.geometries] != returned
            ):
                raise _invalid_host(
                    detail="batch read returned parts that were not requested"
                )
            missing = [
                identifier
                for identifier in args.geometry_ids
                if identifier not in returned
            ] + (reply.missing or [])
            return _result(
                f"Read {len(reply.parts)} of {len(args.geometry_ids)} parts in one call",
                {
                    "candidate_ref": item.id,
                    "snapshot_sha256": reply.snapshot_sha256,
                    "parts": [
                        part.model_dump(exclude_none=True) for part in reply.parts
                    ],
                    **({"sets": [item.model_dump() for item in reply.sets]} if reply.sets is not None else {}),
                    **({"geometries": [geom.model_dump(exclude_none=True) for geom in reply.geometries]} if reply.geometries is not None else {}),
                    **({"vehicle_summary": reply.vehicle_summary.model_dump(exclude_none=True)} if reply.vehicle_summary is not None else {}),
                    **({"missing": missing} if missing else {}),
                },
            )
        end = args.offset + args.limit
        expected_next = end if end < reply.total else None
        if (
            reply.snapshot_sha256 != item.content_hash
            or reply.next_offset != expected_next
            or (reply.analysis_settings is not None) != args.include_analysis_settings
            or (
                reply.analysis_settings is not None
                and {p.name for p in reply.analysis_settings} != _ANALYSIS_READBACK_KEYS
            )
        ):
            raise _invalid_host()
        expected_length = min(args.limit, max(reply.total - args.offset, 0))
        if args.container_id is not None or args.container_name is not None:
            if (not reply.container_id or reply.parameters is None or len(reply.parameters) != expected_length
                    or (args.container_id and reply.container_id != args.container_id)
                    or (args.container_name and reply.container_name != args.container_name)
                    or any(p.container != reply.container_id for p in reply.parameters)):
                raise _invalid_host(detail="Native container inspection scope mismatch")
            return _result("Read isolated native container parameters", {
                **reply.model_dump(exclude_none=True), "candidate_ref": item.id,
                "parameters": [{**p.model_dump(), "parameter_ref": p.id} for p in reply.parameters]})
        if args.geometry_id is None:
            if (
                reply.geometries is None
                or reply.geometry is not None
                or reply.parameters is not None
                or len(reply.geometries) != expected_length
                or reply.total != item.metadata["geometry_count"]
            ):
                raise _invalid_host()
        elif (
            reply.geometry is None
            or reply.geometry.id != args.geometry_id
            or reply.geometries is not None
            or reply.parameters is None
            or len(reply.parameters) != expected_length
            or reply.surfaces is None
            or (reply.section_id is not None) != (args.section is not None)
            or (
                args.parameter_names is not None
                and args.parameter_query is None
                and not {p.name.casefold() for p in reply.parameters}
                <= {name.casefold() for name in args.parameter_names}
            )
        ):
            raise _invalid_host()
        if reply.semantic_summary is not None and (
            reply.geometry is None or args.parameter_names is not None
            or reply.semantic_summary.type.casefold() != reply.geometry.type.casefold()
        ):
            raise _invalid_host(detail="Native semantic summary did not match the geometry")
        result = reply.model_dump(exclude_none=True)
        if reply.semantic_summary is not None:
            result["next_action"] = (
                "Use semantic_summary for verification. If the requested values match, "
                "continue with the requested analysis or workspace(action='save_candidate')."
            )
        if reply.parameters is not None:
            result["parameters"] = [
                {**parm.model_dump(), "parameter_ref": parm.id}
                for parm in reply.parameters
            ]
        return _result(
            "Read native data from the isolated candidate",
            {
                **result,
                "candidate_ref": item.id,
                "next_offset": reply.next_offset,
                "units": "Native OpenVSP values; physical units are not inferred.",
            },
        )



    def apply(self, args: CandidateRef) -> ToolResult:
        item = self.project_artifact(args.candidate_ref, _CANDIDATE_TYPE)
        base = self.project_artifact(item.metadata["base_ref"], _BASE_TYPE)
        if base.metadata.get("source") == "blank":
            receipt: ApplyReceipt = self.browser(
                "candidate_apply_new_model",
                {
                    **self.payload(item),
                    "model_name": item.metadata.get("label")
                    or item.metadata["model_name"],
                },
                ApplyReceipt,
                mutates=True,
            )
            if (
                receipt.identity.sessionId != self.runtime._browser_session
                or receipt.context.sessionId != self.runtime._browser_session
                or receipt.geometry_count != item.metadata["geometry_count"]
                or not getattr(receipt, "replaced_live_model", False)
            ):
                raise _invalid_host("unknown")
            return _result(
                "Created the approved design as a new model in the tab, as an unsaved edit; the previous model was replaced",
                {
                    "candidate_ref": item.id,
                    "snapshot_sha256": item.content_hash,
                    "source": "blank",
                    "engine_context": receipt.context.model_dump(),
                    "replaced_live_model": True,
                    "model_ref": _bind_model(self.project_id, receipt.identity),
                    "geometry_count": receipt.geometry_count,
                    "design_identity": self.candidate_summary(item),
                },
                effect="committed",
            )
        if base.metadata["identity"]["sessionId"] != getattr(
            self.runtime, "_browser_session", None
        ):
            raise ScopeError(
                "STALE_MODEL",
                "Candidate base is from a different browser session.",
                "Capture a fresh base for the current model and rebuild the candidate.",
            )
        receipt: ApplyReceipt = self.browser(
            "candidate_apply",
            {
                **self.payload(item),
                "base": self.payload(base),
                "identity": base.metadata["identity"],
                "base_revision": base.metadata["base_revision"],
            },
            ApplyReceipt,
            mutates=True,
        )
        if (
            receipt.identity.sessionId != self.runtime._browser_session
            or receipt.context.sessionId != self.runtime._browser_session
            or receipt.identity.modelEpoch == base.metadata["identity"]["modelEpoch"]
            or receipt.context.engineRevision <= base.metadata["base_revision"]
            or receipt.geometry_count != item.metadata["geometry_count"]
        ):
            raise _invalid_host("unknown")
        return _result(
            "Applied the approved candidate to the live model as an unsaved edit",
            {
                "candidate_ref": item.id,
                "snapshot_sha256": item.content_hash,
                "engine_context": receipt.context.model_dump(),
                "model_ref": _bind_model(self.project_id, receipt.identity),
                "geometry_count": receipt.geometry_count,
                "design_identity": self.candidate_summary(item),
            },
            effect="committed",
        )
