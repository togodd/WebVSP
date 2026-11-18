#!/usr/bin/env python3
"""Generate the signature-driven Python bridge for the OpenVSP geometry API.

The hand-written bridge in engine.cpp / syncProbe.ts / openvsp_live.py covers the
geometry work that needs argument packing or result decoding. Everything that is
a plain "string in, value out" call is covered here instead: this script reads
the native declarations, keeps the ones with simple input-only parameters, and
emits

  web/wasm/engine/live_api_table.inc                  C++ dispatch table
  web/frontend/src/dualWasmProbe/python/live_api_table.py   Python facade table

Both files are generated together, so the argument shapes cannot drift. Run it
from the repository root:

    python3 web/wasm/engine/gen_live_api.py
"""
import ast
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
HEADER = ROOT / 'src/geom_api/VSP_Geom_API.h'
FACADE = ROOT / 'web/frontend/src/dualWasmProbe/python/openvsp_live.py'
CPP_OUT = ROOT / 'web/wasm/engine/live_api_table.inc'
PY_OUT = ROOT / 'web/frontend/src/dualWasmProbe/python/live_api_table.py'
SMOKE_OUT = ROOT / 'web/wasm/engine/api_smoke_spec.json'

# Input shapes the generic bridge understands. The key is the Python signature
# the facade exposes; the value lists the C++ parameter types.
SHAPES = {
    'v': [],
    'b': ['bool'],
    'iii': ['int', 'int', 'int'],
    'iiiS': ['int', 'int', 'int'],
    'ibi': ['int', 'bool', 'int'],
    'ddd': ['double', 'double', 'double'],
    'iiEb': ['int', 'int', 'vec3d', 'bool'],
    'svv': ['string', 'vector<vec3d>', 'vector<vec3d>'],
    'siv': ['string', 'int', 'vector<vec3d>'],
    'ssvi': ['string', 'string', 'vector<vec3d>', 'int'],
    'Evd': ['string', 'double'],
    'Evs': ['string', 'string'],
    'EvsI': ['string', 'string', 'int'],
    'idddb': ['int', 'double', 'double', 'double', 'bool'],
    'idddd': ['int', 'double', 'double', 'double', 'double'],
    'id': ['int', 'double'],
    'iddd': ['int', 'double', 'double', 'double'],
    'iE': ['int', 'vec3d'],
    'iEddddb': ['int', 'vec3d', 'double', 'double', 'double', 'double', 'bool'],
    'ssiS': ['string', 'string', 'int'],
    'sisiS': ['string', 'int', 'string', 'int'],
    'sssiS': ['string', 'string', 'string', 'int'],
    'siiI': ['string', 'int', 'int'],
    'ssiI': ['string', 'string', 'int'],
    'siiE': ['string', 'int', 'int'],
    'ssiE': ['string', 'string', 'int'],
    'siis': ['string', 'int', 'int', 'string'],
    'siid': ['string', 'int', 'int', 'double'],
    'siiD': ['string', 'int', 'int'],
    'sid': ['string', 'int', 'double'],
    'siD': ['string', 'int'],
    'sisi': ['string', 'int', 'string', 'int'],
    'sss': ['string', 'string', 'string'],
    'sssissi': ['string', 'string', 'string', 'int', 'string', 'string', 'int'],
    'sssissiS': ['string', 'string', 'string', 'int', 'string', 'string', 'int'],
    'siEiidd': ['string', 'int', 'vec3d', 'int', 'int', 'double', 'double'],
    'siEdI': ['string', 'int', 'vec3d', 'double'],
    'siEddI': ['string', 'int', 'vec3d', 'double', 'double'],
    'sivd': ['string', 'int', 'vector<vec3d>', 'double'],
    'sivL': ['string', 'int', 'vector<vec3d>', 'vector<double>'],
    'sivdd': ['string', 'int', 'vector<vec3d>', 'double', 'double'],
    'sivLL': ['string', 'int', 'vector<vec3d>', 'vector<double>', 'vector<double>'],
    'nnI': ['int', 'int'],
    'idd': ['int', 'double', 'double'],
    'iEv': ['int'],
    'ssI': ['string', 'string'],
    'sddS': ['string', 'double', 'double'],
    'idS': ['int', 'double'],
    'sdI': ['string', 'double'],
    'sidI': ['string', 'int', 'double'],
    'issS': ['int', 'string', 'string'],
    'iVint': ['int'],
    'siVint': ['string', 'int'],
    'ssB': ['string', 'string'],
    'iB': ['int'],
    'isi': ['int', 'string', 'int'],
    'sibsD': ['string', 'int', 'bool', 'string'],
    'sdbibsD': ['string', 'double', 'bool', 'int', 'bool', 'string'],
    'sssd': ['string', 'string', 'string', 'double'],
    'sssD': ['string', 'string', 'string'],
    'svL': ['string', 'vector<double>'],
    'sEEEEdd': ['string', 'vec3d', 'vec3d', 'vec3d', 'vec3d', 'double', 'double'],
    'siibb': ['string', 'int', 'int', 'bool', 'bool'],
    'ssii': ['string', 'string', 'int', 'int'],
    'ssd': ['string', 'string', 'double'],
    'siLLL': ['string', 'int', 'vector<double>', 'vector<double>', 'vector<double>'],
    'siiLL': ['string', 'int', 'int', 'vector<double>', 'vector<double>'],
    'siLLi': ['string', 'int', 'vector<double>', 'vector<double>', 'int'],
    'EEii': ['vec3d', 'vec3d', 'int', 'int'],
    'vEE': ['vector<vec3d>', 'vec3d', 'vec3d'],
    'EiD': ['vec3d', 'int'],
    'ddddv': ['double', 'double', 'double', 'double', 'vector<vec3d>'],
    'isidddd': ['int', 'string', 'int', 'double', 'double', 'double', 'double'],
    'Vii': ['vector<int>', 'int'],
    'Vint0': [],
    'sivB': ['string', 'int', 'vector<vec3d>'],
    's': ['string'],
    'i': ['int'],
    'n': ['string', 'int'],
    'ss': ['string', 'string'],
    'sb': ['string', 'bool'],
    'ns': ['int', 'string'],
    'nn': ['int', 'int'],
    'ib': ['int', 'bool'],
    'sii': ['string', 'int', 'int'],
    'sis': ['string', 'int', 'string'],
    'sd': ['string', 'double'],
    'sdd': ['string', 'double', 'double'],
    'sbi': ['string', 'bool', 'int'],
    'siiS': ['string', 'int', 'int'],
    'I0': [],
    'S0': [],
    'B0': [],
    'V0': [],
    'L': ['string'],
    'Li': ['string', 'int'],
    'E': ['string'],
    'D0': [],
    'd': ['double'],
    'I1': ['int'],
    'D1': ['int'],
    'Dd': ['double'],
    'Ddd': ['double', 'double'],
    'Ei': ['string', 'int'],
    'Ed': ['string', 'double'],
    'Vint': ['string'],
    'ssi': ['string', 'string', 'int'],
    'iss': ['int', 'string', 'string'],
    'sidd': ['string', 'int', 'double', 'double'],
    'siii': ['string', 'int', 'int', 'int'],
    'siiii': ['string', 'int', 'int', 'int', 'int'],
    'Ev': ['string'],
    'EvI': ['string', 'int'],
    'sv': ['string', 'vector<vec3d>'],
    'sL': ['string', 'int', 'vector<double>'],
    'S': ['string'],
    'I': ['string'],
    'D': ['string'],
    'B': ['string'],
    'SS': ['string', 'string'],
    'Si': ['string', 'int'],
    'Ii': ['string', 'int'],
    'N': ['int'],
    'Vi': ['int'],
    'V': [],
    'Vs': ['string'],
}

