"""Numeric expression correctness and refusal of Python capabilities."""
import math

import pytest

from app.agent3.calculator import calculate


@pytest.mark.parametrize("expression,variables,expected", [
    ("b**2 / AR", {"b": 12, "AR": 8}, 18),
    ("sqrt(16) + sin(pi/2) - cos(0)", {}, 4),
    ("degrees(atan2(1, 1))", {}, 45),
    ("log(8, 2) + log10(100) + abs(-2)", {}, 7),
    ("max(2, 3) + min(4, 5) + floor(2.8) + ceil(1.2)", {}, 11),
    ("-3 // 2 + 7 % 3 + +2", {}, 1),
    ("exp(0) + radians(180) + tau/2 - pi", {}, 1 + math.pi),
])
def test_arithmetic_and_named_math(expression, variables, expected):
    assert calculate(expression, variables) == pytest.approx(expected)


def test_constant_call_spellings_do_not_cost_a_retry():
    assert calculate("pi()") == pytest.approx(math.pi)
    assert calculate("e()") == pytest.approx(math.e)
    assert calculate("tau()") == pytest.approx(math.tau)


def test_oswald_efficiency_can_shadow_eulers_number():
    assert calculate("e") == pytest.approx(math.e)
    assert calculate("e = 0.8; e") == pytest.approx(0.8)
    assert calculate("e = 0.8; AR = 10; 1/(pi*e*AR)") == pytest.approx(1 / (math.pi * 0.8 * 10))
    assert calculate("e", {"e": 0.75}) == pytest.approx(0.75)
    assert calculate("e()") == pytest.approx(math.e)


@pytest.mark.parametrize("expression", [
    "__import__('os').system('id')", "(1).__class__", "open('file')", "sqrt.__globals__",
    "[1, 2][0]", "[x for x in [1]]", "lambda: 1", "obj.value = 1", "True", "'text'",
    "sqrt(x=4)", "unknown + 1", "1/0", "sqrt(-1)", "exp(1000)", "10**10000000",
    "(-1)**0.5", "1e309", "", "1+" * 1000 + "1", "1+" * 3000 + "1",
])
def test_rejects_python_access_nonfinite_and_unbounded_expressions(expression):
    with pytest.raises(ValueError):
        calculate(expression)


@pytest.mark.parametrize("variables", [{"x": True}, {"x": "3"}, {"x": float("nan")},
                                       {"x": float("inf")}, {"pi": 3}, {"sin": 1}, {"_private": 1}])
def test_variables_are_finite_numbers_and_cannot_replace_functions(variables):
    with pytest.raises(ValueError):
        calculate("1", variables)


def test_caret_is_exponentiation_not_xor():
    """`50^2` must square 50, and must not square the whole neighbouring product."""
    assert calculate("0.5*1.225*50^2") == pytest.approx(1531.25)
    assert calculate("2^10") == pytest.approx(1024)
    assert calculate("2^3^2") == pytest.approx(512)  # right associative, like **
    assert calculate("10^-2") == pytest.approx(0.01)


def test_typographic_and_formula_notation_is_accepted():
    assert calculate("0.5×1.225×50²") == pytest.approx(1531.25)
    assert calculate("π*2") == pytest.approx(math.tau)
    assert calculate("sqrt 9") == pytest.approx(3)
    assert calculate("1,200/4") == pytest.approx(300)


def test_function_arguments_and_errors_stay_usable():
    assert calculate("hypot(3,4)") == pytest.approx(5)
    assert calculate("pow(2,10)") == pytest.approx(1024)
    assert calculate("log2(8)") == pytest.approx(3)
    with pytest.raises(ValueError) as unknown:
        calculate("foo(1)")
    assert "unknown function" in str(unknown.value) and "sqrt" in str(unknown.value)


def test_multi_line_working_with_assignments_returns_the_last_value():
    """Engineers write working lines, not one expression: V_H needs intermediate steps."""
    assert calculate("LH = 2 - 1; VH = 0.1344*LH/(0.72*0.25); VH") == pytest.approx(0.7466667, rel=1e-4)
    assert calculate("a = 2; b = a^3; a + b") == pytest.approx(10)
    with pytest.raises(ValueError):
        calculate("import os")
    with pytest.raises(ValueError):
        calculate("pi = 3")


def test_a_working_line_returns_every_assigned_name():
    from app.agent3.calculator import calculate_all
    outcome = calculate_all("S = 1.6; AR = 2.5**2/S; AR")
    assert outcome["value"] == pytest.approx(3.90625)
    assert outcome["assigned"]["S"] == pytest.approx(1.6)
    assert outcome["assigned"]["AR"] == pytest.approx(3.90625)


def test_engineering_comments_do_not_change_assignment_validation():
    assert calculate("# b=1.2, AR=6; assumptions\nS = 1.2**2/6 # area=0.24; m²\nS") == pytest.approx(.24)
    assert calculate("# ignored open('secret') = x = y\nx = 2; x+1") == 3
    for expression in ("x = y = 2", "x.y = 2", "(a + b) = 2", "a == 2"):
        with pytest.raises(ValueError):
            calculate(expression)


def test_tuple_unpacking_and_reassignment_are_supported():
    assert calculate("a, b = 3, 4; a**2 + b**2") == 25
    assert calculate("a, b = (3, 4); a*b") == 12
    assert calculate("x = 1; x = x + 1; x") == 2
    for expression in ("a, b = 1", "a, a = 1, 2", "a, 2 = 1, 2"):
        with pytest.raises(ValueError):
            calculate(expression)


def test_isa_and_angle_helpers_are_dimensionally_explicit():
    assert calculate("isa_temp(0)") == pytest.approx(288.15)
    assert calculate("isa_rho(0)") == pytest.approx(1.225, rel=1e-3)
    assert calculate("isa_pressure(11000)") == pytest.approx(22632.1, rel=1e-4)
    assert calculate("deg(pi/2)") == pytest.approx(90)
    assert calculate("rad(180)") == pytest.approx(math.pi)
    with pytest.raises(ValueError):
        calculate("isa_rho(25000)")


def test_the_tool_surfaces_the_intermediates(tmp_path):
    from types import SimpleNamespace

    from app.agent3.models import ToolCall
    from app.agent3.store import AgentStore
    from app.agent3.tools_impl import build_registry
    from app.store.sqlite_store import Database

    db = Database(tmp_path / "a.db")
    db.init()
    runtime = SimpleNamespace(state=SimpleNamespace(database=db), store=AgentStore(tmp_path / "agent.db"),
                              _browser_session=None, _browser_binding=False)
    result = build_registry(runtime, "p").execute(
        ToolCall(name="calculate", arguments={"expression": "W_S = 40/1.6; AR = 2.5**2/1.6; AR"}), "t")
    assert result.ok, result
    assert result.data["assigned"]["W_S"] == pytest.approx(25.0)
    assert result.data["assigned"]["AR"] == pytest.approx(3.90625)
