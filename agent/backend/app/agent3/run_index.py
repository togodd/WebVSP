"""One project-scoped view over native analysis and study receipts.

The artifact repository is the durable authority; no second database or migration
is needed to discover existing receipts and legacy sweep jobs together.
"""
from __future__ import annotations

TYPES = {'native_analysis_json', 'native_study_json', 'mission_analysis_json'}


class RunIndex:
    def __init__(self, database, project_id):
        self.database, self.project_id = database, project_id

    def get(self, ref):
        artifact = self.database.get_artifact(ref)
        if artifact and artifact.project_id == self.project_id and artifact.type in TYPES:
            return artifact
        return None

    def list(self, snapshot=None):
        artifacts = [a for a in self.database.list_artifacts(self.project_id) if a.type in TYPES
                     and (snapshot is None or snapshot in {a.metadata.get('snapshot_sha256'), a.metadata.get('source_sha256')})]
        return sorted(artifacts, key=lambda a:a.created_at, reverse=True)

    @staticmethod
    def describe(artifact):
        return {'run_id':artifact.id, 'kind':artifact.type.removesuffix('_json'), 'status':'succeeded',
                'analysis':artifact.metadata.get('analysis'), 'snapshot_sha256':artifact.metadata.get('snapshot_sha256'),
                'source_sha256':artifact.metadata.get('source_sha256'),
                'artifact_ref':artifact.id, 'candidate_ref':artifact.metadata.get('candidate_ref'),
                'quality':'native_analysis_receipt',
                'next_action':'Read vsp_inspect(action=\"artifact\", query) for details; do not rerun a completed solve.'}