RETURNS = {'v': 'void', 'b': 'void', 'iii': 'void', 'iiiS': 'string', 'ibi': 'string',
           'svv': 'void', 'siv': 'void', 'ssvi': 'void',
           'Evd': 'vector<vec3d>', 'Evs': 'vector<vec3d>', 'EvsI': 'vector<vec3d>',
           'idddb': 'vector<vec3d>', 'idddd': 'vector<vec3d>',
           'id': 'void', 'iddd': 'void', 'iE': 'void', 'iEddddb': 'void',
           'ssiS': 'string', 'sisiS': 'string', 'sssiS': 'string',
           'siiI': 'int', 'ssiI': 'int', 'siiE': 'vec3d', 'ssiE': 'vec3d',
           'siis': 'void', 'siid': 'void', 'sid': 'void', 'sisi': 'void', 'sss': 'void',
           'sssissi': 'void', 'sssissiS': 'string', 'siiD': 'double', 'siD': 'double',
           'siEiidd': 'int', 'siEdI': 'int', 'siEddI': 'int', 'nnI': 'int',
           'sivd': 'void', 'sivL': 'void', 'sivdd': 'void', 'sivLL': 'void',
           'idd': 'void', 'iEv': 'vec3d',
           'ssI': 'int', 'sddS': 'string', 'idS': 'string', 'sdI': 'int', 'sidI': 'int',
           'issS': 'string', 'iVint': 'vector<int>', 'siVint': 'vector<int>', 'ssB': 'bool',
           'iB': 'bool', 'isi': 'void', 'sibsD': 'double', 'sdbibsD': 'double',
           'sssd': 'void', 'sssD': 'double', 'svL': 'void', 'sEEEEdd': 'void',
           'siibb': 'void', 'ssii': 'void', 'ssd': 'void',
           'siLLL': 'vector<vec3d>', 'siiLL': 'vector<vec3d>', 'siLLi': 'void',
           'EEii': 'vector<vec3d>', 'vEE': 'vector<double>', 'EiD': 'double',
           'ddddv': 'vector<double>',
           'isidddd': 'string', 'Vii': 'void', 'Vint0': 'vector<int>', 'sivB': 'vector<bool>',
           'ddd': 'void', 'iiEb': 'string',
           's': 'void', 'i': 'void', 'n': 'void', 'ss': 'void', 'sb': 'void',
           'ns': 'void', 'nn': 'void', 'ib': 'void', 'sii': 'void',
           'sis': 'void', 'sd': 'void', 'sdd': 'void', 'ssi': 'void', 'iss': 'void',
           'sidd': 'void', 'sv': 'void', 'sL': 'void', 'd': 'void',
           'siii': 'void', 'siiii': 'void',
           'sbi': 'int', 'siiS': 'string',
           'S': 'string', 'SS': 'string', 'Si': 'string', 'N': 'string', 'S0': 'string',
           'I': 'int', 'Ii': 'int', 'D': 'double', 'B': 'bool', 'I0': 'int', 'B0': 'bool',
           'L': 'vector<double>', 'Li': 'vector<double>', 'E': 'vec3d',
           'Ei': 'vec3d', 'Ed': 'vec3d', 'Vint': 'vector<int>', 'Ev': 'vector<vec3d>',
           'EvI': 'vector<vec3d>', 'D0': 'double', 'D1': 'double', 'Dd': 'double',
           'Ddd': 'double', 'I1': 'int',
           'V': 'vector<string>', 'Vs': 'vector<string>', 'Vi': 'vector<string>',
           'V0': 'vector<string>'}

