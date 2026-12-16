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
