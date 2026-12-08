#!/usr/bin/env python3
"""Enforce Python import acyclicity, directional layer boundaries, env-var SSOT, and SQLite hygiene."""
from __future__ import annotations

import ast
import re
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
BACKEND_ROOT = REPO_ROOT / "agent/backend"
WORKER_ROOT = REPO_ROOT / "agent"
VSPKIT_DIR = REPO_ROOT / "web/frontend/src/python/python"

_CREATE_A3_RE = re.compile(
    r'CREATE\s+(?:(?:TEMP|TEMPORARY|VIRTUAL)\s+)?TABLE(?:\s+IF\s+NOT\s+EXISTS)?\s+["\'`\[]?a3_',
    re.IGNORECASE,
)


def _in_pkg(mod: str, pkg: str) -> bool:
    return mod == pkg or mod.startswith(f"{pkg}.")


def _in_any_pkg(mod: str, pkgs: tuple[str, ...]) -> bool:
    return any(_in_pkg(mod, p) for p in pkgs)


def _collect_imports(
    path: Path,
    name: str,
    modules: dict[str, Path],
    *,
    include_type_checking: bool = False,
) -> set[str]:
    package = name if path.name == "__init__.py" else name.rpartition(".")[0]
    found: set[str] = set()
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))

    def visit(node: ast.AST) -> None:
        if (
            not include_type_checking
            and isinstance(node, ast.If)
            and "TYPE_CHECKING" in ast.unparse(node.test)
        ):
            for branch in node.orelse:
                visit(branch)
            return
        targets: list[str] = []
        if isinstance(node, ast.Import):
            targets = [item.name for item in node.names]
        elif isinstance(node, ast.ImportFrom):
            prefix = node.module or ""
            if node.level:
                parts = package.split(".")
                base = parts[: len(parts) - node.level + 1]
                prefix = ".".join(base + ([prefix] if prefix else []))
            targets = [prefix] + [f"{prefix}.{item.name}" if prefix else item.name for item in node.names]
        for target in targets:
            if target in modules and target != name:
                found.add(target)
        for child in ast.iter_child_nodes(node):
            visit(child)

    visit(tree)
    return found


def _find_cycles(modules: dict[str, Path]) -> tuple[dict[str, set[str]], list[str]]:
    edges = {name: _collect_imports(path, name, modules) for name, path in modules.items()}
    seen: set[str] = set()
    stack: list[str] = []
    cycles: list[str] = []

    def walk(name: str) -> None:
        if name in stack:
            cycles.append(" -> ".join(stack[stack.index(name) :] + [name]))
            return
        if name in seen:
            return
        stack.append(name)
        for target in sorted(edges[name]):
            walk(target)
        stack.pop()
        seen.add(name)

    for name in sorted(modules):
        walk(name)
    return edges, cycles


def _check_backend_boundaries(
    modules: dict[str, Path], runtime_edges: dict[str, set[str]],
) -> list[str]:
    violations: list[str] = []
    for name, path in sorted(modules.items()):
        all_targets = _collect_imports(path, name, modules, include_type_checking=True)
        runtime_targets = runtime_edges[name]

        for target in sorted(all_targets):
            if name == "app.primitives":
                violations.append(f"[primitives-leaf] {name} -> {target}")
            elif name == "app.config" and target != "app.primitives":
                violations.append(f"[config-leaf] {name} -> {target}")
            elif _in_pkg(name, "app.models") and _in_any_pkg(
                target, ("app.compute", "app.engineering", "app.agent3", "app.api", "app.bootstrap")
            ):
                violations.append(f"[models-boundary] {name} -> {target}")
            elif _in_pkg(name, "app.compute") and _in_any_pkg(
                target, ("app.agent3", "app.api", "app.bootstrap")
            ):
                violations.append(f"[compute-boundary] {name} -> {target}")
            elif _in_pkg(name, "app.engineering") and _in_any_pkg(
                target, ("app.agent3", "app.api", "app.compute", "app.bootstrap")
            ):
                violations.append(f"[engineering-boundary] {name} -> {target}")
            elif _in_pkg(name, "app.api.routers") and _in_any_pkg(
                target, ("app.agent3.routes", "app.agent3.design")
            ):
                violations.append(f"[router-boundary] {name} -> {target}")

        if name == "app.api.deps" and "app.bootstrap" in runtime_targets:
            violations.append("[deps-runtime-bootstrap] app.api.deps must only import app.bootstrap under TYPE_CHECKING")
    return violations


