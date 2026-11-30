"""Bounded numeric expression evaluation without eval, attributes, or Python access."""
from __future__ import annotations

import ast
import math
import operator
import re
from typing import Any

_OPERATORS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul,
              ast.Div: operator.truediv, ast.FloorDiv: operator.floordiv,
              ast.Mod: operator.mod, ast.Pow: operator.pow,
              # Engineering notation: `50^2` means 50 squared. Python's own `^` is XOR,
              # which is never what a sizing calculation means.
              ast.BitXor: operator.pow}
_FUNCTIONS = {name: getattr(math, name) for name in (
    "sqrt", "sin", "cos", "tan", "asin", "acos", "atan", "atan2", "log", "log2", "log10",
    "exp", "degrees", "radians", "floor", "ceil", "hypot", "trunc")}
_FUNCTIONS["pow"] = pow
_FUNCTIONS.update(abs=abs, min=min, max=max)
# Accept the common `pi()` spelling as well as the constant `pi`; a model/script
# that writes a zero-argument call should not lose a turn to a schema retry.
_FUNCTIONS.update(pi=lambda: math.pi, e=lambda: math.e, tau=lambda: math.tau)
_CONSTANTS = {"pi": math.pi, "e": math.e, "tau": math.tau}

# Text pasted from documents, papers and chat uses typographic symbols.
_TYPOGRAPHY = str.maketrans({
    "×": "*", "·": "*", "÷": "/", "−": "-", "–": "-", "—": "-",
    "π": "pi", "²": "**2", "³": "**3", "√": "sqrt",
})
_FUNCTION_CALL = re.compile(r"\b(sqrt|abs|sin|cos|tan|asin|acos|atan|log|log2|log10|exp|pow|hypot)"
                            r"\s+(-?(?:\d+(?:\.\d*)?|\.\d+))")


def normalise(expression: str) -> str:
    """Accept the notation people actually type, without accepting Python code.

    `^` becomes `**` textually rather than at the tree level: Python's XOR binds
    differently from exponentiation, so `0.5*1.225*50^2` would otherwise square the
    whole product and quietly return a wrong number.
    """
    text = expression.translate(_TYPOGRAPHY).replace("^", "**")
    # `sqrt 9` reads like a formula; give it the parentheses Python requires.
    text = _FUNCTION_CALL.sub(r"\1(\2)", text)
    # Thousands separators only: a comma between arguments must survive.
    return re.sub(r"(?<=\d),(?=\d{3}(?!\d))", "", text)


def calculate(expression: str, variables: dict[str, float] | None = None) -> float:
    """Evaluate finite real arithmetic; variables and outputs carry no implicit units."""
    return calculate_all(expression, variables)["value"]


def calculate_all(expression: str, variables: dict[str, float] | None = None) -> dict[str, Any]:
    """Same arithmetic, but also return every name the expression assigned.

    A working line like `S = 1.6; AR = 2.5**2/S` is only useful if the caller can see
    `S` as well as the last value; returning one number makes callers re-run the same
    expression hoping for the rest.
    """
    value, assigned = _evaluate(expression, variables)
    return {"value": value, "assigned": assigned}


def _evaluate(expression: str, variables: dict[str, float] | None = None) -> tuple[float, dict[str, float]]:
    """Evaluate finite real arithmetic; variables and outputs carry no implicit units."""
    if not isinstance(expression, str) or not expression.strip() or len(expression) > 1000:
        raise ValueError("expression must contain 1–1000 characters")
    names = dict(_CONSTANTS)

    def finite(value):
        if type(value) not in (int, float):
            raise ValueError("only real numeric values are allowed")
        value = float(value)
        if not math.isfinite(value):
            raise ValueError("numeric values must be finite")
        return value

    for name, value in (variables or {}).items():
        if not isinstance(name, str) or not name.isidentifier() or name.startswith("_") or name in _FUNCTIONS or name in _CONSTANTS:
            raise ValueError("variable names must be identifiers and cannot override functions/constants")
        names[name] = finite(value)
    try:
        source = normalise(expression)
        # `V_H = 0.6` is an equation, not an assignment we can evaluate; say so clearly.
        for line in source.replace("\n", ";").split(";"):
            if line.count("=") - line.count("==") - line.count(">=") - line.count("<=") - line.count("!=") > 1:
                raise ValueError("write one '=' per line as `name = expression`; "
                                 "an equation with a computed left-hand side is not supported")
        # Engineers write working lines: `LH = ...; VH = ...; VH`. Accept a short
        # sequence of assignments plus a final value instead of one expression only.
        tree = ast.parse(source, mode="exec")
        body = [node for node in tree.body if not (isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant)
                                                   and isinstance(node.value.value, str))]
        if not body or len(body) > 40:
            raise ValueError("provide 1–40 numeric lines")
        if sum(1 for _ in ast.walk(tree)) > 3000:
            raise ValueError("expression is too complex")

        def visit(node):
            if isinstance(node, ast.Constant):
                return finite(node.value)
            if isinstance(node, ast.Name):
                if node.id in names:
                    return names[node.id]
                known = ", ".join(sorted(set(names) - set(_CONSTANTS) - set(_FUNCTIONS)))
                raise ValueError(f"unknown variable {node.id!r}"
                                 + (f"; defined: {known}" if known else "; pass it in variables"))
            if isinstance(node, ast.BinOp) and type(node.op) in _OPERATORS:
                return finite(_OPERATORS[type(node.op)](visit(node.left), visit(node.right)))
            if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
                return finite(visit(node.operand) * (-1 if isinstance(node.op, ast.USub) else 1))
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id not in _FUNCTIONS and not node.keywords:
                raise ValueError(f"unknown function {node.func.id!r}; available: "
                                 + ", ".join(sorted(_FUNCTIONS)))
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in _FUNCTIONS and not node.keywords and 0 <= len(node.args) <= 4:
                return finite(_FUNCTIONS[node.func.id](*(visit(arg) for arg in node.args)))
            if isinstance(node, (ast.List, ast.Tuple, ast.Set, ast.Dict)):
                raise ValueError("lists are not supported here; write the aggregation directly, e.g. max(a, b) or sum(a, b) or (a + b) / 2")
            if isinstance(node, ast.Compare):
                raise ValueError("comparisons are not numeric arithmetic; compute the value directly")
            if isinstance(node, ast.IfExp):
                raise ValueError("conditional expressions are not supported")
            raise ValueError(f"unsupported syntax near {type(node).__name__}; "
                             "use numbers, + - * / // % **, variables and named math functions")

        value = None
        assigned: dict[str, float] = {}
        for statement in body:
            if isinstance(statement, ast.Assign):
                if len(statement.targets) != 1 or not isinstance(statement.targets[0], ast.Name):
                    raise ValueError("assignments must be a single plain name, e.g. VH = ...")
                name = statement.targets[0].id
                if name.startswith("_") or name in _FUNCTIONS or name in _CONSTANTS:
                    raise ValueError(f"{name!r} cannot be redefined")
                value = visit(statement.value)
                names[name] = value
                assigned[name] = value
                continue
            if isinstance(statement, ast.Expr):
                value = visit(statement.value)
                continue
            raise ValueError("only numeric assignments and expressions are allowed")
        if value is None:
            raise ValueError("no numeric value was produced")
        return value, assigned
    except ZeroDivisionError as error:
        raise ValueError("division by zero") from error
    except (SyntaxError, ArithmeticError, TypeError, RecursionError) as error:
        raise ValueError(f"invalid numeric expression: {error}") from error
