"""Comparison operations for design tools."""

from __future__ import annotations

from typing import Any

from app.agent3.models import ToolResult
from app.domain.schemas import Artifact

from .common import _result
from .evidence_comparison import compare_evidence
from .limits import _CANDIDATE_TYPE
from .receipt_schemas import InspectionReceipt
from .request_schemas import CompareCandidates, ListCandidates
from .validation import _invalid_host


class ComparisonTools:
    def list_candidates(self, args: ListCandidates) -> ToolResult:
        all_artifacts = self.state.database.list_artifacts(self.project_id)
        all_candidates = [
            item
            for item in all_artifacts
            if item.project_id == self.project_id
            and item.type == _CANDIDATE_TYPE
            and not (item.metadata or {}).get("read_only")
        ]
        active_tid = getattr(self.runtime, "_thread_id", None)
        if args.scope == "thread" and active_tid:
            items = [
                item
                for item in all_candidates
                if (item.metadata or {}).get("thread_id") == active_tid
            ]
        else:
            items = list(all_candidates)
        # Derive post-hoc tier & compact verified metrics by snapshot_sha256 (lock-free, cache-hit compatible)
        saved_shas = {
            str((a.metadata or {}).get("snapshot_sha256") or a.content_hash)
            for a in all_artifacts
            if a.type == "workspace_saved_vsp3"
        }
        verified_metrics: dict[str, dict[str, Any]] = {}
        for a in all_artifacts:
            if a.type != "native_analysis_json":
                continue
            ameta = a.metadata or {}
            sha = str(ameta.get("snapshot_sha256") or "")
            if not sha:
                continue
            bucket = verified_metrics.setdefault(sha, {})
            if isinstance(ameta.get("metric_summary"), dict):
                bucket.update(ameta["metric_summary"])
            elif ameta.get("analysis"):
                analyses_list = bucket.setdefault("analyses", [])
                if ameta["analysis"] not in analyses_list:
                    analyses_list.append(ameta["analysis"])
        render_flags: dict[str, int] = {}
        for a in all_artifacts:
            if a.type != "engineering_views_png":
                continue
            ameta = a.metadata or {}
            sha = str(ameta.get("snapshot_sha256") or "")
            if sha and isinstance(ameta.get("audit_flag_count"), int):
                render_flags[sha] = ameta["audit_flag_count"]

        def _tier(item: Artifact) -> str:
            meta = item.metadata or {}
            if (meta.get("geometry_count") or 0) <= 0 or (meta.get("anomaly_count") or 0) > 0:
                return "broken"
            if item.content_hash in saved_shas:
                return "saved"
            if item.content_hash in verified_metrics:
                return "verified"
            return "draft"

        items.sort(key=lambda item: item.created_at, reverse=True)
        page = items[args.offset : args.offset + args.limit]
        end = args.offset + len(page)
        other_threads = max(0, len(all_candidates) - len(items))
        return _result(
            f"Found {len(items)} {args.scope}-scoped isolated candidates; showing {args.offset + 1 if page else 0}-{end}",
            {
                "scope": args.scope,
                "candidates": [
                    {
                        "candidate_ref": item.id,
                        "base_ref": item.metadata.get("base_ref"),
                        "label": item.metadata.get("label"),
                        "base_revision": item.metadata.get("base_revision", 0),
                        "derived_from": item.metadata.get("derived_from"),
                        "role": self.candidate_role(item),
                        "tier": _tier(item),
                        "geometry_count": item.metadata.get("geometry_count"),
                        "snapshot_sha256": item.content_hash,
                        **(
                            {"anomaly_count": item.metadata["anomaly_count"]}
                            if item.metadata.get("anomaly_count")
                            else {}
                        ),
                        **(
                            {"verified_metrics": verified_metrics[item.content_hash]}
                            if item.content_hash in verified_metrics
                            else {}
                        ),
                        **(
                            {"render_audit_flags": render_flags[item.content_hash]}
                            if item.content_hash in render_flags
                            else {}
                        ),
                        **(
                            {"totals": item.metadata["totals"]}
                            if item.metadata.get("totals")
                            else {}
                        ),
                    }
                    for item in page
                ],
                "total": len(items),
                "project_total": len(all_candidates),
                "other_threads_count": other_threads,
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
                "engineering": engineering,
                "save_hint": f"workspace(action='save_candidate', candidate_ref='{second.id}', path='<project>/v<n>.vsp3') "
                "keeps the version you just compared.",
            },
        )