# Parameters that name a file. The Python facade resolves these inside /work
# before dispatch, so a bridged call cannot read or write outside the workspace.
FILE_PARAMS = frozenset({'file_name', 'filename', 'fname'})

# A path stored as text and resolved later against the model file rather than
# opened now: rewriting it would change its meaning.
FILE_ARGUMENT_EXCEPTIONS = frozenset({'SetBackground3DRelativePath'})

# A non-const reference that the native only reads: the section setters copy the
# points they are given, so they fit the ordinary input shapes.
INPUT_ONLY_REFERENCES = frozenset({'SetXSecPnts', 'SetBORXSecPnts'})

# Coordinates out-parameters (`double &u_out`) are not representable here; those
# APIs keep their hand-written bridges.
def is_output_param(raw):
    """A non-const reference parameter writes back; those APIs stay hand-written."""
    raw = raw.split('=')[0].strip()
    parts = [p for p in raw.split() if p]
    if len(parts) < 2:
        return False
    type_text = ' '.join(parts[:-1])
    return '&' in type_text and not re.search(r'\bconst\b', type_text)


TEMPLATES = ('vector<string>', 'vector<double>', 'vector<int>', 'vector<bool>', 'vector<vec3d>', 'vector<vec2d>',
             'vector<vector<double>>', 'vector<vector<string>>')


