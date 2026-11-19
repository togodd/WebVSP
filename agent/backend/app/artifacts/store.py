"""Content-addressed artifact storage.

An artifact's bytes are written once, under their SHA-256, so two revisions that
share a file share the bytes. The database row carries the metadata; this module
only knows how to put bytes somewhere and read them back.
"""
from __future__ import annotations

import hashlib
import json
import shutil
from pathlib import Path
from typing import Any

from app.domain.schemas import Artifact, RuntimeVersion


class ArtifactStore:
    def __init__(self, root: Path):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)

    # ---------------------------------------------------------------- bytes

    def write_bytes(self, data: bytes) -> tuple[str, Path]:
        digest = hashlib.sha256(data).hexdigest()
        target = self.root / digest[:2] / digest
        target.parent.mkdir(parents=True, exist_ok=True)
        if not target.exists():
            temporary = target.with_suffix(".part")
            temporary.write_bytes(data)
            temporary.replace(target)
        return digest, target

    def write_json(self, payload: Any) -> tuple[str, Path]:
        data = json.dumps(payload, ensure_ascii=False, allow_nan=False, indent=2, sort_keys=True).encode("utf-8")
        return self.write_bytes(data)

    def read_bytes(self, content_hash: str) -> bytes:
        path = self.path_for(content_hash)
        if not path.exists():
            raise FileNotFoundError(f"artifact bytes are missing: {content_hash}")
        return path.read_bytes()

    def path_for(self, content_hash: str) -> Path:
        return self.root / content_hash[:2] / content_hash

    # ------------------------------------------------------------- records

    def create(
        self,
        *,
        artifact_id: str,
        project_id: str,
        artifact_type: str,
        data: bytes | None = None,
        json_payload: Any | None = None,
        revision_id: str | None = None,
        created_by: str = "agent",
        runtime: RuntimeVersion | None = None,
        parent_artifact_id: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> Artifact:
        if (data is None) == (json_payload is None):
            raise ValueError("give exactly one of data or json_payload")
        if json_payload is not None:
            content_hash, path = self.write_json(json_payload)
            size = path.stat().st_size
        else:
            content_hash, path = self.write_bytes(data or b"")
            size = len(data or b"")
        return Artifact(
            id=artifact_id,
            project_id=project_id,
            revision_id=revision_id,
            type=artifact_type,
            path=str(path),
            content_hash=content_hash,
            size_bytes=size,
            created_by=created_by,
            runtime=runtime or RuntimeVersion(),
            parent_artifact_id=parent_artifact_id,
            metadata=metadata or {},
        )

    def copy_in(self, source: Path, *, artifact_id: str, project_id: str, artifact_type: str,
                revision_id: str | None = None, created_by: str = "agent",
                metadata: dict[str, Any] | None = None) -> Artifact:
        data = Path(source).read_bytes()
        return self.create(
            artifact_id=artifact_id,
            project_id=project_id,
            artifact_type=artifact_type,
            data=data,
            revision_id=revision_id,
            created_by=created_by,
            metadata=metadata,
        )

    def materialize(self, artifact: Artifact, destination: Path) -> Path:
        """Put an artifact's bytes at a path a tool expects (a working copy)."""
        destination = Path(destination)
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(self.path_for(artifact.content_hash), destination)
        return destination
