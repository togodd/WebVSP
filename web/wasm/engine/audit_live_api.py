#!/usr/bin/env python3
"""Audit the signature-driven Python bridge against VSP_Geom_API.h.

For every function the generator bridges it checks that

  * the header declares it, and the shape's parameter types are the declaration's
    leading parameters (a trailing run of defaulted parameters may be dropped);
  * the shape's return type is the declared one;
  * no out-parameter (non-const reference) is passed as an input, except for the
    natives that only read the reference;
  * the generated C++ table has an entry under the function's shape, that entry
    is in the file the generator writes, and its lambda takes the shape's
    parameter list;
  * shapes, aliases and file-argument positions all point at things that exist,
    and no shape is declared without a function using it.

Run from the repository root:  python3 web/wasm/engine/audit_live_api.py
Exit status 1 lists every problem.
"""
import ast
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
HEADER = ROOT / 'src/geom_api/VSP_Geom_API.h'
TABLE = ROOT / 'web/frontend/src/dualWasmProbe/python/live_api_table.py'
CPP = ROOT / 'web/wasm/engine/live_api_table.inc'
FACADE = ROOT / 'web/frontend/src/dualWasmProbe/python/openvsp_live.py'

sys.path.insert(0, str(Path(__file__).resolve().parent))
import gen_live_api as gen  # noqa: E402


def declarations():
    """name -> (return type, [(type, name)], raw parameter text)."""
    header = HEADER.read_text()
    header = re.sub(r'/\*.*?\*/', '', header, flags=re.S)
    header = re.sub(r'//[^\n]*', '', header)
    found = {}
    for ret, name, args in re.findall(r'\bextern\s+([^;]*?)\b([A-Za-z_]\w*)\s*\(([^;]*)\)\s*;',
                                      header, re.S):
        params = []
        ok = True
        raw_args = [a for a in args.split(',') if a.strip()] if args.strip() != 'void' else []
        for raw in raw_args:
            parts = raw.split('=')[0].strip().rsplit(' ', 1)
            if len(parts) != 2:
                ok = False
                break
            params.append((gen.simple_type(parts[0]), parts[1].strip().lstrip('&')))
        if ok:
            found.setdefault(name, (gen.simple_type(ret), params, raw_args))
    return found


def cpp_entries():
    """shape -> {name: lambda parameter text}."""
    entries = {}
    for shape, body in re.findall(
            r'static const std::map< string, std::function< [^{]*?> > kApi_(\w+) = \{(.*?)\n\};',
            CPP.read_text(), re.S):
        entries[shape] = {name: ' '.join(params.split()) for name, params, _ in re.findall(
            r'\{ "(\w+)", \[\]\( ([^)]*) \) \{(.*?)\} \},', body, re.S)}
    return entries


def table():
    namespace = {}
    exec(compile(TABLE.read_text(), str(TABLE), 'exec'), namespace)
    return (namespace['SHAPES'], namespace['FUNCTIONS'], namespace['ALIASES'],
            namespace['FILE_ARGUMENTS'])


def main():
    problems = []
    decls = declarations()
    shapes, functions, aliases, file_arguments = table()
    entries = cpp_entries()
    source = gen.CPP_OUT.read_text()

    for name, shape in sorted(functions.items()):
        if name not in decls:
            problems.append(f'{name}: bridged but not declared in VSP_Geom_API.h')
            continue
        ret, params, raw_args = decls[name]
        types = [t for t, _ in params]
        shape_types = list(shapes[shape][0])
        shape_ret = shapes[shape][1]
        if shape_ret != ret:
            problems.append(f'{name}: shape {shape} returns {shape_ret}, header says {ret}')
        if types[:len(shape_types)] != shape_types:
            problems.append(f'{name}: shape {shape} takes {shape_types}, header starts {types}')
            continue
        # Everything the shape drops has to be optional in the declaration.
        for index in range(len(shape_types), len(raw_args)):
            if '=' not in raw_args[index]:
                problems.append(f'{name}: shape {shape} drops a parameter without a default: '
                                f'{raw_args[index].strip()}')
        # A non-const reference is an out-parameter unless the native only reads it.
        if name not in gen.INPUT_ONLY_REFERENCES:
            for index, raw in enumerate(raw_args[:len(shape_types)]):
                if gen.is_output_param(raw):
                    problems.append(f'{name}: shape {shape} passes out-parameter '
                                    f'{index} ({raw.strip()}) as an input')
        if name not in entries.get(shape, {}):
            problems.append(f'{name}: no C++ table entry under kApi_{shape}')
        if f'"{name}"' not in source:
            problems.append(f'{name}: missing from the generated C++ source')

    for shape, items in entries.items():
        if shape not in shapes:
            problems.append(f'kApi_{shape}: generated but not declared in SHAPES')
        for name in items:
            if functions.get(name) != shape:
                problems.append(f'kApi_{shape} carries {name}, which maps to {functions.get(name)}')

    for shape, target in aliases.items():
        if shape not in shapes:
            problems.append(f'alias {shape}: names a shape the table does not declare')
        elif target not in gen.ARGUMENT_LISTS:
            problems.append(f'alias {shape}: points at missing parameter list {target}')

    used = set(functions.values())
    for shape in sorted(set(shapes) - used):
        problems.append(f'shape {shape}: declared but no function uses it')

    for name, positions in file_arguments.items():
        if name not in functions:
            problems.append(f'FILE_ARGUMENTS: {name} is not bridged')
            continue
        types = shapes[functions[name]][0]
        for index in positions:
            if index >= len(types) or types[index] != 'string':
                problems.append(f'FILE_ARGUMENTS: {name} argument {index} is not a string')

    for node in ast.parse(FACADE.read_text()).body:
        if isinstance(node, ast.FunctionDef) and node.name in functions:
            problems.append(f'{node.name}: both hand-written and generated')

    for problem in problems:
        print(problem)
    print(f'\n{len(functions)} bridged functions, {len(shapes)} shapes, '
          f'{len(problems)} problem(s)')
    return 1 if problems else 0


if __name__ == '__main__':
    sys.exit(main())