def simple_type(raw):
    text = re.sub(r'\bconst\b', '', raw).replace('&', '').strip()
    text = re.sub(r'\bstd::', '', text)
    text = re.sub(r'\s+', ' ', text)
    flat = text.replace(' ', '')
    for name in TEMPLATES:
        if flat == name:
            return name
    return text


def parse():
    header = HEADER.read_text()
    header = re.sub(r'/\*.*?\*/', '', header, flags=re.S)
    header = re.sub(r'//[^\n]*', '', header)
    facade = FACADE.read_text()
    have = {node.name for node in ast.parse(facade).body if isinstance(node, ast.FunctionDef)}
    decls = re.findall(r'\bextern\s+([^;]*?)\b([A-Za-z_]\w*)\s*\(([^;]*)\)\s*;', header, re.S)
    seen = {}
    for ret, name, args in decls:
        params = []
        names = []
        defaults = []
        if args.strip() and args.strip() != 'void':
            for raw in args.split(','):
                if is_output_param(raw) and name not in INPUT_ONLY_REFERENCES:
                    params = None
                    break
                text = raw.split('=')[0].strip()
                parts = text.rsplit(' ', 1)
                if len(parts) != 2:
                    params = None
                    break
                params.append(simple_type(parts[0]))
                names.append(parts[1].strip())
                piece = raw.split('=', 1)
                defaults.append(piece[1].strip() if len(piece) == 2 else None)
        if params is None:
            continue
        seen.setdefault(name, set()).add((simple_type(ret), tuple(params), tuple(defaults), tuple(names)))
    rows = []
    for name, variants in seen.items():
        if name in have or len(variants) != 1:
            continue
        ret, params, defaults, names = next(iter(variants))
        # Trailing parameters with defaults can be dropped: the C++ declaration
        # supplies them, which is how SetDriverGroup(geom, section, driver0)
        # reaches the (string,int,int) shape.
        for length in range(len(params), -1, -1):
            if any(default_value(text) is None for text in defaults[length:]):
                continue
            for shape, want in SHAPES.items():
                if tuple(want) == params[:length] and RETURNS[shape] == ret:
                    file_args = () if name in FILE_ARGUMENT_EXCEPTIONS else tuple(
                        i for i in range(length)
                        if names[i].lstrip('&').split('::')[-1].lower() in FILE_PARAMS)
                    rows.append((name, shape, defaults, file_args))
                    break
            else:
                continue
            break
    rows.sort()
    return rows


def default_value(text):
    """Turn a native default literal into something the facade can apply."""
    if text is None:
        return None
    text = text.strip()
    if text == 'true':
        return ('lit', True)
    if text == 'false':
        return ('lit', False)
    if re.fullmatch(r'-?\d+', text):
        return ('lit', int(text))
    if re.fullmatch(r'-?\d*\.\d*', text) or re.fullmatch(r'-?\d+e-?\d+', text):
        return ('lit', float(text))
    if text in ('string()', '""', "''"):
        return ('lit', '')
    if re.fullmatch(r'[A-Za-z_]\w*', text):
        # An enum or constant name; resolved from the facade at call time.
        return ('name', text)
    return None


