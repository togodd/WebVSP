import pytest

from app.agent3.atmosphere import AtmosphereError, flight_state, standard_atmosphere


def test_sea_level_matches_the_isa_table():
    state = standard_atmosphere(0)
    assert state["temperature_k"] == pytest.approx(288.15, abs=1e-6)
    assert state["pressure_pa"] == pytest.approx(101325, rel=1e-6)
    assert state["density_kg_m3"] == pytest.approx(1.225, rel=1e-3)
    assert state["sound_speed_mps"] == pytest.approx(340.29, rel=1e-3)


def test_eleven_kilometres_matches_the_tropopause():
    state = standard_atmosphere(11000)
    assert state["temperature_k"] == pytest.approx(216.65, abs=1e-3)
    assert state["pressure_pa"] == pytest.approx(22632, rel=2e-3)


def test_above_the_tropopause_stays_isothermal():
    state = standard_atmosphere(15000)
    assert state["temperature_k"] == pytest.approx(216.65, abs=1e-3)
    assert state["pressure_pa"] < standard_atmosphere(11000)["pressure_pa"]


def test_flight_state_derives_mach_reynolds_and_dynamic_pressure():
    state = flight_state(0, 100, cref_m=3.0)
    assert state["mach"] == pytest.approx(0.2939, abs=1e-3)
    assert state["dynamic_pressure_pa"] == pytest.approx(6125, rel=1e-3)
    # rho*V/cref gives the chord Reynolds number directly.
    assert state["reynolds"] == pytest.approx(state["re_per_m"] * 3.0, rel=1e-6)


def test_reynolds_grows_with_altitude_for_a_fixed_speed():
    low = flight_state(0, 100, cref_m=3.0)["reynolds"]
    high = flight_state(10000, 100, cref_m=3.0)["reynolds"]
    assert high < low


def test_bad_inputs_are_rejected():
    with pytest.raises(AtmosphereError):
        standard_atmosphere(-1000)
    with pytest.raises(AtmosphereError):
        standard_atmosphere(25000)
    with pytest.raises(AtmosphereError):
        flight_state(0, -5)
    with pytest.raises(AtmosphereError):
        flight_state(0, 100, cref_m=0)


def test_the_tool_returns_the_derived_flight_state(tmp_path):
    from types import SimpleNamespace

    from app.agent3.models import ToolCall
    from app.agent3.store import AgentStore
    from app.agent3.tools_impl import build_registry
    from app.store.sqlite_store import Database

    db = Database(tmp_path / "a.db")
    db.init()
    runtime = SimpleNamespace(state=SimpleNamespace(database=db), store=AgentStore(tmp_path / "agent.db"),
                              _browser_session=None, _browser_binding=False)
    registry = build_registry(runtime, "p")
    result = registry.execute(ToolCall(name="atmosphere", arguments={"altitude_m": 0, "speed_mps": 100, "cref_m": 3.0}), "t")
    assert result.ok, result
    values = result.data["values"]
    assert values["mach"] == pytest.approx(0.2939, abs=1e-3)
    assert values["reynolds"] > 1e7
