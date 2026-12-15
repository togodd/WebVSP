"""Project permission domains for the v5 atomic tool surface."""
from __future__ import annotations

DEFAULT_POLICY = {
    "readonly_compute": "allow",
    "isolated_modeling": "allow",
    "workspace_write": "ask",
    "live_model_edit": "ask",
}
DOMAINS = {
    "readonly_compute": {
        "zh": "只读检索与计算", "en": "Read and compute",
        "capabilities": {
            "zh": ["文件与技能读取", "视图渲染与几何审计", "工程资料检索"],
            "en": ["File and skill reads", "Rendering and geometry audits", "Reference lookup"],
        },
    },
    "isolated_modeling": {
        "zh": "隔离建模与仿真", "en": "Isolated modeling and simulation",
        "capabilities": {
            "zh": ["Python 建模与多物理分析", "原生求解器与配平"],
            "en": ["Python modeling & multi-physics", "Native solvers and trim"],
        },
    },
    "workspace_write": {
        "zh": "工作区文件写入", "en": "Workspace writes",
        "capabilities": {
            "zh": ["新建、编辑、覆盖与删除文件", "保存候选 .vsp3"],
            "en": ["Create, edit, overwrite & delete files", "Save candidate .vsp3"],
        },
    },
    "live_model_edit": {
        "zh": "实时模型修改", "en": "Live model edits",
        "capabilities": {
            "zh": ["应用候选模型", "打开实时模型"],
            "en": ["Apply a candidate", "Open a live model"],
        },
    },
}

TOOL_DOMAINS = {
    "fs_read": "readonly_compute",
    "inspect_live": "readonly_compute",
    "vsp_inspect": "readonly_compute",
    "vsp_render": "readonly_compute",
    "ask_user": "readonly_compute",
    "run_python": "isolated_modeling",
    "vsp_analyze": "isolated_modeling",
    "fs_write": "workspace_write",
    "fs_write:write": "workspace_write",
    "fs_write:edit": "workspace_write",
    "fs_write:mkdir": "workspace_write",
    "fs_write:rename": "workspace_write",
    "fs_write:delete": "workspace_write",
    "fs_write:save_candidate": "workspace_write",
    "fs_write:apply_live": "live_model_edit",
    "fs_write:open_model": "live_model_edit",
}


def decision_for(policy: dict, tool: str) -> str:
    domain = TOOL_DOMAINS.get(tool)
    if domain == "readonly_compute":
        return "allow"
    return policy.get(domain, DEFAULT_POLICY.get(domain, "ask"))
