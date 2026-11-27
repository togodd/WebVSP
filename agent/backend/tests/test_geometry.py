"""Geometry plans and builds: the plan is data, the build is API calls."""
from __future__ import annotations

import pytest

from app.compute.host import RecordingHost
from app.domain.schemas import Concept, Layout, Propulsion
from app.skills.geometry.build import GeometryBuildError, build_geometry
from app.skills.geometry.plan import plan_geometry
from app.skills.requirements.analyze import analyze
from app.skills.sizing.sizing import size_concept

BENCHMARK_A = (
    "设计一架 10 kg、巡航速度 50 km/h、续航 2 小时的电动固定翼无人机，"
    "常规布局，载荷 1 kg，最大翼展 3 米。"
)


def _sizing(text: str = BENCHMARK_A):
    analysis = analyze(text)
    analysis.requirements.aircraft.sizing_profile = "small_prop_fixed_wing_v1"
    concept = Concept(
        id="concept-1",
        name="A",
        layout=analysis.requirements.aircraft.layout or Layout.conventional,
        propulsion=analysis.requirements.propulsion.type,
    )
    return analysis.requirements, size_concept(analysis.requirements, concept)


def test_conventional_plan_has_wing_tails_and_body():
    requirements, sizing = _sizing()
    plan = plan_geometry(requirements, sizing)
    keys = [component.key for component in plan.components]
    assert keys == ["wing", "htail", "vtail", "fuselage"]
    assert plan.expected["wing.span"] == pytest.approx(sizing.span_m, abs=1e-3)
    assert any(surface.kind == "elevator" for surface in plan.control_surfaces)
    assert any(surface.kind == "rudder" for surface in plan.control_surfaces)


def test_flying_wing_plan_has_a_pod_and_elevons():
    analysis = analyze("25 kg，续航 5 小时，巡航 25 km/h，飞翼布局，电动")
    analysis.requirements.aircraft.sizing_profile = "small_prop_fixed_wing_v1"
    concept = Concept(id="c", name="W", layout=Layout.flying_wing, propulsion=Propulsion.electric)
    sizing = size_concept(analysis.requirements, concept)
    plan = plan_geometry(analysis.requirements, sizing)
    assert [component.key for component in plan.components] == ["wing", "pod"]
    assert [surface.kind for surface in plan.control_surfaces] == ["elevon", "elevon"]


def test_build_calls_the_api_in_order():
    requirements, sizing = _sizing()
    plan = plan_geometry(requirements, sizing)
    ids = iter(["id-wing", "id-htail", "id-vtail", "id-fuselage"])

    class Host(RecordingHost):
        def call(self, api, arguments):
            self.calls.append((api, dict(arguments)))
            if api == "AddGeom":
                return next(ids)
            if api in ("set_wing_sections", "set_named_parm", "set_parms_by_id", "AddSubSurf", "Update"):
                return None
            if api == "GetParmVal":
                key = "TotalSpan" if arguments["name"] == "TotalSpan" else (
                    "TotalArea" if arguments["name"] == "TotalArea" else "Length")
                expected = plan.expected.get(
                    f"{ { 'id-wing': 'wing', 'id-htail': 'htail', 'id-vtail': 'vtail', 'id-fuselage': 'fuselage'}[arguments['geom_id']] }.{ {'TotalSpan':'span','TotalArea':'area','Length':'length'}[arguments['name']] }"
                )
                return expected
            return None

    host = Host()
    result = build_geometry(host, plan)
    apis = [api for api, _ in host.calls]
    assert apis[0] == "AddGeom"
    assert apis.count("AddGeom") == 4
    # Wings use the batched section setter; other components use direct lookups.
    assert apis.count("set_wing_sections") == 3
    assert "set_named_parm" in apis
    assert "AddSubSurf" in apis and "Update" in apis
    assert result.geoms["wing"] == "id-wing"
    assert all(result.checks.values())


def test_build_fails_when_a_parameter_did_not_apply():
    requirements, sizing = _sizing()
    plan = plan_geometry(requirements, sizing)

    class Host(RecordingHost):
        def call(self, api, arguments):
            self.calls.append((api, dict(arguments)))
            if api == "AddGeom":
                return f"id-{len(self.calls)}"
            if api == "GetParmVal":
                return 999.0
            return None

    result = build_geometry(Host(), plan)
    assert not all(result.checks.values())
    assert result.warnings


def test_build_reports_api_failures():
    requirements, sizing = _sizing()
    plan = plan_geometry(requirements, sizing)

    class Host(RecordingHost):
        def call(self, api, arguments):
            from app.compute.host import HostError

            raise HostError("page is closed")

    from app.compute.host import HostError

    with pytest.raises(HostError, match="page is closed"):
        build_geometry(Host(), plan)


def test_export_reads_the_model_back():
    requirements, sizing = _sizing()
    plan = plan_geometry(requirements, sizing)

    class Host(RecordingHost):
        def call(self, api, arguments):
            self.calls.append((api, dict(arguments)))
            if api == "AddGeom":
                return f"id-{len(self.calls)}"
            if api == "GetParmVal":
                return None
            if api == "read_work_file":
                return "VlNQMy1tb2RlbA=="  # "VSP3-model"
            return None

    result = build_geometry(Host(), plan, export_to="/work/design.vsp3")
    assert result.model_path == "/work/design.vsp3"
    assert result.model_bytes == b"VSP3-model"
