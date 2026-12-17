"""Inspection operations for design tools."""

from __future__ import annotations

from xml.etree import ElementTree

from app.agent3.models import ToolResult

from .common import ScopeError, _bind_model, _result
from .limits import _ANALYSIS_READBACK_KEYS, _BASE_TYPE, _CANDIDATE_TYPE
from .receipt_schemas import ApplyReceipt, InspectionReceipt
from .request_schemas import ApplyCandidate, InspectCandidate
from .validation import _invalid_host

_LENGTH = {0: "mm", 1: "cm", 2: "m", 3: "in", 4: "ft", 5: "yd", 6: "unitless"}
_UNIT_SELECTORS = {
    "ParasiteDrag.LengthUnit": "ParasiteDragMgr/ParmContainer/ParasiteDrag/LengthUnit",
    "Vehicle.STEPSettings.LenUnit": "Vehicle/ParmContainer/STEPSettings/LenUnit",
    "Vehicle.IGESSettings.LenUnit": "Vehicle/ParmContainer/IGESSettings/LenUnit",
    "Vehicle.Measure.LenUnit": "Vehicle/ParmContainer/Measure/LenUnit",
}


def model_unit_evidence(data: bytes) -> dict:
    """Read scoped selectors, retaining the distinction between settings and model scale."""
    hints = {}
    try:
        root = ElementTree.fromstring(data)
    except ElementTree.ParseError:
        root = None
    if root is not None:
        for source, path in _UNIT_SELECTORS.items():
            element = root.find(path)
            if element is None:
                continue
            try:
                code = float(element.get("Value", ""))
            except ValueError:
                continue
            if code in _LENGTH:
                hints[source] = _LENGTH[code]
    return {
        "model_length_unit": None,
        "source": "Frozen VSP3 settings. OpenVSP geometry coordinates are unitless.",
        "settings": hints,
        "status": "conflicting_settings" if len(set(hints.values()) - {"unitless"}) > 1 else "unconfirmed",
    }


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
        if reply.snapshot_sha256 != item.content_hash:
            raise _invalid_host(detail="Native inspection did not match the frozen candidate")
        if (reply.sets is not None) != ("sets" in (args.include or [])):
            raise _invalid_host(detail="Native named-set inspection did not match the request")
        if any(geom.summary and geom.summary.type.casefold() != geom.type.casefold() for geom in reply.geometries or []):
            raise _invalid_host(detail="Native part summary did not match the geometry")
        geometry_count = item.metadata.get("geometry_count")
        if geometry_count is None and item.metadata.get("source") == "workspace_vsp3":
            # Only direct Vehicle/Geom nodes are components. Nested Geom nodes hold set flags.
            try:
                vehicle = ElementTree.fromstring(self.state.artifacts.read_bytes(item.content_hash)).find("Vehicle")
            except ElementTree.ParseError:
                vehicle = None
            if vehicle is None:
                raise _invalid_host(detail="Missing Vehicle in workspace snapshot")
            geometry_count = len(vehicle.findall("Geom"))
        if reply.vehicle_summary is not None:
            known_ids = {geom["id"] for geom in item.metadata.get("geometries", [])}
            if args.geometry_ids is None and args.geometry_id is None and reply.geometries is not None and len(reply.geometries) == reply.total:
                known_ids = {geom.id for geom in reply.geometries}
            if len(known_ids) == geometry_count:
                member_ids = {identifier for named in reply.vehicle_summary.named_sets for identifier in named.geometry_ids}
                member_ids.update(geom.id for geom in reply.vehicle_summary.geometries or [])
                if not member_ids <= known_ids:
                    raise _invalid_host(detail="Native aircraft summary escaped the snapshot")
        meta = item.metadata if isinstance(item.metadata, dict) else {}
        config_extras: dict = {}
        if isinstance(meta.get("configuration_counts"), dict):
            config_extras["configuration_counts"] = meta["configuration_counts"]
        if meta.get("has_adv_links") is not None:
            config_extras["has_adv_links"] = bool(meta["has_adv_links"])
        if isinstance(meta.get("adv_link_readback"), list) and meta["adv_link_readback"]:
            config_extras["adv_link_readback"] = meta["adv_link_readback"][:16]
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
                    **config_extras,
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
        is_links_only = args.include == ["links"] and not any((
            args.container_id, args.container_name, args.geometry_id, args.geometry_ids,
        ))
        wants_links = "links" in (args.include or []) and not any((
            args.container_id, args.container_name, args.geometry_id, args.geometry_ids,
        ))
        if (reply.links is not None) != wants_links:
            raise _invalid_host(detail="Native link inspection scope mismatch")
        if is_links_only:
            assert reply.links is not None
            if len(reply.links) != expected_length or len({link.id for link in reply.links}) != expected_length:
                raise _invalid_host(detail="Native link page differs from the request")
            return _result("Read native parameter links", {
                **reply.model_dump(exclude_none=True), "candidate_ref": item.id,
            })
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
                or reply.total != geometry_count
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
                "continue with vsp_analyze or fs_write(action='save_candidate', ...)."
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
                **config_extras,
                "candidate_ref": item.id,
                "next_offset": reply.next_offset,
                "units": "Native OpenVSP values; physical units are not inferred.",
            },
        )



    def apply(self, args: ApplyCandidate) -> ToolResult:
        item = self.project_artifact(args.candidate_ref, _CANDIDATE_TYPE)
        mode = "full_model"
        if not args.replacement_base_ref:
            raise ScopeError("REPLACEMENT_BASE_REQUIRED", "Full-model replacement needs explicit approval and a live base.",
                             "Save or open a copy, or freeze the current live model and request replacement.")
        base = self.project_artifact(args.replacement_base_ref, _BASE_TYPE)
        identity = base.metadata.get("identity") or {}
        if identity.get("sessionId") != getattr(self.runtime, "_browser_session", None) or not identity.get("modelEpoch"):
            raise ScopeError("STALE_MODEL", "The base is from a different browser session or has no live identity.",
                             "Use the workbench to review a rebase or save a copy.")
        receipt: ApplyReceipt = self.browser(
            "candidate_apply",
            {
                **self.payload(item, api="candidate_apply"),
                "candidate_ref": item.id,
                "label": self.snapshot_label(item),
                "apply_mode": mode,
                "base": self.payload(base, api="candidate_apply"),
                "identity": identity,
                "base_revision": base.metadata["base_revision"],
            },
            ApplyReceipt,
            mutates=True,
        )
        if (
            receipt.identity.sessionId != self.runtime._browser_session
            or receipt.context.sessionId != self.runtime._browser_session
            or receipt.identity.modelEpoch == identity["modelEpoch"]
            or receipt.context.engineRevision <= base.metadata["base_revision"]
            or receipt.geometry_count != item.metadata["geometry_count"]
        ):
            raise _invalid_host("unknown")
        return _result(
            "Applied the approved candidate to the live model as an unsaved edit",
            {
                "candidate_ref": item.id,
                "apply_mode": mode,
                "snapshot_sha256": item.content_hash,
                "engine_context": receipt.context.model_dump(),
                "model_ref": _bind_model(self.project_id, receipt.identity),
                "geometry_count": receipt.geometry_count,
                "design_identity": self.candidate_summary(item),
            },
            effect="committed",
        )
