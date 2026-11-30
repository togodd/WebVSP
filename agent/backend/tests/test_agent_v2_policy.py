"""Effect boundaries must agree before dispatch and after checkpoint replay."""
from app.agent3.models import ToolSpec
from app.agent3.tools import Registry
from app.agent3.workspace_tools import register_workspace_tools


def test_workspace_destructive_calls_require_review_but_new_files_do_not():
    registry = Registry()
    register_workspace_tools(registry, lambda *args: {})
    for name in ("workspace_apply_change", "workspace_restore", "workspace_save_candidate", "workspace_write_text"):
        assert registry.needs_approval(registry.get(name))
    save = registry.get("workspace_save_candidate")
    assert not registry.needs_approval(save, {"path": "new.vsp3"})
    assert registry.needs_approval(save, {"overwrite": True})
    assert registry.needs_approval(save, {"overwrite": "true"})
    write = registry.get("workspace_write_text")
    assert not registry.needs_approval(write, {"mode": "create"})
    assert registry.needs_approval(write, {"mode": "overwrite"})
    assert registry.needs_approval(ToolSpec(name="python_run", effect="execute", description="run", family="python"), {})


def test_all_native_topology_edits_have_a_model_facing_schema():
    from app.agent3.design.model_schema import operation_schema
    from app.agent3.design.request_schemas import EditComponent

    operations = [{"kind": "add_geometry", "ref": "w", "type": "WING"},
                  {"kind": "rename_geometry", "target": {"geometry_id": "existing-wing"}, "name": "MainWing"}]
    EditComponent.model_validate({"candidate_ref": "candidate", "operations": operations})
    kinds = operation_schema(edit=True)["items"]["properties"]["kind"]["enum"]
    assert all(op["kind"] in kinds for op in operations)


def test_transform_operation_accepts_the_json_array_shape_it_advertises():
    from app.agent3.design.request_schemas import EditComponent

    parsed = EditComponent.model_validate({
        "candidate_ref": "candidate",
        "operations": [{
            "kind": "transform_geometry",
            "target": {"geometry_id": "wing"},
            "translation": [1, 2, 3],
            "rotation_deg": [0, 0, 90],
        }],
    })
    operation = parsed.operations[0]
    assert operation.translation == (1, 2, 3)
    assert operation.rotation_deg == (0, 0, 90)


def test_render_annotations_accept_the_json_array_shape_they_advertise():
    from app.agent3.design.render_tool import RenderInput

    parsed = RenderInput.model_validate({
        "snapshot_ref": "base_" + "a" * 32,
        "annotations": {
            "length_unit": "m",
            "cg": [0.8, 0, 0.02],
            "neutral_point": [0.95, 0, 0.02],
        },
    })
    assert parsed.annotations.cg == (0.8, 0, 0.02)
    assert parsed.annotations.neutral_point == (0.95, 0, 0.02)
