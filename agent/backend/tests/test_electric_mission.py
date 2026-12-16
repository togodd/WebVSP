import math
from types import SimpleNamespace

import pytest

from app.agent3.engineering_python import run_engineering_python
from app.domain.schemas import Project
from app.engineering import aerolib as al
from app.store.sqlite_store import Database

BASE = dict(
    empty_kg=225, payload_kg=80, battery_kg=100, pack_wh_kg=190,
    usable_fraction=0.85, sref_m2=11, aspect_ratio=10, cd0=0.032,
    oswald_e=0.8, cl_max=1.5, propeller_efficiency=0.8, drive_efficiency=0.93,
    auxiliary_kw=0.4, altitude_m=0, legs=[(4, 28, 2), (36, 32, 0)], reserve=(10, 25, 0),
)


def screen(**changes):
    return al.electric_mission(**{**BASE, **changes})


def hand_power_kw(mass, speed, climb):
    # Sea-level reference density, independent of the product atmosphere and mission functions.
    weight = mass * 9.80665
    q_area = 0.5 * 1.225 * speed**2 * 11
    lift_squared = weight**2 * (1 - (climb / speed)**2)
    drag = q_area * 0.032 + lift_squared / (q_area * math.pi * 0.8 * 10)
    return max(0, drag * speed + weight * climb) / (0.8 * 0.93 * 1000) + 0.4


@pytest.mark.parametrize('battery, payload', [(100, 80), (140, 80), (100, 105)])
def test_loading_drives_segment_power_and_reserve(battery, payload):
    result = screen(battery_kg=battery, payload_kg=payload)
    mass = 225 + battery + payload
    powers = [hand_power_kw(mass, speed, climb) for speed, climb in [(28, 2), (32, 0), (25, 0)]]
    task = (powers[0] * 4 + powers[1] * 36) / 60
    reserve = powers[2] / 6
    usable = battery * 0.19 * 0.85
    assert result['loaded_kg'] == mass
    assert result['nominal_kwh'] == pytest.approx(battery * 0.19)
    assert result['usable_kwh'] == pytest.approx(usable)
    assert [s['battery_kw'] for s in result['segments']] == pytest.approx(powers)
    assert result['peak_battery_kw'] == pytest.approx(max(powers))
    assert result['task_min'] == 40 and result['reserve_min'] == 10
    assert result['task_kwh'] == pytest.approx(task)
    assert result['reserve_kwh'] == pytest.approx(reserve)
    assert result['required_kwh'] == pytest.approx(task + reserve)
    assert result['margin_kwh'] == pytest.approx(usable - task - reserve)
    assert result['positive_margin'] is (usable > task + reserve)
    assert result['status'] == 'screening'


def test_duration_only_and_health_only_changes_are_independent():
    base = screen()
    shorter = screen(legs=[(4, 28, 2), (21, 32, 0)])
    assert shorter['reserve_kwh'] == base['reserve_kwh']
    assert shorter['margin_kwh'] - base['margin_kwh'] == pytest.approx(hand_power_kw(405, 32, 0) / 4)
    degraded = screen(state_of_health=0.5)
    assert degraded['required_kwh'] == base['required_kwh']
    assert degraded['usable_kwh'] == base['usable_kwh'] / 2
    assert degraded['margin_kwh'] < 0 and not degraded['positive_margin']


def test_steep_descent_counts_auxiliary_load_and_exact_fit_has_no_surplus():
    result = screen(legs=[(60, 30, -10)], reserve=None, auxiliary_kw=16.15)
    assert result['reserve_kwh'] == result['reserve_min'] == 0
    assert result['margin_kwh'] == 0 and not result['positive_margin']


def test_invalid_reserve_lift_cannot_be_counted_as_free_energy():
    blocked = screen(reserve=(10, 10, 0))
    assert blocked['status'] == 'fail' and blocked['segment'] == 'reserve'
    assert blocked['required_cl'] > BASE['cl_max'] and blocked['reason']
    assert not blocked['segments'] and not blocked['positive_margin']
    for key in ('task_kwh', 'reserve_kwh', 'required_kwh', 'margin_kwh', 'peak_battery_kw'):
        assert blocked[key] is None


@pytest.mark.parametrize('changes', [dict(usable_fraction=1.2), dict(legs=[]), dict(battery_kg=-1),
                                     dict(legs=[(20, 12, 12)]), dict(altitude_m=float('nan')),
                                     dict(state_of_health=0), dict(drive_efficiency=True), dict(reserve=(10, 20))])
def test_invalid_screen_inputs(changes):
    with pytest.raises(ValueError):
        screen(**changes)


def test_read_only_worker_returns_actual_calculations_even_when_script_prints_only_a_subset(tmp_path):
    db = Database(tmp_path / 'agent.db')
    db.init()
    db.save_project(Project(id='screen', name='Screen'))
    runtime = SimpleNamespace(state=SimpleNamespace(database=db))
    out = run_engineering_python(
        f'import aerolib as al\nbase={BASE!r}\n'
        'for pack in (100, 140):\n    base["battery_kg"] = pack\n    al.electric_mission(**base)\nprint("done")',
        runtime=runtime, project_id='screen', calculation_only=True, allow_work_write=False, workspace_write_mode='deny',
    )
    assert out['ok'], out
    assert not out['files_written'] and not out['ledger_updated']
    assert out['stdout'].strip() == 'done'
    assert [row['loaded_kg'] for row in out['electric_screens']] == [405, 445]
    assert out['electric_screens'][0]['inputs']['legs'] == [[4, 28, 2], [36, 32, 0]]
