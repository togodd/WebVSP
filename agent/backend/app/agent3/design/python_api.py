"""Read the shipped browser Python surface without importing or running it."""
from __future__ import annotations

import ast
from functools import lru_cache
from pathlib import Path

from app.agent3.tools import ToolError


def _public_functions(module: ast.Module):
    return {
        node.name: node for node in module.body
        if isinstance(node, ast.FunctionDef) and not node.name.startswith("_")
    }


@lru_cache(maxsize=1)
def _catalogue():
    paths = (
        Path(__file__).with_name("python_surface"),
        Path(__file__).resolve().parents[5] / "web/frontend/src/python/python",
    )
    root = next((path for path in paths if path.is_dir()), None)
    if root is None:
        raise ToolError("The browser Python API sources are unavailable.", code="ACTION_UNAVAILABLE")

    def parse(name):
        return ast.parse((root / (name + ".py")).read_text(encoding="utf-8"))

    def describe(node, exported):
        description = ast.get_docstring(node) or ""
        return {"name": exported, "signature": f"{exported}({ast.unparse(node.args)})",
                "description": description.split("\n\n", 1)[0][:180]}

    kit = parse("vspkit")
    components = _public_functions(parse("vspkit_components"))
    helpers = _public_functions(kit)
    for node in kit.body:
        if isinstance(node, ast.ImportFrom) and node.module == "vspkit_components":
            helpers.update((item.asname or item.name, components[item.name]) for item in node.names)
        if isinstance(node, ast.Assign) and isinstance(node.value, ast.Name) and node.value.id in helpers:
            helpers.update((target.id, helpers[node.value.id]) for target in node.targets
                           if isinstance(target, ast.Name) and not target.id.startswith("_"))
    native = {}
    table = parse("live_api_table")
    for node in table.body:
        if isinstance(node, ast.Assign) and any(isinstance(target, ast.Name) and target.id == "FUNCTIONS" for target in node.targets):
            native.update((name, {"name": name}) for name in ast.literal_eval(node.value))
    # Handwritten overloads and compatibility functions share the same import name.
    native.update((name, describe(node, name)) for name, node in _public_functions(parse("openvsp_live")).items())
    return {"vspkit": {name: describe(node, name) for name, node in helpers.items()}, "openvsp": native}


def inspect_python_api(args):
    catalogue = _catalogue()[args["module"]]
    query = args.get("query", "").strip().removeprefix("vk.").removeprefix("vsp.").casefold()
    names = sorted((name for name in catalogue if query in name.casefold()),
                   key=lambda name: (name.casefold() != query, not name.casefold().startswith(query), name))
    return {"module": args["module"], "matches": [catalogue[name] for name in names[:12]], "total": len(names)}