CPP_HEAD = '''// Generated by web/wasm/engine/gen_live_api.py from src/geom_api/VSP_Geom_API.h.
// Do not edit: change the generator and rerun it.
//
// One line per native function whose parameters are all plain inputs and whose
// return is a scalar or a string list. The shape letter is the Python signature
// the facade exposes; `liveApi` dispatches on it.
'''

PY_HEAD = '''"""Generated by web/wasm/engine/gen_live_api.py from src/geom_api/VSP_Geom_API.h.

Maps a function name to its argument shape. openvsp_live.py builds the public
wrappers from this table, so the native names stay exactly as declared.
"""

# shape -> (parameter types, return type)
SHAPES = {
'''


def cpp_tables(rows):
    groups = {}
    for name, shape, _, _ in rows:
        groups.setdefault(shape, []).append(name)
    out = [CPP_HEAD]
    for shape in sorted(groups):
        names = groups[shape]
        out.append(f'\n// {shape}: {RETURNS[shape]} (' + ', '.join(SHAPES[shape]) + f')  -- {len(names)} functions')
    return out, groups


def write_cpp(rows):
    out, groups = cpp_tables(rows)
    params = {'v': '', 'b': 'bool a', 'iii': 'int a, int b, int c',
              'svv': 'const string &a, const vector<vec3d> &b, const vector<vec3d> &c',
              'siv': 'const string &a, int b, const vector<vec3d> &c',
              'ssvi': 'const string &a, const string &b, const vector<vec3d> &c, int d',
              'Evd': 'const string &a, double b', 'Evs': 'const string &a, const string &b',
              'EvsI': 'const string &a, const string &b, int c',
              'idddb': 'int a, double b, double c, double d, bool e',
              'idddd': 'int a, double b, double c, double d, double e',
              'id': 'int a, double b', 'iddd': 'int a, double b, double c, double d',
              'iE': 'int a, const vec3d &b',
              'iEddddb': 'int a, const vec3d &b, double c, double d, double e, double f, bool g',
              'ssiS': 'const string &a, const string &b, int c',
              'sisiS': 'const string &a, int b, const string &c, int d',
              'sssiS': 'const string &a, const string &b, const string &c, int d',
              'siiI': 'const string &a, int b, int c', 'siiE': 'const string &a, int b, int c',
              'ssiI': 'const string &a, const string &b, int c',
              'ssiE': 'const string &a, const string &b, int c',
              'siis': 'const string &a, int b, int c, const string &d',
              'siid': 'const string &a, int b, int c, double d',
              'siiD': 'const string &a, int b, int c',
              'sid': 'const string &a, int b, double c',
              'siD': 'const string &a, int b',
              'sisi': 'const string &a, int b, const string &c, int d',
              'sss': 'const string &a, const string &b, const string &c',
              'sssissi': 'const string &a, const string &b, const string &c, int d, '
                         'const string &e, const string &f, int g',
              'siEiidd': 'const string &a, int b, const vec3d &c, int d, int e, double f, double g',
              'siEdI': 'const string &a, int b, const vec3d &c, double d',
              'siEddI': 'const string &a, int b, const vec3d &c, double d, double e',
              'sivd': 'const string &a, int b, const vector<vec3d> &c, double d',
              'sivL': 'const string &a, int b, const vector<vec3d> &c, const vector<double> &d',
              'sivdd': 'const string &a, int b, const vector<vec3d> &c, double d, double e',
              'sivLL': 'const string &a, int b, const vector<vec3d> &c, const vector<double> &d, '
                       'const vector<double> &e',
              'nnI': 'int a, int b', 'idd': 'int a, double b, double c', 'iEv': 'int a',
              'ssI': 'const string &a, const string &b', 'sddS': 'const string &a, double b, double c',
              'idS': 'int a, double b', 'sdI': 'const string &a, double b',
              'sidI': 'const string &a, int b, double c',
              'issS': 'int a, const string &b, const string &c', 'iVint': 'int a',
              'siVint': 'const string &a, int b', 'ssB': 'const string &a, const string &b',
              'iB': 'int a', 'isi': 'int a, const string &b, int c',
              'sibs': 'const string &a, int b, bool c, const string &d',
              'sdbibs': 'const string &a, double b, bool c, int d, bool e, const string &f',
              'sibsD': 'const string &a, int b, bool c, const string &d',
              'sdbibsD': 'const string &a, double b, bool c, int d, bool e, const string &f',
              'sssd': 'const string &a, const string &b, const string &c, double d',
              'sssD': 'const string &a, const string &b, const string &c',
              'svL': 'const string &a, const vector<double> &b',
              'sEEEEdd': 'const string &a, const vec3d &b, const vec3d &c, const vec3d &d, '
                         'const vec3d &e, double f, double g',
              'siibb': 'const string &a, int b, int c, bool d, bool e',
              'ssii': 'const string &a, const string &b, int c, int d',
              'ssd': 'const string &a, const string &b, double c',
              'siLLL': 'const string &a, int b, const vector<double> &c, const vector<double> &d, '
                       'const vector<double> &e',
              'siiLL': 'const string &a, int b, int c, const vector<double> &d, '
                       'const vector<double> &e',
              'siLLi': 'const string &a, int b, const vector<double> &c, const vector<double> &d, int e',
              'EEii': 'const vec3d &a, const vec3d &b, int c, int d',
              'vEE': 'const vector<vec3d> &a, const vec3d &b, const vec3d &c',
              'EiD': 'const vec3d &a, int b',
              'ddddv': 'double a, double b, double c, double d, const vector<vec3d> &e',
              'isidddd': 'int a, const string &b, int c, double d, double e, double f, double g',
              'Vii': 'const vector<int> &a, int b', 'Vint0': '',
              'sivB': 'const string &a, int b, const vector<vec3d> &c',
              'ibi': 'int a, bool b, int c', 'ddd': 'double a, double b, double c',
              'iiEb': 'int a, int b, const vec3d &c, bool d',
              's': 'const string &a', 'i': 'int a', 'n': 'const string &a, int b',
              'ss': 'const string &a, const string &b', 'sb': 'const string &a, bool b',
              'ns': 'int a, const string &b', 'nn': 'int a, int b', 'ib': 'int a, bool b',
              'sii': 'const string &a, int b, int c',
              'sdd': 'const string &a, double b, double c',
              'dd': 'double a, double b',
              'sbi': 'const string &a, bool b, int c',
              'siiS': 'const string &a, int b, int c',
              'si': 'const string &a, int b',
              'sd': 'const string &a, double b',
              'ssi': 'const string &a, const string &b, int c',
              'iss': 'int a, const string &b, const string &c',
              'sidd': 'const string &a, int b, double c, double d',
              'siii': 'const string &a, int b, int c, int d',
              'siiii': 'const string &a, int b, int c, int d, int e',
              'd': 'double a',
              'sv': 'const string &a, const vector<vec3d> &b',
              'sL': 'const string &a, int b, const vector<double> &c',
              'sis': 'const string &a, int b, const string &c', 'sd': 'const string &a, double b'}
    call = {'v': '', 'b': 'a', 'iii': 'a, b, c', 'ibi': 'a, b, c', 'ddd': 'a, b, c',
            'svv': 'a, b, c', 'siv': 'a, b, c', 'ssvi': 'a, b, c, d',
            'Evd': 'a, b', 'Evs': 'a, b', 'EvsI': 'a, b, c',
            'idddb': 'a, b, c, d, e', 'idddd': 'a, b, c, d, e',
            'id': 'a, b', 'iddd': 'a, b, c, d', 'iE': 'a, b',
            'iEddddb': 'a, b, c, d, e, f, g',
            'ssiS': 'a, b, c', 'sisiS': 'a, b, c, d', 'sssiS': 'a, b, c, d',
            'siiI': 'a, b, c', 'siiE': 'a, b, c', 'ssiI': 'a, b, c', 'ssiE': 'a, b, c',
            'siis': 'a, b, c, d', 'siid': 'a, b, c, d', 'siiD': 'a, b, c',
            'sid': 'a, b, c', 'siD': 'a, b', 'sisi': 'a, b, c, d', 'sss': 'a, b, c',
            'sssissi': 'a, b, c, d, e, f, g',
            'siEiidd': 'a, b, c, d, e, f, g', 'siEdI': 'a, b, c, d', 'siEddI': 'a, b, c, d, e',
            'sivd': 'a, b, c, d', 'sivL': 'a, b, c, d', 'sivdd': 'a, b, c, d, e',
            'sivLL': 'a, b, c, d, e', 'nnI': 'a, b', 'idd': 'a, b, c', 'iEv': 'a',
            'ssI': 'a, b', 'sddS': 'a, b, c', 'idS': 'a, b', 'sdI': 'a, b', 'sidI': 'a, b, c',
            'issS': 'a, b, c', 'iVint': 'a', 'siVint': 'a, b', 'ssB': 'a, b', 'iB': 'a',
            'isi': 'a, b, c', 'sibs': 'a, b, c, d', 'sdbibs': 'a, b, c, d, e, f',
            'sibsD': 'a, b, c, d', 'sdbibsD': 'a, b, c, d, e, f',
            'sssd': 'a, b, c, d', 'sssD': 'a, b, c', 'svL': 'a, b',
            'sEEEEdd': 'a, b, c, d, e, f, g', 'siibb': 'a, b, c, d, e', 'ssii': 'a, b, c, d',
            'ssd': 'a, b, c', 'siLLL': 'a, b, c, d, e', 'siiLL': 'a, b, c, d, e',
            'EEii': 'a, b, c, d', 'vEE': 'a, b, c', 'EiD': 'a, b', 'ddddv': 'a, b, c, d, e',
            'isidddd': 'a, b, c, d, e, f, g', 'Vii': 'a, b', 'Vint0': '',
            'sivB': 'a, b, c',
            'siLLi': 'a, b, c, d, e',
            'iiEb': 'a, b, c, d', 's': 'a', 'i': 'a', 'n': 'a, b', 'ss': 'a, b', 'sb': 'a, b',
            'ns': 'a, b', 'nn': 'a, b', 'ib': 'a, b', 'sii': 'a, b, c',
            'sis': 'a, b, c', 'sd': 'a, b', 'sdd': 'a, b, c', 'ssi': 'a, b, c',
            'dd': 'a, b', 'si': 'a, b', 'sbi': 'a, b, c', 'siiS': 'a, b, c',
            'iss': 'a, b, c', 'sidd': 'a, b, c, d', 'd': 'a', 'sv': 'a, b', 'sL': 'a, b, c',
            'siii': 'a, b, c, d', 'siiii': 'a, b, c, d, e'}
    # Shapes with the same parameters share one argument signature.
    alias = {'iiiS': 'iii', 'sssissiS': 'sssissi', 'nnI': 'nn', 'iEv': 'i',
             'ssI': 'ss', 'ssB': 'ss', 'sssD': 'sss', 'sisI': 'sis',
             'sddS': 'sdd', 'sibsD': 'sibs', 'sdbibsD': 'sdbibs', 'ssiS': 'ssi', 'siiI': 'sii', 'siiE': 'sii', 'siiD': 'sii',
             'ssiI': 'ssi', 'ssiE': 'ssi',
             'S': 's', 'I': 's', 'D': 's', 'B': 's', 'SS': 'ss', 'Si': 'n', 'Ii': 'n',
             'N': 'i', 'Vi': 'i', 'V': 'v', 'Vs': 's', 'S0': 'v', 'I0': 'v', 'B0': 'v',
             'V0': 'v', 'L': 's', 'Li': 'n', 'E': 's', 'D0': 'v', 'I1': 'i',
             'D1': 'i', 'Dd': 'd', 'Ddd': 'dd', 'Ei': 'si', 'Ed': 'sd', 'Vint': 's',
             'Ev': 's', 'EvI': 'si'}
    for shape in sorted(SHAPES):
        names = groups.get(shape, [])
        argshape = alias.get(shape, shape)
        out.append(f'\nstatic const std::map< string, std::function< {RETURNS[shape]}('
                   f'{params[argshape]}) > > kApi_{shape} = {{')
        for name in names:
            ret = RETURNS[shape]
            if name in INPUT_ONLY_REFERENCES:
                # The native takes the points by non-const reference; hand it a copy.
                out.append(f'    {{ "{name}", []( {params[argshape]} ) '
                           f'{{ vector<vec3d> points( b ); vsp::{name}(a, points); }} }},')
                continue
            body = f'vsp::{name}({call[argshape]})'
            if ret == 'void':
                out.append(f'    {{ "{name}", []( {params[argshape]} ) {{ {body}; }} }},')
            else:
                out.append(f'    {{ "{name}", []( {params[argshape]} ) {{ return {body}; }} }},')
        out.append('};')
    CPP_OUT.write_text('\n'.join(out) + '\n')


