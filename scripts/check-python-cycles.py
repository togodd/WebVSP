#!/usr/bin/env python3
"""Detect runtime import cycles within the Agent application using Python's AST."""
import ast
from pathlib import Path

root = Path(__file__).resolve().parents[1] / 'agent/backend'
modules = {}
for path in (root / 'app').rglob('*.py'):
    module = '.'.join(path.relative_to(root).with_suffix('').parts)
    modules[module.removesuffix('.__init__')] = path
edges = {name: set() for name in modules}
for name, path in modules.items():
    package = name if path.name == '__init__.py' else name.rpartition('.')[0]
    def visit(node):
        if isinstance(node, ast.If) and ('TYPE_CHECKING' in ast.unparse(node.test)):
            for branch in node.orelse:
                visit(branch)
            return
        names = []
        if isinstance(node, ast.Import):
            names = [item.name for item in node.names]
        elif isinstance(node, ast.ImportFrom):
            prefix = node.module or ''
            if node.level:
                base = package.split('.')[:len(package.split('.')) - node.level + 1]
                prefix = '.'.join(base + ([prefix] if prefix else []))
            names = [prefix] + [prefix + '.' + item.name for item in node.names]
        for target in names:
            if target in modules and target != name:
                edges[name].add(target)
        for child in ast.iter_child_nodes(node):
            visit(child)
    visit(ast.parse(path.read_text()))
seen, stack, errors = set(), [], []
def walk(name):
    if name in stack:
        errors.append(' -> '.join(stack[stack.index(name):] + [name]))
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
for error in errors:
    print(error)
print(f'{len(modules)} Python modules; {len(errors)} runtime import cycles')
raise SystemExit(bool(errors))
