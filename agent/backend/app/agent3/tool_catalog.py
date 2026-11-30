"""Historical discovery API catalogue; model tools are always bound from model_tools."""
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


def group_for(name):
    return next((group for group,names in GROUPS.items() if name in names), "core" if name in CORE else "extension")
