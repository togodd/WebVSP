"""Comparison operations for design tools."""

from __future__ import annotations


import hashlib

import json


from typing import Any


from app.agent3.engineering_tools import (
    ScopeError,
    _result,
)

from app.agent3.isolated_jobs import PROVENANCE

from app.agent3.models import ToolResult


from app.agent3.sweep_comparison import compare_sweeps
from app.agent3.design.evidence_comparison import compare_evidence


from app.domain.schemas import Artifact, TaskStatus, TaskType


from app.agent3.design.contracts import (
    _CANDIDATE_TYPE,
    ListCandidates,
    CompareCandidates,
    InspectionReceipt,
    _invalid_host,
)


class ComparisonTools:
    def list_candidates(self, args: ListCandidates) -> ToolResult:
        items = [
            item
            for item in self.state.database.list_artifacts(self.project_id)
            if item.project_id == self.project_id and item.type == _CANDIDATE_TYPE
        ]
        items.sort(key=lambda item: item.created_at, reverse=True)
        page = items[args.offset : args.offset + args.limit]
        end = args.offset + len(page)
        return _result(
            f"Found {len(items)} isolated candidates; showing {args.offset + 1 if page else 0}-{end}",
            {
                "candidates": [
                    {
                        "candidate_ref": item.id,
                        "base_ref": item.metadata["base_ref"],
                        "label": item.metadata["label"],
                        "base_revision": item.metadata["base_revision"],
                        "derived_from": item.metadata.get("derived_from"),
                        "role": self.candidate_role(item),
                        "geometry_count": item.metadata["geometry_count"],
                        "snapshot_sha256": item.content_hash,
                        **(
                            {"totals": item.metadata["totals"]}
                            if item.metadata.get("totals")
                            else {}
                        ),
                    }
                    for item in page
                ],
                "total": len(items),
                "offset": args.offset,
                "returned_count": len(page),
                "next_offset": end if end < len(items) else None,
            },
        )

    def compare(self, args: CompareCandidates) -> ToolResult:
        """Diff two stored candidates so an optimisation round has a numeric verdict."""
        first = self.project_snapshot(args.candidate_a)
        second = self.project_snapshot(args.candidate_b)
        names = args.parameter_names or [
            "TotalSpan",
            "TotalArea",
            "Root_Chord",
            "Tip_Chord",
        ]

        def read(item: Artifact) -> dict[str, Any]:
            # The tree listing already carries each part's drivers, so one call per
            # candidate is enough. Identity is the geometry id (and a hierarchy path
            # fallback), never the display name: two Twin wings are different parts.
            reply: InspectionReceipt = self.browser(
                "candidate_inspect",
                {
                    **self.payload(item),
                    "model_name": self.snapshot_label(item),
                    "query": {"offset": 0, "limit": 50, "parameter_names": names},
                },
                InspectionReceipt,
            )
            if reply.snapshot_sha256 != item.content_hash:
                raise _invalid_host(detail="comparison read a different snapshot")
            if reply.geometries is None:
                raise _invalid_host(detail="comparison received no geometry tree")
            wanted = {name.casefold() for name in names}
            by_id = {part.id: part for part in reply.geometries}
            fleet = {part.id: part for part in (reply.fleet or [])}

            def path(part) -> tuple[str, ...]:
                names_out: list[str] = []
                seen: set[str] = set()
                current = part
                while current is not None and current.id not in seen:
                    seen.add(current.id)
                    names_out.append(current.name)
                    current = by_id.get(current.parent) if current.parent else None
                return tuple(reversed(names_out))

            parts = []
            for part in reply.geometries:
                # A name can occur on several panels. Keep every match and label it with
                # its native group instead of overwriting the previous value.
                counts = {}
                for parm in part.drivers or []:
                    if parm.name.casefold() in wanted:
                        counts[parm.name] = counts.get(parm.name, 0) + 1
                totals = {}
                for parm in part.drivers or []:
                    if parm.name.casefold() not in wanted:
                        continue
                    label = (
                        parm.group
                        if parm.group and parm.group != parm.groupName
                        else parm.groupName
                    )
                    key = (
                        f"{parm.name} [{label}]"
                        if counts.get(parm.name, 0) > 1
                        else parm.name
                    )
                    totals[key] = parm.value
                for key, value in (
                    (fleet.get(part.id).totals if fleet.get(part.id) else {}) or {}
                ).items():
                    if key.casefold() in wanted or key.startswith("Total"):
                        totals.setdefault(key, value)
                parts.append(
                    {
                        "id": part.id,
                        "name": part.name,
                        "path": path(part),
                        "totals": totals,
                    }
                )
            return {
                "parts": parts,
                "total": reply.total,
                "complete": len(parts) >= reply.total,
            }

        def sweep(item: Artifact, run_id: str) -> tuple[Artifact, dict[str, Any]]:
            task = self.state.database.get_task(run_id)
            if (
                task is None
                or task.project_id != self.project_id
                or task.task_type != TaskType.isolated_vspaero
                or task.status != TaskStatus.succeeded
                or task.payload.get("mode") != "sweep"
                or (task.payload.get("inputs") or {}).get("snapshot_sha256")
                != item.content_hash
            ):
                raise ScopeError(
                    "SWEEP_MISMATCH",
                    "Run is not a completed isolated sweep for this candidate's snapshot.",
                    "Pass the correct run_a and run_b from vsp_inspect(action='run').",
                )
            matches = [
                evidence
                for evidence in self.state.database.list_artifacts(self.project_id)
                if evidence.project_id == self.project_id
                and evidence.type == "aero_result"
                and evidence.metadata.get("mode") == "sweep"
                and evidence.metadata.get("task_id") == run_id
            ]
            if len(matches) == 1:
                evidence = matches[0]
                try:
                    raw = self.state.artifacts.read_bytes(evidence.content_hash)
                    if (
                        len(raw) == evidence.size_bytes
                        and hashlib.sha256(raw).hexdigest() == evidence.content_hash
                    ):
                        record = json.loads(raw)
                        if (
                            isinstance(record, dict)
                            and record.get("mode") == "sweep"
                            and record.get("provenance") == PROVENANCE
                            and record.get("inputs") == task.payload["inputs"]
                            and isinstance(record.get("cases"), list)
                            and record["cases"]
                            and all(isinstance(row, dict) for row in record["cases"])
                        ):
                            return evidence, record
                except (OSError, ValueError, RecursionError):
                    pass
            raise ScopeError(
                "INVALID_EVIDENCE",
                "Run has missing, ambiguous or unbound solver evidence.",
                "Choose a valid isolated sweep from vsp_inspect(action='run').",
            )

        left, right = read(first), read(second)
        geometry: list[dict[str, Any]] = []
        used: set[str] = set()
        matched = 0
        right_by_id = {part["id"]: part for part in right["parts"]}
        for part in left["parts"]:
            other = right_by_id.get(part["id"])
            if other is None:
                # The same hierarchy path is a safe fallback; if it is shared, refuse
                # to guess and say the pair is ambiguous.
                candidates = [
                    item
                    for item in right["parts"]
                    if item["id"] not in used and item["path"] == part["path"]
                ]
                if len(candidates) == 1:
                    other = candidates[0]
                elif len(candidates) > 1:
                    geometry.append(
                        {
                            "geometry": part["name"],
                            "geometry_id": part["id"],
                            "path": list(part["path"]),
                            "status": "ambiguous",
                        }
                    )
                    continue
            if other is None:
                geometry.append(
                    {
                        "geometry": part["name"],
                        "geometry_id": part["id"],
                        "path": list(part["path"]),
                        "status": "only_in_a",
                    }
                )
                continue
            used.add(other["id"])
            matched += 1
            changes = {}
            for key, before in part["totals"].items():
                after = other["totals"].get(key)
                if before is None or after is None or before == after:
                    continue
                changes[key] = {
                    "a": before,
                    "b": after,
                    "delta": round(after - before, 6),
                    "percent": round((after - before) / before * 100, 3)
                    if before
                    else None,
                }
            if changes:
                geometry.append(
                    {
                        "geometry": part["name"],
                        "geometry_id": part["id"],
                        "path": list(part["path"]),
                        "status": "changed",
                        "parameters": changes,
                    }
                )
        for part in right["parts"]:
            if part["id"] not in used:
                # Only report as one-sided after the id/path alignment above.
                if not any(entry["geometry_id"] == part["id"] for entry in geometry):
                    geometry.append(
                        {
                            "geometry": part["name"],
                            "geometry_id": part["id"],
                            "path": list(part["path"]),
                            "status": "only_in_b",
                        }
                    )

        aero = None
        note = "Choose a recorded sweep for each candidate using run_a and run_b to compare aerodynamics."
        sources = None
        if args.run_a is not None and args.run_b is not None:
            art_a, record_a = sweep(first, args.run_a)
            art_b, record_b = sweep(second, args.run_b)
            aero, note = compare_sweeps(
                record_a, record_b, alpha=args.alpha, lift_coefficient=args.required_cl
            )
            sources = [
                {
                    "run_id": run_id,
                    "artifact_ref": art.id,
                    "reference": record.get("reference"),
                    "cases": record["cases"] if aero is None else None,
                }
                for run_id, art, record in (
                    (args.run_a, art_a, record_a),
                    (args.run_b, art_b, record_b),
                )
            ]
        roles = {"a": self.candidate_role(first), "b": self.candidate_role(second)}
        engineering = (compare_evidence(self, first, second, args)
                       if args.evidence_a is not None else None)
        baseline_ref = (
            first.id
            if roles["a"] == "baseline"
            else second.id
            if roles["b"] == "baseline"
            else None
        )
        baseline_note = (
            None
            if baseline_ref
            else "Neither input is an original baseline; both are derived candidates. "
            "Do not call this a baseline-vs-improvement comparison."
        )
        return _result(
            f"Compared {first.metadata.get('label') or first.id[:8]} → {second.metadata.get('label') or second.id[:8]}",
            {
                "candidate_a": first.id,
                "candidate_b": second.id,
                "roles": roles,
                "baseline_candidate": baseline_ref,
                "baseline_note": baseline_note,
                "geometry_count": {
                    "a": first.metadata["geometry_count"],
                    "b": second.metadata["geometry_count"],
                },
                "geometry_seen": {
                    "a": len(left["parts"]),
                    "b": len(right["parts"]),
                    "matched": matched,
                },
                "geometry_complete": bool(left["complete"] and right["complete"]),
                "geometry": geometry,
                "aero": aero,
                "aero_note": note,
                "aero_sources": sources,
                "engineering": engineering,
                "save_hint": f"workspace(action='save_candidate', candidate_ref='{second.id}', path='<project>/v<n>.vsp3') "
                "keeps the version you just compared.",
            },
        )
