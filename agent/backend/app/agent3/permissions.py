"""Project permission domains for the platform tool surface."""

from app.agent3.model_tools import ACTIONS

DEFAULT_POLICY = {
    "readonly_compute": "allow",
    "isolated_modeling": "allow",
    "workspace_write": "ask",
    "live_model_edit": "ask",
}
DOMAINS = {
    "readonly_compute": {
        "zh": "只读检索与计算", "en": "Read and compute",
        "capabilities": {"zh": ["几何检查", "对比与渲染", "工程计算", "资料检索", "任务记录"],
                         "en": ["Geometry inspection", "Comparison and rendering", "Engineering calculations",
                                "Knowledge retrieval", "Task tracking"]},
    },
    "isolated_modeling": {
        "zh": "隔离建模与仿真", "en": "Isolated modeling and simulation",
        "capabilities": {"zh": ["候选模型", "隔离 Python", "求解、配平与参数研究"],
                         "en": ["Candidate modeling", "Isolated Python", "Solvers, trim and studies"]},
    },
    "workspace_write": {
        "zh": "工作区文件写入", "en": "Workspace writes",
        "capabilities": {"zh": ["新建、写入和保存", "清理与恢复"],
                         "en": ["Create, write and save", "Cleanup and restore"]},
    },
    "live_model_edit": {
        "zh": "实时模型修改", "en": "Live model edits",
        "capabilities": {"zh": ["应用候选模型", "打开实时模型"],
                         "en": ["Apply a candidate", "Open a live model"]},
    },
}

_PUBLIC_DOMAINS = {
    "readonly_compute": {"vsp_inspect", "vsp_compare", "vsp_render",
                         "knowledge", "design_ledger", "ask_user", "workspace"},
    "isolated_modeling": {"vsp_edit", "vsp_python", "vsp_analyze"},
}
TOOL_DOMAINS = {
    name: domain
    for domain, names in _PUBLIC_DOMAINS.items()
    for tool in names
    for name in (tool, *ACTIONS.get(tool, {}).values())
}
TOOL_DOMAINS.update({
    "design_snapshot": "isolated_modeling", "design_new_base": "isolated_modeling",
    "workspace_mkdir": "workspace_write", "workspace_save_candidate": "workspace_write",
    "workspace_write_text": "workspace_write", "workspace_plan_change": "workspace_write",
    "workspace_apply_change": "workspace_write", "workspace_restore": "workspace_write",
    "design_candidate_apply": "live_model_edit", "model_open": "live_model_edit",
})


def decision_for(policy: dict, tool: str) -> str:
    domain = TOOL_DOMAINS.get(tool)
    if domain == "readonly_compute":
        return "allow"
    return policy.get(domain, DEFAULT_POLICY.get(domain, "ask"))
