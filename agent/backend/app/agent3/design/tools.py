"""Internal coordinator for native OpenVSP design snapshots, inspection, live model ops, and reports."""

from __future__ import annotations

from .context import ContextTools
from .inspection import InspectionTools
from .live_inspection import LiveInspectionTools
from .operations import OperationsTools
from .reports import ReportsTools


class DesignTools(
    ContextTools,
    OperationsTools,
    InspectionTools,
    LiveInspectionTools,
    ReportsTools,
):
    def __init__(self, registry, runtime, project_id, browser_call=None):
        self.registry = registry
        self.runtime = runtime
        self.project_id = project_id
        self.state = runtime.state
        self.browser_call = browser_call or getattr(runtime, "browser_call", None)
