"""Route one user turn to the cheapest correct path.

A design request should not have to run the whole pipeline, and a question about the
current model should not create a revision. The router is deterministic for now; an
LLM classifier can replace `route()` without changing the decision shape.
"""
from __future__ import annotations

import logging
import re
from typing import Literal

from pydantic import BaseModel, Field

Mode = Literal["ask_inspect", "design", "analysis", "script"]


class RouteDecision(BaseModel):
    mode: Mode
    confidence: float = Field(ge=0.0, le=1.0)
    reason: str
    requires_approval: bool = False
    suggested_tools: list[str] = Field(default_factory=list)


DESIGN_WORDS = ("设计", "设计一架", "帮我设计", "做一个", "给出方案", "优化设计", "改设计")
ANALYSIS_WORDS = ("vspaero", "扫描", "气动分析", "极曲线", "求解", "sweep")
SCRIPT_WORDS = ("python", "脚本", "代码", "执行这段", "运行这段", "```")
QUESTION_WORDS = ("多少", "是什么", "有哪些", "为什么", "是否", "查一下", "当前", "现在", "怎么")


def _has_number_with_unit(text: str) -> bool:
    return bool(re.search(r"\d+(\.\d+)?\s*(kg|千克|公斤|km/h|m/s|小时|h|m|米|km)", text, re.IGNORECASE))


def route(text: str) -> RouteDecision:
    lowered = text.lower()
    if any(word in lowered for word in SCRIPT_WORDS) or "```" in text:
        return RouteDecision(
            mode="script", confidence=0.9,
            reason="请求包含脚本或代码",
            requires_approval=True,
            suggested_tools=["run_python"],
        )
    if any(word in lowered for word in ANALYSIS_WORDS):
        return RouteDecision(
            mode="analysis", confidence=0.8,
            reason="请求要求运行气动/求解分析",
            requires_approval=False,
            suggested_tools=["run_compute_geometry", "run_sweep", "read_history"],
        )
    design_score = sum(1 for word in DESIGN_WORDS if word in text) + (1 if _has_number_with_unit(text) else 0)
    question_score = sum(1 for word in QUESTION_WORDS if word in text)
    if design_score >= 2 and design_score >= question_score:
        return RouteDecision(
            mode="design", confidence=min(0.95, 0.6 + 0.1 * design_score),
            reason="请求包含设计目标与约束，需要完整设计流程",
            requires_approval=True,
            suggested_tools=["analyze_requirements", "compare_concepts", "build_geometry", "run_sweep", "run_performance"],
        )
    tools = ["model_snapshot"]
    if any(word in text for word in ("重量", "质量", "多重", "kg", "mass")):
        tools.append("run_mass_props")
    if any(word in text for word in ("气动", "升阻", "阻力", "cl", "cd", "极曲线", "vspaero")):
        tools.append("query_latest_aero")
    if any(word in text for word in ("续航", "航程", "性能")):
        tools.append("query_performance")
    if any(word in text for word in ("约束", "超限", "满足")):
        tools.append("query_constraints")
    return RouteDecision(
        mode="ask_inspect", confidence=0.75,
        reason="这是一个关于当前模型或结果的问题，只读取现有数据",
        requires_approval=False,
        suggested_tools=tools,
    )


class ScriptEffects(BaseModel):
    kind: Literal["read", "analysis", "write"]
    apis: list[str] = Field(default_factory=list)
    reason: str


WRITE_APIS = (
    "AddGeom", "DeleteGeom", "SetParmVal", "SetParmValByID", "SetParmValUpdate",
    "Update", "AddSubSurf", "SetGeomName", "WriteVSPFile", "ReadVSPFile",
    "SetXSecWidthHeight", "SetVSP3FileName", "InsertXSec", "DeleteXSec",
)
ANALYSIS_APIS = ("ExecAnalysis", "SetAnalysisInputDefaults", "SetIntAnalysisInput",
                 "SetDoubleAnalysisInput", "SetStringAnalysisInput", "KillVSPAERO")
READ_APIS = ("FindGeoms", "GetGeomName", "GetGeomTypeName", "GetParmVal", "FindParm",
             "GetDoubleResults", "GetNumResults", "FindResultsID", "GetAllDataNames",
             "GetAllResultsNames", "GetVSPFileName", "ComputeMassProps")


def classify_script(code: str) -> ScriptEffects:
    """A conservative read of what a script is likely to do."""
    apis = sorted({api for api in WRITE_APIS + ANALYSIS_APIS + READ_APIS if api in code})
    writes = [api for api in apis if api in WRITE_APIS]
    analyses = [api for api in apis if api in ANALYSIS_APIS]
    if writes:
        return ScriptEffects(kind="write", apis=apis,
                             reason="脚本调用了修改模型或文件的 API：" + ", ".join(writes))
    if analyses:
        return ScriptEffects(kind="analysis", apis=apis,
                             reason="脚本会运行分析：" + ", ".join(analyses))
    return ScriptEffects(kind="read", apis=apis, reason="脚本只读取模型或结果")


log = logging.getLogger("webvsp.agent.router")

ROUTER_PROMPT = """You classify one user turn for an aircraft design agent.
Return ONLY a JSON object:
{"mode": "ask_inspect" | "design" | "analysis" | "script",
 "confidence": 0.0-1.0,
 "reason": "short Chinese explanation"}

Rules:
- ask_inspect: a question about the current model or stored results (mass, geometry, aero, constraints).
- design: a goal that needs the design workflow (needs a configuration, numbers, or trade studies).
- analysis: explicitly asks to run VSPAERO or another analysis.
- script: contains code or asks to run Python.
Never invent numbers. When unsure between ask_inspect and design, choose ask_inspect.
"""


def route_with_llm(client, text: str) -> tuple[RouteDecision, str]:
    """Route with the model, falling back to the deterministic rules."""
    from app.models.client import LLMError

    fallback = route(text)
    try:
        payload = client.json_object([
            {"role": "system", "content": ROUTER_PROMPT},
            {"role": "user", "content": text},
        ], max_tokens=1200)
        mode = str(payload.get("mode", "")).strip()
        if mode not in ("ask_inspect", "design", "analysis", "script"):
            raise LLMError(f"bad mode: {mode}")
        confidence = float(payload.get("confidence", 0.6))
        decision = RouteDecision(
            mode=mode,  # type: ignore[arg-type]
            confidence=max(0.0, min(1.0, confidence)),
            reason=str(payload.get("reason") or "model route"),
            requires_approval=mode in ("design", "script"),
            suggested_tools=fallback.suggested_tools if mode == fallback.mode else [],
        )
        return decision, "llm"
    except Exception as error:  # noqa: BLE001 - the rules are the fallback
        log.warning("LLM routing failed, using rules: %s", error)
        return fallback, "rules"
