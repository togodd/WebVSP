"""Project-scoped immutable artifact reads."""
from hashlib import sha256
from pathlib import PurePosixPath

from .contracts import ModelBaseline

SNAPSHOT_TYPES = {"design_base_vsp3", "design_candidate_vsp3"}
_MAX_SNAPSHOT = 32 * 1024 * 1024


def owned_artifact(state, project_id, ref, kinds, *, limit=_MAX_SNAPSHOT):
    item = state.database.get_artifact(ref)
    if item is None or item.project_id != project_id or item.type not in kinds or not 0 < item.size_bytes <= limit:
        raise ValueError("Choose an available project-owned artifact of the required type")
    raw = state.artifacts.read_bytes(item.content_hash)
    if len(raw) != item.size_bytes or sha256(raw).hexdigest() != item.content_hash:
        raise ValueError("Artifact bytes do not match their recorded hash")
    return item, raw


def baseline_from(item, length_unit, native_configuration, des_path=None, des_sha256=None):
    path = item.metadata.get("workspace_path") or item.metadata.get("model_name")
    if (not isinstance(path, str) or not path.startswith("/work/") or
            str(PurePosixPath(path)) != path or ".." in PurePosixPath(path).parts or
            "\\" in path or not path.lower().endswith(".vsp3")):
        path = None
    return ModelBaseline(snapshot_ref=item.id, snapshot_sha256=item.content_hash,
                         workspace_path=path, model_ref=item.metadata.get("model_ref"),
                         length_unit=length_unit, native_configuration=native_configuration,
                         des_path=des_path, des_sha256=des_sha256).model_dump()
