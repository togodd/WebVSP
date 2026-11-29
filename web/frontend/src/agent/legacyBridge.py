import base64, contextlib, io, json, inspect
import openvsp as vsp
from openvsp_live import _resolve_path

def __bridge_python(code):
    buffer = io.StringIO()
    namespace = {"vsp": vsp, "__name__": "__main__"}
    try:
        with contextlib.redirect_stdout(buffer):
            try:
                value = eval(compile(code, '<agent>', 'eval'), namespace)
            except SyntaxError:
                exec(compile(code, '<agent>', 'exec'), namespace)
                value = None
        return {'ok': True, 'stdout': buffer.getvalue(), 'value': value}
    except Exception as error:
        return {'ok': False, 'stdout': buffer.getvalue(), 'error': str(error)}

def __bridge_call(api, args):
    if api == 'run_python':
        return __bridge_python(args['code'])
    if api == 'model_snapshot':
        geoms = []
        for geom_id in vsp.FindGeoms():
            geoms.append({'id': geom_id, 'name': vsp.GetGeomName(geom_id),
                          'type': vsp.GetGeomTypeName(geom_id)})
        return {'geoms': geoms, 'count': len(geoms)}
    if api == 'query_params':
        out = {}
        for name, group in (('TotalSpan', 'WingGeom'), ('TotalArea', 'WingGeom'),
                            ('Length', 'Design'), ('Diameter', 'Design')):
            pid = vsp.FindParm(args['geom_id'], name, group)
            if pid:
                out[group + '.' + name] = {'value': vsp.GetParmVal(pid), 'group': group, 'name': name}
        try:
            sections = vsp.GetXSecIDVec(vsp.GetXSecSurf(args['geom_id'], 0))
        except Exception:
            sections = []
        for index, section in enumerate(sections):
            for name in ('Sweep', 'Root_Chord', 'Tip_Chord', 'Span'):
                pid = vsp.FindParm(section, name, 'XSec')
                if pid:
                    out['XSec.' + name + '#' + str(index)] = {'value': vsp.GetParmVal(pid), 'group': 'XSec', 'name': name, 'index': index}
        return out
    if api == 'set_geom_parm':
        key = args['key']
        value = args['value']
        geom_id = args['geom_id']
        pid = ''
        if key.startswith('XSec.'):
            name, index = key[5:].split('#')
            sections = vsp.GetXSecIDVec(vsp.GetXSecSurf(geom_id, 0))
            pid = vsp.FindParm(sections[int(index)], name, 'XSec')
        else:
            group, name = key.split('.', 1)
            pid = vsp.FindParm(geom_id, name, group)
        if pid:
            vsp.SetParmValByID(pid, value)
            vsp.Update()
        return vsp.GetParmVal(pid) if pid else None
    if api == 'read_work_file':
        with open(_resolve_path(args['path']), 'rb') as handle:
            return base64.b64encode(handle.read()).decode()
    if api == 'set_wing_sections':
        surf = vsp.GetXSecSurf(args['geom_id'], 0)
        sections = vsp.GetXSecIDVec(surf)
        for section in sections:
            for name in ('Root_Chord', 'Tip_Chord'):
                pid = vsp.FindParm(section, name, 'XSec')
                if pid: vsp.SetParmValByID(pid, args['chord'])
        for section in sections:
            pid = vsp.FindParm(section, 'Span', 'XSec')
            if pid: vsp.SetParmValByID(pid, args['span'] / 2.0)
            if 'sweep' in args:
                sweep = vsp.FindParm(section, 'Sweep', 'XSec')
                if sweep: vsp.SetParmValByID(sweep, args['sweep'])
        return len(sections)
    if api == 'set_xsec_size':
        try:
            surf = vsp.GetXSecSurf(args['geom_id'], 0)
            sections = vsp.GetXSecIDVec(surf) if surf else []
        except Exception:
            return 0
        for section in sections:
            vsp.SetXSecWidthHeight(section, args['width'], args['height'])
        return len(sections)
    if api == 'set_named_parm':
        pid = vsp.FindParm(args['container'], args['name'], args['group'])
        if not pid:
            raise LookupError(args['group'] + '/' + args['name'] + ' not found')
        return vsp.SetParmValByID(pid, args['value'])
    if api == 'parm_index':
        return [[pid, vsp.GetParmName(pid), vsp.GetParmGroupName(pid)]
                for pid in vsp.GetGeomParmIDs(args['geom_id'])]
    if api == 'set_parms_by_id':
        for item in args['items']:
            vsp.SetParmValByID(item['parm_id'], item['value'])
        return len(args['items'])
    if api == 'write_work_file':
        with open(_resolve_path(args['path']), 'wb') as handle:
            handle.write(base64.b64decode(args['base64'], validate=True))
        return args["path"]
    fn = getattr(vsp, api, None)
    if fn is None:
        raise AttributeError('unknown API: ' + api)
    names = [n for n in inspect.signature(fn).parameters if n != "self"]
    kwargs = {k: v for k, v in args.items() if k in names}
    if len(kwargs) == len(args):
        return fn(**kwargs)
    return fn(*args.values())

def __bridge(api, args):
    try:
        return json.dumps({'ok': True, 'value': __bridge_call(api, args)}, default=str)
    except Exception as error:
        return json.dumps({'ok': False, 'error': str(error)})