def write_py(rows):
    out = [PY_HEAD]
    for shape in sorted(SHAPES):
        types = SHAPES[shape]
        args = ', '.join(f"'{t}'" for t in types)
        inner = '(' + args + (',' if len(types) == 1 else '') + ')'
        out.append(f"    '{shape}': ({inner}, '{RETURNS[shape]}'),")
    out.append('}\n')
    out.append('# name -> shape, sorted for a stable diff')
    out.append('FUNCTIONS = {')
    for name, shape, _, _ in rows:
        out.append(f"    '{name}': '{shape}',")
    out.append('}')
    out.append('')
    out.append('# name -> per-parameter default: None (required), ("lit", value) or ("name", CONSTANT)')
    out.append('DEFAULTS = {')
    for name, shape, defaults, _ in rows:
        if not any(default_value(d) for d in defaults):
            continue
        rendered = ', '.join(repr(default_value(d)) for d in defaults)
        out.append(f"    '{name}': ({rendered},),")
    out.append('}')
    out.append('')
    out.append('# name -> positions of file arguments, resolved inside /work before dispatch')
    out.append('FILE_ARGUMENTS = {')
    for name, _, _, file_args in rows:
        if file_args:
            rendered = ', '.join(str(i) for i in file_args)
            out.append(f"    '{name}': ({rendered},),")
    out.append('}')
    PY_OUT.write_text('\n'.join(out) + '\n')


