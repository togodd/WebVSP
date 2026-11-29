"""Deterministic tool discovery; effect and permission checks stay in the registry."""
from __future__ import annotations

import json
import re

from langchain.agents.middleware import AgentMiddleware
from langchain_core.messages import HumanMessage, ToolMessage

CORE = {'capability_find','context_get','tool_group_activate','skill_list','skill_load','kb_search',
        'calculate','atmosphere','ask_user','task_context','task_update','task_budget','model_inspect',
        'artifact_get','write_todos'}
GROUPS = {
    'inspect_live': {'geometry_inspect','workspace_list','workspace_read','model_open'},
    'sizing_trade': {'sizing_estimate','sizing_estimate_general','performance_evaluate','tail_sizing',
                     'constraint_analysis','stability_trim','geometry_comp_mass'},
    'design_cad': {'vsp_render_views','vsp_python','design_snapshot','design_new_base','design_candidate_create','design_component_edit',
                   'design_candidate_inspect','design_candidate_list','design_candidate_preview','design_candidate_apply'},
    'aero_eval': {'vsp_analyze','design_candidate_analyze','design_candidate_compare','analysis_submit','analysis_get_run',
                  'analysis_list','analysis_cancel','analysis_status','evidence_verify','artifact_build_report'},
    'workspace_ops': {'workspace_save_candidate','workspace_mkdir','workspace_write_text','workspace_plan_change',
                      'workspace_apply_change','workspace_restore','python_run','skill_run','operation_get_receipt'},
}
HINTS = {
    'inspect_live': r'当前|现有|读取|查看|inspect|current|existing|Wing|777|eCRM',
    'sizing_trade': r'估算|约束|翼载|质量|重心|配平|稳定|constraint|sizing|mass|trim|stability|density|stall|失速',
    'design_cad': r'建模|空白|创建|候选|改型|修改|飞翼|设计|candidate|create|modify|geometry|design|wing',
    'aero_eval': r'求解|扫描|气动|比较|收敛|分析|VSPAERO|sweep|aerodynamic|solver|analyse|analyz|compar',
    'workspace_ops': r'保存|文件|另存|目录|Python|save|file|workspace|folder',
}
EXPLICIT_TOOLS = {
    'python_run': r'python|pyodide',
    'design_candidate_apply': r'应用|替换实时|apply|replace\s+(?:the\s+)?live',
}


def group_for(name):
    return next((group for group,names in GROUPS.items() if name in names), 'core' if name in CORE else 'extension')


def intent_text(text: str) -> str:
    # A prohibition is not a request to expose that capability. This only ranks
    # tools; the registry and HITL remain the authority for effects/permissions.
    return re.sub(r'(?:不要|不必|无需|禁止|不得|不允许|不运行|不调用|不建模|不替换|不应用)[^，。；;,\n]*|\b(?:do not|don\x27t|without)\b[^,.;\n]*', '', text, flags=re.I)


class ToolDisclosureMiddleware(AgentMiddleware):
    def wrap_model_call(self, request, handler):
        messages = request.messages
        last = next((m for m in reversed(messages) if isinstance(m,HumanMessage)), None)
        text = intent_text(str(last.content)) if last else ''
        groups = {g for g,p in HINTS.items() if re.search(p,text,re.I)}
        selected = set(CORE)
        discovered = set()
        for message in messages:
            if not isinstance(message, ToolMessage) or getattr(message,'status',None) == 'error':
                continue
            artifact = getattr(message,'artifact',None) or {}
            if artifact.get('ok') is False: continue
            data = artifact.get('data')
            if data is None:
                try: data = json.loads(message.content).get('data')
                except (ValueError,TypeError,AttributeError): continue
            if not isinstance(data,dict): continue
            if message.name == 'tool_group_activate' and data.get('group') in GROUPS:
                groups.add(data['group'])
                discovered.update(GROUPS[data['group']])
            if message.name == 'capability_find':
                discovered.update(t['name'] for t in data.get('tools',[]) if isinstance(t,dict) and isinstance(t.get('name'),str))
            # Keep tools already used in this conversation available for readback/recovery.
            if message.name: selected.add(message.name)
        for group in groups: selected.update(GROUPS[group])
        # CAD/file intent alone does not request live replacement or arbitrary
        # Python. Explicit discovery can still expose them; HITL remains in force.
        for name, pattern in EXPLICIT_TOOLS.items():
            if name not in discovered and not re.search(pattern,text,re.I):selected.discard(name)
        selected.update(discovered)
        tools = [t for t in request.tools if getattr(t,'name',None) in selected]
        return handler(request.override(tools=tools))
