"""Tool errors and native solver reservations."""
from __future__ import annotations


from app.agent3.tools import ToolError


def test_tool_error_carries_a_code_for_the_model():
    error = ToolError("stop", code="TOOL_BUDGET", limit=1)
    assert error.data == {"code": "TOOL_BUDGET", "limit": 1}
    assert str(error) == "stop"


def test_native_sweep_precharge_counts_one_process_per_control_setting():
    from app.agent3.task_middleware import _tool_cost
    args = {
        'snapshot_ref': 'candidate',
        'options': {
            'analysis': 'vspaero_sweep',
            'conditions': {'alpha_start_deg': 0, 'alpha_end_deg': 4, 'alpha_points': 2},
            'flight_grid': {
                'beta_deg': [-5, 5], 'mach': [.1, .2], 'reynolds': [1e6, 2e6],
                'control': {'group_index': 0, 'deflection_deg': [-5, 5]},
            },
        },
    }
    assert _tool_cost('vsp_analyze', args) == {'tool': 1, 'analysis': 1, 'solver': 2}
