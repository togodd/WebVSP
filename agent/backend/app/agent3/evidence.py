"""Read-only project evidence shared by the Inspector, verifier and report."""

from __future__ import annotations

import json
from typing import Any


class ProjectEvidence:
    """Artifact-backed views of a project; no workflow state is mutated."""

    def evidence_bundle(self, project_id, bundle, locked_packs):
        """Assess each native/visual/assumed item against the locked trait versions."""
        from app.engineering.domain.evidence import EvidenceBundle
        from app.engineering.pack_loader import load_registry
        from app.engineering.validity import ValidityEngine
        parsed = EvidenceBundle.model_validate(bundle)
        if parsed.locked_packs != locked_packs:
            raise ValueError('PACK_LOCK_MISMATCH: evidence bundle locks differ')
        packs = load_registry()
        packs.verify_locks(locked_packs)
        engine = ValidityEngine(packs.compose([lock['id'] for lock in locked_packs]))
        return parsed.model_copy(update={'items': [engine.assess(item) for item in parsed.items]}).model_dump(mode='json')

    def _latest_geometry(self, project_id: str) -> dict[str, Any] | None:
        for artifact in reversed(self.database.list_artifacts(project_id)):
            if artifact.type == "geometry_vsp3":
                return {"metadata": artifact.metadata, "id": artifact.id}
        return None

    def _latest_sweep(self, project_id: str) -> dict[str, Any] | None:
        for artifact in reversed(self.database.list_artifacts(project_id)):
            if artifact.type != "aero_result":
                continue
            data = json.loads(self.artifacts.read_bytes(artifact.content_hash))
            if data.get("mode") == "sweep":
                return {**data, "artifact_id": artifact.id}
        return None

    def constraint_summary(self, project_id: str) -> dict[str, Any]:
        """Merge sizing, aero and performance constraints into one review table."""
        items: list[dict[str, Any]] = []
        sizing = self.database.get_sizing(project_id)
        if sizing:
            for item in sizing.get("constraints") or []:
                items.append(
                    {
                        "source": "sizing",
                        "name": item.get("name"),
                        "expression": item.get("expression"),
                        "status": item.get("status"),
                        "measured": item.get("measured"),
                        "limit": item.get("limit"),
                        "unit": item.get("unit"),
                        "severity": item.get("severity", "hard"),
                        "basis": item.get("basis"),
                    }
                )
        for artifact in reversed(self.database.list_artifacts(project_id)):
            if artifact.type != "aero_result":
                continue
            data = json.loads(self.artifacts.read_bytes(artifact.content_hash))
            if data.get("mode") != "sweep":
                continue
            cases = data.get("cases") or []
            converged = [case for case in cases if case.get("converged")]
            items.append(
                {
                    "source": "aero",
                    "name": "sweep_converged",
                    "expression": "every swept case converged",
                    "status": "satisfied"
                    if cases and len(converged) == len(cases)
                    else "violated",
                    "measured": len(converged),
                    "limit": len(cases),
                    "unit": "cases",
                    "severity": "hard",
                }
            )
            break
        performance = next(
            (
                json.loads(
                    self.artifacts.read_bytes(artifact.content_hash).decode("utf-8")
                )
                for artifact in reversed(self.database.list_artifacts(project_id))
                if artifact.type == "performance"
            ),
            None,
        )
        if performance:
            for item in performance.get("constraints") or []:
                items.append(
                    {
                        "source": "performance",
                        "name": item.get("name"),
                        "expression": item.get("expression"),
                        "status": item.get("status"),
                        "measured": item.get("measured"),
                        "limit": item.get("limit"),
                        "unit": item.get("unit"),
                        "severity": item.get("severity", "hard"),
                        "basis": item.get("basis"),
                    }
                )
        blocking = [
            item
            for item in items
            if item["severity"] == "hard"
            and item["status"] not in ("satisfied", "not_applicable")
        ]
        # A green subset cannot authorize freeze if evidence for another stage is absent.
        from app.agent3.verifier import verify_project

        return {
            "items": items,
            "blocking": blocking,
            "ready_to_freeze": bool(items)
            and not blocking
            and verify_project(self, project_id).ready,
        }