def smoke_spec():
    """Every extern function with simple parameter types, for the smoke test.

    Unlike the bridge table this keeps output parameters, overloads and complex
    types, so the smoke run can build correctly typed arguments for every name.
    """
    header = HEADER.read_text()
    header = re.sub(r'/\*.*?\*/', '', header, flags=re.S)
    header = re.sub(r'//[^\n]*', '', header)
    decls = re.findall(r'\bextern\s+([^;]*?)\b([A-Za-z_]\w*)\s*\(([^;]*)\)\s*;', header, re.S)
    spec = {}
    for ret, name, args in decls:
        params = []
        for raw in ([] if args.strip() in ('', 'void') else args.split(',')):
            parts = [p for p in raw.split('=')[0].split() if p]
            if len(parts) < 2:
                continue
            params.append(simple_type(' '.join(parts[:-1])))
        spec.setdefault(name, params)
    return spec


def main():
    rows = parse()
    SMOKE_OUT.write_text(json.dumps(smoke_spec(), indent=1, sort_keys=True) + '\n')
    write_cpp(rows)
    write_py(rows)
    counts = {}
    for _, shape, _, _ in rows:
        counts[shape] = counts.get(shape, 0) + 1
    print(f'{len(rows)} functions bridged generically')
    for shape in sorted(counts, key=lambda s: -counts[s]):
        print(f'  {shape:4s} {counts[shape]:4d}  {RETURNS[shape]} ({", ".join(SHAPES[shape])})')
    return 0


if __name__ == '__main__':
    sys.exit(main())