def _check_ast_invariants(
    backend_modules: dict[str, Path], worker_modules: dict[str, Path],
) -> list[str]:
    violations: list[str] = []

    def check_os_env(tree: ast.AST, rel: str, ssot_label: str = "config SSOT") -> None:
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module == "os":
                for alias in node.names:
                    if alias.name in {"getenv", "environ", "environb"}:
                        violations.append(
                            f"[env-ssot] {rel}:{node.lineno} from os import {alias.name} outside {ssot_label}"
                        )
            elif isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id == "os":
                if node.attr in {"getenv", "environ", "environb"}:
                    violations.append(f"[env-ssot] {rel}:{node.lineno} direct os.{node.attr} outside {ssot_label}")

    for name, path in sorted(backend_modules.items()):
        rel = path.relative_to(REPO_ROOT).as_posix()
        source = path.read_text(encoding="utf-8")
        tree = ast.parse(source, filename=str(path))

        if name not in {"app.config", "app.models.proxy"}:
            check_os_env(tree, rel)

        # No raw sqlite3.connect (or `from sqlite3 import connect`) outside store/{connection,migrations}.py
        if name not in {"app.store.connection", "app.store.migrations"}:
            for node in ast.walk(tree):
                if isinstance(node, ast.ImportFrom) and node.module == "sqlite3":
                    for alias in node.names:
                        if alias.name == "connect":
                            violations.append(
                                f"[sqlite-connect] {rel}:{node.lineno} from sqlite3 import connect outside store/connection.py"
                            )
                elif (
                    isinstance(node, ast.Call)
                    and isinstance(node.func, ast.Attribute)
                    and isinstance(node.func.value, ast.Name)
                    and node.func.value.id == "sqlite3"
                    and node.func.attr == "connect"
                ):
                    violations.append(f"[sqlite-connect] {rel}:{node.lineno} raw sqlite3.connect outside store/connection.py")

        # No private ._connect() outside app.agent3.* and app.store.* (nor inside store/maintenance.py)
        if not _in_any_pkg(name, ("app.agent3", "app.store")) or name == "app.store.maintenance":
            for node in ast.walk(tree):
                if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "_connect":
                    violations.append(f"[private-connect] {rel}:{node.lineno} calls private ._connect(); use open_connection()")

        # All a3_* table DDL must live exclusively in app/agent3/persistence/schema.py
        if name != "app.agent3.persistence.schema":
            for node in ast.walk(tree):
                if isinstance(node, ast.Constant) and isinstance(node.value, str) and _CREATE_A3_RE.search(node.value):
                    violations.append(f"[schema-ssot] {rel}:{node.lineno} defines a3_* DDL outside agent3/persistence/schema.py")

    for name, path in sorted(worker_modules.items()):
        rel = path.relative_to(REPO_ROOT).as_posix()
        if name == "native_worker.config":
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        # server.py legitimately forwards whitelisted parent env vars to vsp_runner subprocesses;
        # it must still never read config via os.getenv, os.environ.<method>(), or literal os.environ["..."].
        if name == "native_worker.server":
            for node in ast.walk(tree):
                if isinstance(node, ast.ImportFrom) and node.module == "os":
                    for alias in node.names:
                        if alias.name in {"getenv", "environ", "environb"}:
                            violations.append(
                                f"[env-ssot] {rel}:{node.lineno} from os import {alias.name} outside native_worker/config.py"
                            )
                elif isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id == "os":
                    if node.attr in {"getenv", "environb"}:
                        violations.append(f"[env-ssot] {rel}:{node.lineno} direct os.{node.attr} outside native_worker/config.py")
                elif (
                    isinstance(node, ast.Call)
                    and isinstance(node.func, ast.Attribute)
                    and isinstance(node.func.value, ast.Attribute)
                    and isinstance(node.func.value.value, ast.Name)
                    and node.func.value.value.id == "os"
                    and node.func.value.attr == "environ"
                    and node.func.attr != "copy"
                ):
                    violations.append(f"[env-ssot] {rel}:{node.lineno} os.environ.{node.func.attr}() outside native_worker/config.py")
                elif (
                    isinstance(node, ast.Subscript)
                    and isinstance(node.value, ast.Attribute)
                    and isinstance(node.value.value, ast.Name)
                    and node.value.value.id == "os"
                    and node.value.attr == "environ"
                    and isinstance(node.slice, ast.Constant)
                    and isinstance(node.slice.value, str)
                ):
                    violations.append(
                        f"[env-ssot] {rel}:{node.lineno} literal os.environ[{node.slice.value!r}] outside native_worker/config.py"
                    )
        else:
            check_os_env(tree, rel, "native_worker/config.py")

    return violations


def main() -> int:
    backend_modules: dict[str, Path] = {}
    for path in sorted((BACKEND_ROOT / "app").rglob("*.py")):
        module = ".".join(path.relative_to(BACKEND_ROOT).with_suffix("").parts).removesuffix(".__init__")
        backend_modules[module] = path

    worker_modules: dict[str, Path] = {}
    for path in sorted((WORKER_ROOT / "native_worker").rglob("*.py")):
        module = ".".join(path.relative_to(WORKER_ROOT).with_suffix("").parts).removesuffix(".__init__")
        worker_modules[module] = path

    vspkit_modules: dict[str, Path] = {}
    for path in sorted(VSPKIT_DIR.glob("vspkit*.py")):
        vspkit_modules[path.stem] = path

    backend_edges, backend_cycles = _find_cycles(backend_modules)
    _, worker_cycles = _find_cycles(worker_modules)
    _, vspkit_cycles = _find_cycles(vspkit_modules)

    boundary_errors = _check_backend_boundaries(backend_modules, backend_edges)
    invariant_errors = _check_ast_invariants(backend_modules, worker_modules)

    all_errors = (
        [f"backend cycle: {c}" for c in backend_cycles]
        + [f"native_worker cycle: {c}" for c in worker_cycles]
        + [f"vspkit cycle: {c}" for c in vspkit_cycles]
        + boundary_errors
        + invariant_errors
    )

    for err in all_errors:
        print(err)

    total = len(backend_modules) + len(worker_modules) + len(vspkit_modules)
    print(
        f"{total} Python modules ({len(backend_modules)} backend, {len(worker_modules)} native_worker, "
        f"{len(vspkit_modules)} vspkit); {len(all_errors)} architecture/cycle errors"
    )
    return 1 if all_errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
