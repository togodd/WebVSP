"""Native-shaped facade over the live page model.

Scripts import this as ``openvsp`` and call it the way they call the desktop
module: ``ExecAnalysis``, result getters, ``SetParmVal(geom, name, group, value)``.
Everything runs on the page's own OpenVSP model and engine thread.

Differences from the desktop module are deliberate: analysis input and output
handling depends on the analysis policy, and a crash or out-of-memory in an
analysis takes the page session with it.
"""
import json
import struct
import sys
from collections import namedtuple

from sync_bridge import request

# A parse-scoped cache avoids stale ResultsMgr data across console commands or
# GUI edits. Entries never outlive the synchronous parse that populated them.
_RESULT_PARSE_CACHE = None


SET_ALL = 0
INT_DATA, DOUBLE_DATA, STRING_DATA, VEC3D_DATA, INT_MATRIX_DATA, DOUBLE_MATRIX_DATA = 1, 2, 3, 4, 5, 6
# Keep in step with APIDefines.h PARM_TYPE.
PARM_DOUBLE_TYPE, PARM_INT_TYPE, PARM_BOOL_TYPE, PARM_FRACTION_TYPE = 0, 1, 2, 3
PARM_LIMITED_INT_TYPE, PARM_NOTEQ_TYPE, PARM_POWER_INT_TYPE = 4, 5, 6

# Keep in step with APIDefines.h XSEC_CRV_TYPE and SUBSURF_TYPE.
XS_UNDEFINED = -1
(XS_POINT, XS_CIRCLE, XS_ELLIPSE, XS_SUPER_ELLIPSE, XS_ROUNDED_RECTANGLE,
 XS_GENERAL_FUSE, XS_FILE_FUSE, XS_FOUR_SERIES, XS_SIX_SERIES, XS_BICONVEX,
 XS_WEDGE, XS_EDIT_CURVE, XS_FILE_AIRFOIL, XS_CST_AIRFOIL, XS_VKT_AIRFOIL,
 XS_FOUR_DIGIT_MOD, XS_FIVE_DIGIT, XS_FIVE_DIGIT_MOD, XS_ONE_SIX_SERIES,
 XS_AC25_773, XS_NUM_TYPES) = range(21)
(SS_LINE, SS_RECTANGLE, SS_ELLIPSE, SS_CONTROL, SS_LINE_ARRAY, SS_FINITE_LINE,
 SS_XSEC_CURVE, SS_INTERSECT, SS_NUM_TYPES) = range(9)
(REORDER_MOVE_UP, REORDER_MOVE_DOWN, REORDER_MOVE_TOP, REORDER_MOVE_BOTTOM,
 NUM_REORDER_TYPES) = range(5)
# Keep in step with APIDefines.h XSEC_SIDES_TYPE.
XSEC_BOTH_SIDES, XSEC_LEFT_SIDE, XSEC_RIGHT_SIDE = range(3)


class ErrorObj:
    """One queued error, as the desktop ``vsp.ErrorObj`` is used from Python."""

    def __init__(self, code, message):
        self._code = code
        self._message = message

    def GetErrorCode(self):
        return self._code

    def GetErrorString(self):
        return self._message

    def __repr__(self):
        return f'ErrorObj({self._code:d}, {self._message!r})'


def _error_code_for(message):
    """Best effort mapping of a native message onto the ERROR_CODE enum.

    The engine drains OpenVSP's error strings, so the numeric code is not on the
    wire; the documented codes are recognised from the text instead.
    """
    text = message.lower()
    if 'parm' in text or 'parameter' in text:
        if 'limit' in text:
            return -1
        return 4  # VSP_CANT_FIND_PARM, unless it is a different parm complaint
    if "can't find geom" in text or 'invalid geom' in text:
        return 16  # VSP_INVALID_GEOM_ID
    if 'xsec' in text and 'type' in text:
        return 34  # VSP_WRONG_XSEC_TYPE
    if 'xsec' in text:
        return 23  # VSP_INVALID_XSEC_ID
    if "can't find name" in text:
        return 5  # VSP_CANT_FIND_NAME
    if "can't find type" in text:
        return 3  # VSP_CANT_FIND_TYPE
    if 'index' in text and 'invalid' in text:
        return 13  # VSP_INDEX_OUT_RANGE
    return -1  # VSP_UNKNOWN


class _ErrorMgr:
    """The desktop error queue: raise-and-record, then pop like OpenVSP does."""

    _instance = None

    def __init__(self):
        self._errors = []

    @classmethod
    def getInstance(cls):
        if cls._instance is None:
            cls._instance = cls()
        return cls._instance

    def _record(self, message):
        self._errors.append(ErrorObj(_error_code_for(message), message))

    def GetNumTotalErrors(self):
        return len(self._errors)

    def GetLastError(self):
        return self._errors[-1] if self._errors else ErrorObj(0, '')

    def PopLastError(self):
        return self._errors.pop() if self._errors else ErrorObj(0, '')

    def NoError(self):
        self._errors.clear()

    def AddError(self, code, description):
        self._errors.append(ErrorObj(code, description))

    def SilenceErrors(self):
        return None

    def PrintOnErrors(self):
        return None

    def PopErrorAndPrint(self, stream=None):
        if not self._errors:
            return False
        error = self._errors.pop()
        if stream is not None and hasattr(stream, 'write'):
            stream.write(error.GetErrorString() + '\n')
        return True


ErrorMgrSingleton = _ErrorMgr
ErrorMgr = _ErrorMgr.getInstance()


class OpenVSPError(RuntimeError):
    def __init__(self, message, outcome=None, actual=None, code=None):
        super().__init__(message)
        self.outcome, self.actual, self.code = outcome, actual, code


# Keep in step with LIVE_WRITES in pythonBridge.ts.
_LIVE_WRITES = frozenset({
    'live_add_geom', 'live_delete_geom', 'live_update', 'live_parm_set', 'live_parm_set_by_id',
    'live_analysis_defaults', 'live_analysis_set_int', 'live_analysis_set_double', 'live_analysis_set_string', 'live_analysis_run', 'live_insert_xsec',
    'live_delete_xsec', 'live_insert_xsec_by_id', 'live_delete_xsec_by_id',
    'live_xsec_set_width', 'live_xsec_set_height', 'live_xsec_set_width_height',
    'live_xsec_set_alias', 'live_xsec_set_curve_alias', 'live_xsec_set_continuity',
    'live_xsec_set_tan_angles', 'live_xsec_set_tan_slews', 'live_xsec_set_tan_strengths',
    'live_xsec_set_curvatures',
    'live_change_xsec_shape', 'live_add_sub_surf', 'live_delete_sub_surf',
    'live_reorder_sub_surf', 'live_set_sub_surf_name', 'live_set_set_name', 'live_set_set_flag', 'read_file', 'write_file', 'import_file',
    'export_file', 'set_vsp_file_name', 'clear_model', 'live_delete_result',
    'live_delete_all_results', 'live_parm_set_update', 'live_set_geom_name',
    'live_update_geom', 'live_set_geom_parent', 'live_copy_geom', 'live_cut_geom', 'live_paste_geom',
    'live_geom_set_draw_type', 'live_geom_set_display_type', 'live_geom_set_wire_color',
    'live_geom_set_material',
    'live_parm_set_descript', 'live_parm_set_limits', 'live_clone_geom_vec', 'live_delete_geom_vec',
    'live_copy_paste_set',
    'live_vspaero_kill',
    'live_vspaero_set_ref_wing', 'live_vspaero_set_mode', 'live_vspaero_set_cg_mode',
    'live_vspaero_add_cs_group', 'live_vspaero_auto_group', 'live_vspaero_delete_cs_group',
    'live_vspaero_add_all_cs_group', 'live_vspaero_remove_all_cs_group', 'live_vspaero_set_cs_name',
    'live_add_probe', 'live_add_rst_probe', 'live_add_ruler', 'live_add_protractor',
    'live_point_cloud',
    'live_edit_xsec_set_pnts', 'live_edit_xsec_split', 'live_edit_xsec_move_pnt',
    'live_edit_xsec_set_fixed_u',
    'live_api_write', 'live_api_batch', 'live_fea_mesh', 'live_fea_mesh_by_id', 'live_set_xsec_surf_xform',
    'live_attribute_set_matrix', 'live_attribute_add',
})

_BATCH_DEPTH = 0
_BATCH_QUEUE = []
_BATCH_MAX_SIZE = 480
_BATCH_BUFFERED_OPS = frozenset({
    'live_parm_set', 'live_parm_set_by_id', 'live_parm_set_update',
    'live_set_geom_name', 'live_update', 'live_update_geom', 'live_set_geom_parent',
    'live_set_set_flag', 'live_set_set_name',
    'live_xsec_set_width_height', 'live_change_xsec_shape',
})


def _call_direct(operation, **arguments):
    write = operation in _LIVE_WRITES
    try:
        payload = json.dumps(arguments, allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise OpenVSPError(str(exc), 'not_written' if write else None, code='INVALID_ARGUMENT') from exc
    try:
        response = json.loads(request(operation, payload))
    except Exception as exc:
        raise OpenVSPError(str(exc), 'unknown' if write else None, code='TRANSPORT') from exc
    if not isinstance(response, dict) or not isinstance(response.get('ok'), bool):
        raise OpenVSPError('Invalid synchronous response envelope', 'unknown' if write else None, code='INVALID_RESPONSE')
    if not response['ok']:
        error = response.get('error')
        if not isinstance(error, dict) or not isinstance(error.get('message'), str):
            raise OpenVSPError('Invalid synchronous error envelope', 'unknown' if write else None, code='INVALID_RESPONSE')
        outcome = error.get('outcome')
        if outcome not in ('not_written', 'unknown', 'different'):
            outcome = 'unknown' if write else None
        ErrorMgr._record(error['message'])
        raise OpenVSPError(error['message'], outcome, error.get('actual'), error.get('code'))
    if 'value' not in response:
        raise OpenVSPError('Successful synchronous response has no value', 'unknown' if write else None, code='INVALID_RESPONSE')
    return response['value']


def _flush_batch():
    global _BATCH_QUEUE
    if not _BATCH_QUEUE:
        return []
    pending = _BATCH_QUEUE
    _BATCH_QUEUE = []
    results = []
    for start in range(0, len(pending), _BATCH_MAX_SIZE):
        chunk = pending[start:start + _BATCH_MAX_SIZE]
        results.extend(_call_direct('live_api_batch', calls=chunk))
    return results


def _batch_active():
    return _BATCH_DEPTH > 0


def _batch_execute(calls):
    """Execute an explicit list of bridge call dicts in minimal liveApiBatch RPCs."""
    global _BATCH_QUEUE
    prefix = _BATCH_QUEUE
    _BATCH_QUEUE = []
    combined = prefix + list(calls or [])
    if not combined:
        return []
    out = []
    for start in range(0, len(combined), _BATCH_MAX_SIZE):
        out.extend(_call_direct('live_api_batch', calls=combined[start:start + _BATCH_MAX_SIZE]))
    return out[len(prefix):]


class _BatchContext:
    def __enter__(self):
        global _BATCH_DEPTH
        _BATCH_DEPTH += 1
        return self

    def __exit__(self, exc_type, exc, tb):
        global _BATCH_DEPTH, _BATCH_QUEUE
        _BATCH_DEPTH = max(0, _BATCH_DEPTH - 1)
        if exc_type is not None:
            if _BATCH_DEPTH == 0:
                _BATCH_QUEUE = []
            return False
        if _BATCH_DEPTH == 0 and _BATCH_QUEUE:
            _flush_batch()
        return False


def batch():
    """Context manager buffering consecutive independent writes into liveApiBatch."""
    return _BatchContext()


_MULTI_ID_RECEIPT_KEYS = frozenset({'subsurface_id', 'group_id', 'disk_id', 'xsec_id', 'result_id'})


def _unwrap_geom_dict(value):
    """Safely unwrap a pure geometry receipt dict ({'geom_id': ...}) to its native geom_id string."""
    if isinstance(value, dict):
        gid = value.get('geom_id')
        if isinstance(gid, str) and gid and not any(k in value for k in _MULTI_ID_RECEIPT_KEYS):
            return gid
    return value


def _call(operation, **arguments):
    for key in ('geom_id', 'parent', 'parent_id', 'container_id'):
        if key in arguments:
            arguments[key] = _unwrap_geom_dict(arguments[key])
    if 'geom_ids' in arguments and isinstance(arguments['geom_ids'], (list, tuple)):
        arguments['geom_ids'] = [_unwrap_geom_dict(item) for item in arguments['geom_ids']]
    void_write = bool(arguments.pop('_batch_void', False))
    if _BATCH_DEPTH > 0:
        if operation in _BATCH_BUFFERED_OPS or (operation == 'live_api_write' and void_write):
            _BATCH_QUEUE.append({'op': operation, **arguments})
            if len(_BATCH_QUEUE) >= _BATCH_MAX_SIZE:
                _flush_batch()
            if operation in ('live_parm_set', 'live_parm_set_by_id', 'live_parm_set_update'):
                return arguments.get('value')
            return None
        if _BATCH_QUEUE:
            _flush_batch()
    return _call_direct(operation, **arguments)


def get_instance(instance=None):
    if instance is not None and instance is not sys.modules[__name__]:
        raise ValueError('Multiple OpenVSP instances are not supported')
    return sys.modules[__name__]


# ---------------------------------------------------------------- geometry

def AddGeom(type, parent=''):
    return _call('live_add_geom', type=type, parent=parent)


CLONE_DELETE_LEAVE_EMPTY, CLONE_DELETE_WITH_ORIGINAL, CLONE_DELETE_REPLACE = 0, 1, 2
CLONE_DELETE_NUM_TYPES = 3


def DeleteGeom(geom_id, clone_delete=CLONE_DELETE_LEAVE_EMPTY):
    return _call('live_delete_geom', geom_id=geom_id, clone_delete=clone_delete)


def GetGeomTypes():
    return _call('live_geom_types')


def GetNumMainSurfs(geom_id):
    return _call('live_num_main_surfs', geom_id=geom_id)


def CompVecPnt01(geom_id, surf_indx, us, ws):
    """Surface points for matching u/w lists, returned as a list of vec3d."""
    if len(us) != len(ws) or not us:
        raise ValueError('CompVecPnt01 needs matching, non-empty u and w lists')
    return _vec3d_list(_call('live_comp_vec_pnt01', geom_id=geom_id, surf_indx=surf_indx,
                             us=[float(v) for v in us], ws=[float(v) for v in ws]))


def CompVecNorm01(geom_id, surf_indx, us, ws):
    """Surface normals for matching u/w lists, returned as a list of vec3d."""
    if len(us) != len(ws) or not us:
        raise ValueError('CompVecNorm01 needs matching, non-empty u and w lists')
    return _vec3d_list(_call('live_comp_vec_norm01', geom_id=geom_id, surf_indx=surf_indx,
                             us=[float(v) for v in us], ws=[float(v) for v in ws]))


def ProjPnt01(geom_id, surf_indx, pt):
    """Nearest surface coordinate: returns ``(distance, u, w)``."""
    point = [float(v) for v in (pt[0], pt[1], pt[2])]
    d, u, w = _call('live_proj_pnt01', geom_id=geom_id, surf_indx=surf_indx, point=point)
    return d, u, w


def CompCurvature01(geom_id, surf_indx, u, w):
    """Principal, mean and Gaussian curvature: ``(k1, k2, ka, kg)``."""
    k1, k2, ka, kg = _call('live_comp_curvature01', geom_id=geom_id, surf_indx=surf_indx, u=u, w=w)
    return k1, k2, ka, kg


def GetUWTess01(geom_id, surf_indx, u_out=None, w_out=None):
    """Tessellation coordinates as ``(us, ws)``; the native out-args are ignored."""
    us, ws = _call('live_uw_tess01', geom_id=geom_id, surf_indx=surf_indx)
    return us, ws


def GetGeomDrawType(geom_id):
    return _call('live_geom_draw_type', geom_id=geom_id)


def SetGeomDrawType(geom_id, draw_type):
    if type(draw_type) is not int:
        raise ValueError('A draw type must be an integer')
    return _call('live_geom_set_draw_type', geom_id=geom_id, type=draw_type)


def GetGeomDisplayType(geom_id):
    return _call('live_geom_display_type', geom_id=geom_id)


def SetGeomDisplayType(geom_id, display_type):
    if type(display_type) is not int:
        raise ValueError('A display type must be an integer')
    return _call('live_geom_set_display_type', geom_id=geom_id, type=display_type)


def GetGeomWireColor(geom_id):
    return _Vec3d(_call('live_geom_wire_color', geom_id=geom_id))


def SetGeomWireColor(geom_id, rgb):
    try:
        channels = [int(value) for value in rgb]
    except (TypeError, ValueError) as exc:
        raise ValueError('A wire colour needs three integer channels') from exc
    if len(channels) != 3 or any(value < 0 or value > 255 for value in channels):
        raise ValueError('Wire colour channels must be integers from 0 to 255')
    return _call('live_geom_set_wire_color', geom_id=geom_id, rgb=channels)


def GetGeomMaterialName(geom_id):
    return _call('live_geom_material', geom_id=geom_id)


def SetGeomMaterialName(geom_id, name):
    if not isinstance(name, str):
        raise ValueError('A material name is required')
    return _call('live_geom_set_material', geom_id=geom_id, name=name)


def GetGeomBBoxMin(geom_id, main_surf_ind=0, ref_frame_is_absolute=True):
    return _Vec3d(_call('live_geom_bbox_min', geom_id=geom_id, surf=main_surf_ind,
                        absolute=bool(ref_frame_is_absolute)))


def GetGeomBBoxMax(geom_id, main_surf_ind=0, ref_frame_is_absolute=True):
    return _Vec3d(_call('live_geom_bbox_max', geom_id=geom_id, surf=main_surf_ind,
                        absolute=bool(ref_frame_is_absolute)))


def CompPnt01(geom_id, surf_indx, u, w):
    return _Vec3d(_call('live_comp_pnt01', geom_id=geom_id, surf_indx=surf_indx, u=u, w=w))


def CompNorm01(geom_id, surf_indx, u, w):
    return _Vec3d(_call('live_comp_norm01', geom_id=geom_id, surf_indx=surf_indx, u=u, w=w))


def UpdateGeom(geom_id):
    return _call('live_update_geom', geom_id=geom_id)


def SetGeomParent(geom_id, parent_id):
    return _call('live_set_geom_parent', geom_id=geom_id, parent_id=parent_id)


def CopyGeomToClipboard(geom_id):
    return _call('live_copy_geom', geom_id=geom_id)


def CutGeomToClipboard(geom_id, clone_delete=CLONE_DELETE_LEAVE_EMPTY):
    return _call('live_cut_geom', geom_id=geom_id, clone_delete=clone_delete)


def PasteGeomClipboard(parent=''):
    return _call('live_paste_geom', parent=parent)


def CloneGeomVec(geom_ids, name_suffix='_Clone'):
    """Copy several geometries; returns the new IDs in input order."""
    if not isinstance(geom_ids, (list, tuple)) or not geom_ids:
        raise ValueError('A non-empty list of geometry IDs is required')
    resolved = [_unwrap_geom_dict(geom_id) for geom_id in geom_ids]
    for geom_id in resolved:
        if not isinstance(geom_id, str) or not geom_id:
            raise ValueError('Geometry IDs must be non-empty strings')
    if not isinstance(name_suffix, str):
        raise ValueError('A clone name suffix is required')
    return _call('live_clone_geom_vec', geom_ids=resolved, name_suffix=name_suffix)


def DeleteGeomVec(geom_ids, clone_delete=CLONE_DELETE_LEAVE_EMPTY):
    if not isinstance(geom_ids, (list, tuple)) or not geom_ids:
        raise ValueError('A non-empty list of geometry IDs is required')
    resolved = [_unwrap_geom_dict(geom_id) for geom_id in geom_ids]
    for geom_id in resolved:
        if not isinstance(geom_id, str) or not geom_id:
            raise ValueError('Geometry IDs must be non-empty strings')
    return _call('live_delete_geom_vec', geom_ids=resolved, clone_delete=clone_delete)


def CopyPasteSet(copy_index, paste_index):
    """Copy every geometry of one set into another set, as the GUI does."""
    for index in (copy_index, paste_index):
        if type(index) is not int or index < 0:
            raise ValueError('Set indices must be non-negative integers')
    return _call('live_copy_paste_set', copy_index=copy_index, paste_index=paste_index)


def GetGeomSetCollection(index):
    """Attribute collection ID attached to a set ('' when it has none)."""
    if type(index) is not int or index < 0:
        raise ValueError('Set index must be a non-negative integer')
    return _call('live_geom_set_collection', index=index)


def Update(update_managers=True):
    return _call('live_update', update_managers=bool(update_managers))


# ---------------------------------------------------------------- files

# Relative paths live here: the page mounts the user's chosen folder (or added
# files) into this directory of the engine's file system.
WORKSPACE_ROOT = '/work'

SET_NONE, SET_ALL, SET_SHOWN, SET_NOT_SHOWN = -1, 0, 1, 2


def GetBBoxSet(set_index=SET_ALL):
    """Bounding box of a set: ``(has_members, xmin, ymin, zmin, xlen, ylen, zlen)``.

    The native fills six doubles by reference; the engine returns them together.
    """
    result = _call('live_bbox_set', set_index=_set_index(set_index))
    box = result['box']
    return (bool(result['ok']), box[0], box[1], box[2], box[3], box[4], box[5])


def GetScaleIndependentBBoxSet(set_index=SET_ALL):
    """Like GetBBoxSet, but with each chord scaled to one before measuring."""
    result = _call('live_scale_independent_bbox_set', set_index=_set_index(set_index))
    box = result['box']
    return (bool(result['ok']), box[0], box[1], box[2], box[3], box[4], box[5])


def CalcAtmosphere(alt, delta_temp=0.0, atmos_type=None):
    """``(temp, pres, pres_ratio, rho_ratio)`` at an altitude, from the model's atmosphere.

    The native writes four doubles through references; the engine returns them
    as a list. ``atmos_type`` defaults to the enum's own default.
    """
    if atmos_type is None:
        atmos_type = globals().get('ATMOS_TYPE_HERRINGTON_1966', 0)
    values = _call('live_atmosphere', alt=float(alt), delta_temp=float(delta_temp),
                   atmos_type=int(atmos_type))
    return (values[0], values[1], values[2], values[3])

# Keep in step with APIDefines.h. EXPORT_STEP is unavailable in this build.
EXPORT_FELISA, EXPORT_XSEC, EXPORT_STL, EXPORT_AWAVE, EXPORT_NASCART = 0, 1, 2, 3, 4
EXPORT_POVRAY, EXPORT_CART3D, EXPORT_VSPGEOM, EXPORT_VORXSEC, EXPORT_XSECGEOM = 5, 6, 7, 8, 9
EXPORT_GMSH, EXPORT_X3D, EXPORT_STEP, EXPORT_PLOT3D, EXPORT_IGES = 10, 11, 12, 13, 14
EXPORT_BEM, EXPORT_DXF, EXPORT_FACET, EXPORT_SVG, EXPORT_PMARC = 15, 16, 17, 18, 19
EXPORT_OBJ, EXPORT_SELIG_AIRFOIL, EXPORT_BEZIER_AIRFOIL = 20, 21, 22
EXPORT_IGES_STRUCTURE, EXPORT_STEP_STRUCTURE, EXPORT_STEP_STITCH, EXPORT_IGES_STITCH = 23, 24, 25, 26

IMPORT_STL, IMPORT_NASCART, IMPORT_CART3D_TRI, IMPORT_XSEC_MESH = 0, 1, 2, 3
IMPORT_PTS, IMPORT_V2, IMPORT_BEM, IMPORT_XSEC_WIRE, IMPORT_P3D_WIRE = 4, 5, 6, 7, 8


def _set_index(value):
    if type(value) is not int or value < -1 or value > 2:
        raise ValueError('A set index must be one of SET_NONE, SET_ALL, SET_SHOWN, SET_NOT_SHOWN')
    return value


def _resolve_path(file_name):
    """Resolve VSP file paths within /work, relative to Python's current directory."""
    import os
    file_name = os.fspath(file_name)
    if not isinstance(file_name, str) or not file_name or '\0' in file_name or '\\' in file_name:
        raise ValueError('A valid /work file path is required')
    path = file_name if file_name.startswith('/') else os.getcwd() + '/' + file_name
    parts = [segment for segment in path.split('/') if segment not in ('', '.')]
    if len(parts) < 2 or parts[0] != 'work' or '..' in parts:
        raise ValueError('File path must be inside /work')
    return '/' + '/'.join(parts)


def ReadVSPFile(file_name):
    """Clear the model and load a ``.vsp3`` file from the engine file system.

    Relative names resolve inside the Python workspace (``/work``). Mount a
    folder in the Python console first; ``GetVSPFileName()`` returns an absolute
    path that always works.
    """
    return _call('read_file', path=_resolve_path(file_name))


def WriteVSPFile(file_name, set=SET_ALL):
    """Write the whole model to a path, as Save As (also sets the model file name)."""
    if set != SET_ALL:
        raise ValueError('Only SET_ALL is supported for WriteVSPFile')
    return _call('write_file', path=_resolve_path(file_name))


def ExportFile(file_name, set=SET_ALL, file_type=EXPORT_STL, subs_flag=1,
               thin_set=SET_NONE, use_mode=False, mode_id=''):
    """Export geometry to a path in the engine file system.

    Only the native default optional arguments are supported; STEP export is not
    built in this WebAssembly build.
    """
    if subs_flag != 1 or thin_set != SET_NONE or use_mode or mode_id:
        raise ValueError('Only the default ExportFile options are supported')
    return _call('export_file', path=_resolve_path(file_name), file_type=int(file_type), set=set)


def ImportFile(file_name, file_type=IMPORT_STL, parent=''):
    """Import a file into the model; returns the new Geometry ID."""
    if parent:
        raise ValueError('Importing under a parent geometry is not supported')
    return _call('import_file', path=_resolve_path(file_name), file_type=int(file_type))


def SetVSP3FileName(file_name):
    """Set the model's file name (used by Save/Export defaults); writes nothing."""
    return _call('set_vsp_file_name', path=_resolve_path(file_name))


def GetVSPFileName():
    """Return the model's current file name (an absolute engine path)."""
    return _call('get_vsp_file_name')


def ClearVSPModel():
    """Remove every geometry and result from the model."""
    return _call('clear_model')


def ComputeFeaMesh(geom_id, fea_struct_ind=None, file_type=None):
    """Compute a structure's FEA mesh, as the two native overloads do.

    ``ComputeFeaMesh(geom_id, fea_struct_ind, file_type)`` for a structure on a
    geometry, ``ComputeFeaMesh(struct_id, file_type)`` for one addressed by ID.
    The mesher runs in the page; the exported files stay under /work.
    """
    geom_id = _unwrap_geom_dict(geom_id)
    if file_type is None:
        if fea_struct_ind is None or not isinstance(geom_id, str) or type(fea_struct_ind) is not int:
            raise TypeError('ComputeFeaMesh expects (struct_id, file_type) or (geom_id, index, file_type)')
        return _call('live_fea_mesh_by_id', id=geom_id, file_type=int(fea_struct_ind))
    if not isinstance(geom_id, str) or type(fea_struct_ind) is not int or type(file_type) is not int:
        raise TypeError('ComputeFeaMesh expects (struct_id, file_type) or (geom_id, index, file_type)')
    return _call('live_fea_mesh', id=geom_id, index=fea_struct_ind, file_type=int(file_type))


def _matrix_rows(matrix):
    """Accept four rows of four numbers, or one flat list of sixteen."""
    if not isinstance(matrix, (list, tuple)):
        raise ValueError('A matrix must be four rows of four numbers')
    values = list(matrix)
    if len(values) == 4 and all(isinstance(row, (list, tuple)) and len(row) == 4 for row in values):
        rows = [[float(v) for v in row] for row in values]
    elif len(values) == 16 and all(not isinstance(v, (list, tuple)) for v in values):
        rows = [[float(v) for v in values[r * 4:r * 4 + 4]] for r in range(4)]
    else:
        raise ValueError('A matrix must be four rows of four numbers')
    return rows


def GetXSecSurfGlobalXForm(xsec_surf_id):
    """The section surface's global transform, as four rows of four numbers."""
    return _call('live_xsec_surf_xform', xsec_surf_id=xsec_surf_id)


def SetXSecSurfGlobalXForm(xsec_surf_id, matrix):
    """Set the section surface's global transform from four rows of four numbers."""
    return _call('live_set_xsec_surf_xform', xsec_surf_id=xsec_surf_id, rows=_matrix_rows(matrix))


def _surface_query(operation, **arguments):
    """Send one vector surface query; return the arrays the engine named."""
    result = _call(operation, **arguments)
    if not isinstance(result, dict):
        raise OpenVSPError('Invalid vector query result', code='INVALID_RESPONSE')
    return result


def _point_list(points, name='points'):
    if not isinstance(points, (list, tuple)) or not points:
        raise ValueError(f'{name} must be a non-empty list of 3-element points')
    packed = []
    for point in points:
        if not hasattr(point, '__len__') or len(point) != 3:
            raise ValueError(f'{name} must hold 3-element points')
        packed.append([float(point[0]), float(point[1]), float(point[2])])
    return packed


def _number_list(values, name):
    if not isinstance(values, (list, tuple)):
        raise ValueError(f'{name} must be a list of numbers')
    return [float(v) for v in values]


def ProjVecPnt01(geom_id, surf_indx, points):
    """Project points onto a surface: ``(u, w, d)`` lists, one entry per point."""
    result = _surface_query('live_vec_proj_pnt01', geom_id=geom_id, surf_index=int(surf_indx),
                            points=_point_list(points))
    return (result['u'], result['w'], result['d'])


def ProjVecPnt01Guess(geom_id, surf_indx, points, u0s, w0s):
    """As ProjVecPnt01, starting each point's search from a u/w guess."""
    result = _surface_query('live_vec_proj_pnt01', geom_id=geom_id, surf_index=int(surf_indx),
                            points=_point_list(points),
                            u0s=_number_list(u0s, 'u0s'), w0s=_number_list(w0s, 'w0s'))
    return (result['u'], result['w'], result['d'])


def AxisProjVecPnt01(geom_id, surf_indx, iaxis, points):
    """Project points along one axis: ``(u, w, d)`` lists."""
    result = _surface_query('live_vec_axis_proj_pnt01', geom_id=geom_id, surf_index=int(surf_indx),
                            iaxis=int(iaxis), points=_point_list(points))
    return (result['u'], result['w'], result['d'])


def AxisProjVecPnt01Guess(geom_id, surf_indx, iaxis, points, u0s, w0s):
    """As AxisProjVecPnt01, starting each point's search from a u/w guess."""
    result = _surface_query('live_vec_axis_proj_pnt01', geom_id=geom_id, surf_index=int(surf_indx),
                            iaxis=int(iaxis), points=_point_list(points),
                            u0s=_number_list(u0s, 'u0s'), w0s=_number_list(w0s, 'w0s'))
    return (result['u'], result['w'], result['d'])


def FindRSTVec(geom_id, surf_indx, points):
    """Invert points to surface coordinates: ``(r, s, t, d)`` lists."""
    result = _surface_query('live_vec_find_rst', geom_id=geom_id, surf_index=int(surf_indx),
                            points=_point_list(points))
    return (result['r'], result['s'], result['t'], result['d'])


def FindRSTVecGuess(geom_id, surf_indx, points, r0s, s0s, t0s):
    """As FindRSTVec, starting each point's search from an r/s/t guess."""
    result = _surface_query('live_vec_find_rst', geom_id=geom_id, surf_index=int(surf_indx),
                            points=_point_list(points),
                            r0s=_number_list(r0s, 'r0s'), s0s=_number_list(s0s, 's0s'),
                            t0s=_number_list(t0s, 't0s'))
    return (result['r'], result['s'], result['t'], result['d'])


def ConvertRSTtoLMNVec(geom_id, surf_indx, r_vec, s_vec, t_vec):
    """Turn surface coordinates into local (LMN) ones: ``(l, m, n)`` lists."""
    result = _surface_query('live_vec_convert', to='lmn', geom_id=geom_id,
                            surf_index=int(surf_indx),
                            r=_number_list(r_vec, 'r_vec'), s=_number_list(s_vec, 's_vec'),
                            t=_number_list(t_vec, 't_vec'))
    return (result['l'], result['m'], result['n'])


def ConvertLMNtoRSTVec(geom_id, surf_indx, l_vec, m_vec, n_vec):
    """Turn local (LMN) coordinates into surface ones: ``(r, s, t)`` lists."""
    result = _surface_query('live_vec_convert', to='rst', geom_id=geom_id,
                            surf_index=int(surf_indx),
                            l=_number_list(l_vec, 'l_vec'), m=_number_list(m_vec, 'm_vec'),
                            n=_number_list(n_vec, 'n_vec'))
    return (result['r'], result['s'], result['t'])


def CompVecCurvature01(geom_id, surf_indx, us, ws):
    """Principal, Gaussian and mean curvature: ``(k1, k2, ka, kg)`` lists."""
    result = _surface_query('live_vec_curvature', geom_id=geom_id, surf_index=int(surf_indx),
                            us=_number_list(us, 'us'), ws=_number_list(ws, 'ws'))
    return (result['k1'], result['k2'], result['ka'], result['kg'])


def FindGeoms():
    return _call('find_geoms')


def FindGeom(name, index=0):
    if not isinstance(name, str) or not name:
        raise ValueError('A geometry name is required')
    if type(index) is not int or index < 0:
        raise ValueError('Geometry index must be a non-negative integer')
    return _call('find_geom', name=name, index=index)


def GetGeomName(geom_id):
    return _call('geom_name', geom_id=geom_id)


def GetGeomTypeName(geom_id):
    return _call('geom_type', geom_id=geom_id)


def GetGeomParent(geom_id):
    """Parent geometry ID; top-level geometries return 'NONE' (native semantics)."""
    return _call('geom_parent', geom_id=geom_id)


def GetGeomChildren(geom_id):
    """Direct child geometry IDs in model order (empty for a leaf)."""
    return _call('geom_children', geom_id=geom_id)


def SetGeomName(geom_id, name):
    """Rename a geometry and update the model (native refusal rules apply)."""
    geom_id = _unwrap_geom_dict(geom_id)
    if not isinstance(geom_id, str) or not geom_id:
        raise ValueError('A geometry ID is required')
    if not isinstance(name, str) or not name:
        raise ValueError('A geometry name is required')
    if len(name.encode('utf-8')) > 256:
        raise ValueError('Geometry name must be at most 256 UTF-8 bytes')
    _call('live_set_geom_name', geom_id=geom_id, name=name)
    return None


def _prepare_native_trim(required_cl, iterations, tolerance):
    """Isolated Agent adapter; prepares one bounded-iteration native trim launch."""
    return _call('native_trim_prepare', required_cl=required_cl, iterations=iterations, tolerance=tolerance)


def _find_geom_parms(geom_id, keyword):
    """WebVSP internal bounded native discovery; None requests scalar fallback."""
    return _call('live_find_geom_parms', geom_id=geom_id, keyword=keyword)


def GetGeomParmIDs(geom_id):
    return _call('geom_parm_ids', geom_id=geom_id)


def _parm_id_required(parm_id, label='Parameter ID'):
    if not isinstance(parm_id, str) or not parm_id:
        raise ValueError(label + ' is required')
    return parm_id


def GetParmVal(*args):
    """Read a parameter by ID, or by geometry/name/group (native overloads)."""
    if len(args) == 1:
        return _call('live_parm_value_by_id', parm_id=_parm_id_required(args[0]))
    if len(args) == 3:
        geom_id, name, group = args
        return _call('live_parm_get', geom_id=geom_id, key=group + '\x1f' + name)
    raise TypeError('GetParmVal expects (parm_id) or (geom_id, name, group)')


def GetParm(geom_id, name, group):
    """Native alias of FindParm: parm ID on a geometry ('' when absent)."""
    return FindParm(geom_id, name, group)


def GetParmType(parm_id):
    return _call('live_parm_type', parm_id=_parm_id_required(parm_id))


def GetParmLowerLimit(parm_id):
    """Lower limit, or None when the parameter is unbounded."""
    return _call('live_parm_limits', parm_id=_parm_id_required(parm_id))['lower']


def GetParmUpperLimit(parm_id):
    """Upper limit, or None when the parameter is unbounded."""
    return _call('live_parm_limits', parm_id=_parm_id_required(parm_id))['upper']


def GetParmActiveFlag(parm_id):
    return _call('live_parm_active', parm_id=_parm_id_required(parm_id))


def FindParm(container_id, name, group):
    """Return the parameter ID, or '' when not found.

    ``group`` is the internal group name (see ``GetParmGroupName``); the display
    group in ``GetParmInfo`` may differ when a suffix or alias is present.
    """
    container_id = _unwrap_geom_dict(container_id)
    if not isinstance(container_id, str) or not container_id:
        raise ValueError('A parameter container ID is required')
    if not isinstance(name, str) or not name or not isinstance(group, str) or not group:
        raise ValueError('A parameter name and group are required')
    return _call('live_parm_find', container_id=container_id, key=group + '\x1f' + name)


def GetParmName(parm_id):
    return _call('live_parm_name', parm_id=_parm_id_required(parm_id))


def GetParmGroupName(parm_id):
    """Internal group name used by FindParm/GetParmVal."""
    return _call('live_parm_group', parm_id=_parm_id_required(parm_id))


def GetParmDisplayGroupName(parm_id):
    """Display group name (the ``group`` field of GetParmInfo)."""
    return _call('live_parm_display_group', parm_id=_parm_id_required(parm_id))


def GetParmDescript(parm_id):
    return _call('live_parm_descript', parm_id=_parm_id_required(parm_id))


def SetParmDescript(parm_id, description):
    if not isinstance(description, str):
        raise ValueError('A parameter description is required')
    return _call('live_parm_set_descript', parm_id=_parm_id_required(parm_id), description=description)


def GetParmContainer(parm_id):
    """ID of the parm container that owns this parameter."""
    return _call('live_parm_container', parm_id=_parm_id_required(parm_id))


def SetParmValLimits(parm_id, value, lower_limit, upper_limit):
    """Set a value together with its limits; returns the value actually taken."""
    numbers = []
    for item in (value, lower_limit, upper_limit):
        if type(item) not in (int, float) or item != item or item in (float('inf'), float('-inf')):
            raise ValueError('Parameter values and limits must be finite numbers')
        numbers.append(float(item))
    return _call('live_parm_set_limits', parm_id=_parm_id_required(parm_id), values=numbers)


def SetParmValUpdate(*args):
    """Set a parameter and update the model (native SetParmValUpdate overloads).

    Accepts ``(parm_id, value)`` or ``(geom_id, name, group, value)``. Unlike
    ``SetParmVal``/``SetParmValByID`` this triggers an update, and unlike the
    engine's validated page path it does not pre-check limits or the active flag.
    """
    if len(args) == 2:
        parm_id, value = args
        parm_id = _parm_id_required(parm_id)
    elif len(args) == 4:
        geom_id, name, group, value = args
        parm_id = FindParm(geom_id, name, group)
        if not parm_id:
            raise OpenVSPError(f'Parameter not found: {group}/{name}')
    else:
        raise TypeError('SetParmValUpdate expects (parm_id, value) or (geom_id, name, group, value)')
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError('Parameter value must be a number') from exc
    return _call('live_parm_set_update', parm_id=parm_id, value=number)


def SetParmVal(geom_id, name, group=None, value=None):
    if group is None and value is None:
        return _call('live_parm_set_by_id', parm_id=geom_id, value=float(name))
    if group is None or value is None:
        raise TypeError('SetParmVal expects (parm_id, value) or (geom_id, name, group, value)')
    return _call('live_parm_set', geom_id=geom_id, key=group + '\x1f' + name, value=float(value))


# ---------------------------------------------------------------- XSec / subsurface

def GetNumXSecSurfs(geom_id):
    return len(_call('live_xsec_surfs', geom_id=geom_id))


def _indexed_id(ids, index):
    # OpenVSP indices are nonnegative, unlike Python sequence indices.
    import operator
    index = operator.index(index)
    if index < 0:
        raise IndexError('OpenVSP index out of range')
    return ids[index]


def GetXSecSurf(geom_id, index):
    return _indexed_id(_call('live_xsec_surfs', geom_id=geom_id), index)


def GetXSecSurfIDVec(geom_id):
    return _call('live_xsec_surf_ids', geom_id=geom_id)


def GetXSecSurfIDs(geom_id):
    return _call('live_xsec_surfs', geom_id=geom_id)


def GetNumXSec(xsec_surf_id):
    return len(_call('live_xsecs', xsec_surf_id=xsec_surf_id))


def GetXSec(xsec_surf_id, index):
    return _indexed_id(_call('live_xsecs', xsec_surf_id=xsec_surf_id), index)


def GetXSecIDVec(xsec_surf_id):
    return _call('live_xsec_ids', xsec_surf_id=xsec_surf_id)


def GetXSecIDs(xsec_surf_id):
    return GetXSecIDVec(xsec_surf_id)


def GetXSecShape(xsec_id):
    return _call('live_xsec_shape', xsec_id=xsec_id)


def GetXSecParmIDs(xsec_id):
    return _call('live_xsec_parm_ids', xsec_id=xsec_id)


def GetXSecParm(xsec_id, name):
    return _call('live_xsec_parm', xsec_id=xsec_id, name=name)


# ---------------------------------------------------------------- editable curves

def GetEditXSecCtrlVec(xsec_id, non_dimensional=True):
    """Control points of an editable curve section."""
    return _vec3d_list(_call('live_edit_xsec_ctrl', xsec_id=xsec_id, non_dimensional=bool(non_dimensional)))


def SetEditXSecPnts(xsec_id, us, points, ws):
    """Replace the control points; the three lists must have the same length."""
    return _call('live_edit_xsec_set_pnts', xsec_id=xsec_id,
                 us=[float(v) for v in us],
                 points=[[float(v) for v in point] for point in points],
                 ws=[float(v) for v in ws])


def EditXSecSplit01(xsec_id, u):
    """Split an editable curve at a u coordinate; returns the new section index."""
    return _call('live_edit_xsec_split', xsec_id=xsec_id, u=float(u))


def MoveEditXSecPnt(xsec_id, index, point):
    """Move one control point."""
    return _call('live_edit_xsec_move_pnt', xsec_id=xsec_id, index=int(index),
                 point=[float(v) for v in point])


def GetEditXSecFixedUVec(xsec_id):
    """Which control points are pinned in u."""
    return _call('live_edit_xsec_fixed_u', xsec_id=xsec_id)


def SetEditXSecFixedUVec(xsec_id, fixed):
    """Pin or release control points in u."""
    return _call('live_edit_xsec_set_fixed_u', xsec_id=xsec_id, fixed=[bool(v) for v in fixed])


# ---------------------------------------------------------------- point clouds

def _points_text(points):
    out = []
    for point in points:
        out.append(f'{float(point[0])!r},{float(point[1])!r},{float(point[2])!r}')
    return '\n'.join(out)


def _ptcloud(kind, *parts):
    return _vec3d_list(_call('live_point_cloud', parts=[kind, *parts]))


def _ptcloud_points(points):
    values = list(points)
    if not values:
        raise ValueError('A non-empty point list is required')
    return _points_text(values)


def CreatePtCloudGeomFromPts(points, name=''):
    """Create a point-cloud geometry from 3D points; returns its geom ID."""
    return _call('live_point_cloud', parts=['create', _ptcloud_points(points),
                                            'created', name])


def KeepPtsInBBox(points, bbox_min, bbox_max):
    return _ptcloud('bbox', _ptcloud_points(points), _points_text([bbox_min]), _points_text([bbox_max]), 'keep')


def RemovePtsInBBox(points, bbox_min, bbox_max):
    return _ptcloud('bbox', _ptcloud_points(points), _points_text([bbox_min]), _points_text([bbox_max]), 'remove')


def KeepPtsInRange(points, iaxis, min_value, max_value):
    return _ptcloud('range', _ptcloud_points(points), int(iaxis), float(min_value), float(max_value), 'keep')


def RemovePtsInRange(points, iaxis, min_value, max_value):
    return _ptcloud('range', _ptcloud_points(points), int(iaxis), float(min_value), float(max_value), 'remove')


def KeepPtsAbove(points, iaxis, value):
    return _ptcloud('above', _ptcloud_points(points), int(iaxis), float(value))


def KeepPtsBelow(points, iaxis, value):
    return _ptcloud('below', _ptcloud_points(points), int(iaxis), float(value))


def KeepPtsNearPt(points, point, distance):
    return _ptcloud('neartp', _ptcloud_points(points), _points_text([point]), float(distance), 'keep')


def RemovePtsNearPt(points, point, distance):
    return _ptcloud('neartp', _ptcloud_points(points), _points_text([point]), float(distance), 'remove')


def KeepPtsNearGeom(points, geom_id, surf_indx, distance):
    return _ptcloud('neargeom', _ptcloud_points(points), geom_id, int(surf_indx), float(distance), 'keep')


def RemovePtsNearGeom(points, geom_id, surf_indx, distance):
    return _ptcloud('neargeom', _ptcloud_points(points), geom_id, int(surf_indx), float(distance), 'remove')


def UniquePts(points, tolerance):
    return _ptcloud('unique', _ptcloud_points(points), float(tolerance))


def UnionPts(points_a, points_b, tolerance):
    return _ptcloud('union', _ptcloud_points(points_a), _ptcloud_points(points_b), float(tolerance))


def IntersectPts(points_a, points_b, tolerance):
    return _ptcloud('intersect', _ptcloud_points(points_a), _ptcloud_points(points_b), float(tolerance))


def SubtractPts(points_a, points_b, tolerance):
    return _ptcloud('subtract', _ptcloud_points(points_a), _ptcloud_points(points_b), float(tolerance))


# ---------------------------------------------------------------- measurement

def AddProbe(geom_id, surf_indx, u, w, name=''):
    """Surface probe marker; returns its ID."""
    return _call('live_add_probe', geom_id=geom_id, surf_indx=surf_indx,
                 u=float(u), w=float(w), name=name)


def AddRSTProbe(geom_id, surf_indx, r, s, t, name=''):
    """Probe at a parametric RST coordinate; returns its ID."""
    return _call('live_add_rst_probe', geom_id=geom_id, surf_indx=surf_indx,
                 r=float(r), s=float(s), t=float(t), name=name)


def AddRuler(start_geom, start_surf, start_u, start_w, end_geom, end_surf, end_u, end_w, name=''):
    """Distance ruler between two surface coordinates."""
    return _call('live_add_ruler', name=name, anchors=[
        {'geom_id': start_geom, 'surf_indx': start_surf, 'u': float(start_u), 'w': float(start_w)},
        {'geom_id': end_geom, 'surf_indx': end_surf, 'u': float(end_u), 'w': float(end_w)},
    ])


def AddProtractor(start_geom, start_surf, start_u, start_w,
                  mid_geom, mid_surf, mid_u, mid_w,
                  end_geom, end_surf, end_u, end_w, name=''):
    """Angle protractor through three surface coordinates."""
    return _call('live_add_protractor', name=name, anchors=[
        {'geom_id': start_geom, 'surf_indx': start_surf, 'u': float(start_u), 'w': float(start_w)},
        {'geom_id': mid_geom, 'surf_indx': mid_surf, 'u': float(mid_u), 'w': float(mid_w)},
        {'geom_id': end_geom, 'surf_indx': end_surf, 'u': float(end_u), 'w': float(end_w)},
    ])


# ---------------------------------------------------------------- attributes

def _matrix_text(rows):
    if not isinstance(rows, (list, tuple)) or not rows:
        raise ValueError('A non-empty matrix is required')
    out = []
    for row in rows:
        if not isinstance(row, (list, tuple)) or not row:
            raise ValueError('Every matrix row needs at least one value')
        out.append(','.join(str(v) if isinstance(v, int) else repr(float(v)) for v in row))
    return ';'.join(out)


def _attribute_payload(kind, value):
    if kind == 'bool':
        return '1' if value else '0'
    if kind == 'int':
        if type(value) is not int:
            raise ValueError('An integer attribute value is required')
        return str(value)
    if kind == 'double':
        return repr(float(value))
    if kind in ('string', 'parm'):
        if not isinstance(value, str) or not value:
            raise ValueError(f'A {kind} attribute value is required')
        return value
    if kind == 'vec3d':
        return '\n'.join(f'{float(p[0])!r},{float(p[1])!r},{float(p[2])!r}' for p in value)
    if kind in ('int_matrix', 'double_matrix'):
        return _matrix_text(value)
    raise ValueError(f'Unknown attribute kind: {kind}')


def _add_attribute(kind, collection_id, name, value):
    return _call('live_attribute_add', collection_id=collection_id, name=name,
                 kind=kind, payload=_attribute_payload(kind, value))


def AddAttributeBool(collection_id, name, value):
    return _add_attribute('bool', collection_id, name, bool(value))


def AddAttributeInt(collection_id, name, value):
    return _add_attribute('int', collection_id, name, value)


def AddAttributeDouble(collection_id, name, value):
    return _add_attribute('double', collection_id, name, value)


def AddAttributeString(collection_id, name, value):
    return _add_attribute('string', collection_id, name, value)


def AddAttributeParm(collection_id, name, parm_id):
    return _add_attribute('parm', collection_id, name, parm_id)


def AddAttributeVec3d(collection_id, name, points):
    return _add_attribute('vec3d', collection_id, name, points)


def AddAttributeIntMatrix(collection_id, name, rows):
    return _add_attribute('int_matrix', collection_id, name, rows)


def AddAttributeDoubleMatrix(collection_id, name, rows):
    return _add_attribute('double_matrix', collection_id, name, rows)


def FindAttributeInCollection(collection_id, name, index=0):
    """Attribute ID matching a name, or '' when there is none."""
    if type(index) is not int or index < 0:
        raise ValueError('An attribute index is required')
    return _call('live_attribute_find', collection_id=collection_id, name=name, index=index)


def GetAttributeID(collection_id, name, index=0):
    """Attribute ID with an exact name, or '' when there is none."""
    if type(index) is not int or index < 0:
        raise ValueError('An attribute index is required')
    return _call('live_attribute_get_id', collection_id=collection_id, name=name, index=index)


def FindAttributesInCollectionByName(collection_id, name):
    return _call('live_attribute_ids_by_name', collection_id=collection_id, name=name)


def GetAttributeIDVec(collection_id, name):
    return _call('live_attribute_ids_by_name', collection_id=collection_id, name=name)


def GetAttributeIntMatrixVal(attribute_id):
    return _call('live_attribute_matrix', attribute_id=attribute_id, kind='int')


def GetAttributeDoubleMatrixVal(attribute_id):
    return _call('live_attribute_matrix', attribute_id=attribute_id, kind='double')


def SetAttributeIntMatrix(attribute_id, rows):
    return _call('live_attribute_set_matrix', attribute_id=attribute_id, kind='int', rows=rows)


def SetAttributeDoubleMatrix(attribute_id, rows):
    return _call('live_attribute_set_matrix', attribute_id=attribute_id, kind='double', rows=rows)


# ---------------------------------------------------------------- surface queries

def CompTanU01(geom_id, surf_indx, u, w):
    """Tangent along u at a surface coordinate (unit vec3d)."""
    return _Vec3d(_call('live_xsec_tangent_u', geom_id=geom_id, surf_indx=surf_indx, u=u, w=w))


def CompTanW01(geom_id, surf_indx, u, w):
    """Tangent along w at a surface coordinate (unit vec3d)."""
    return _Vec3d(_call('live_xsec_tangent_w', geom_id=geom_id, surf_indx=surf_indx, u=u, w=w))


def CompareGeomSurfaces(geom_a, geom_b):
    """Largest deviation between two geometries' main surfaces."""
    return _call('live_compare_geom_surfaces', geom_a=geom_a, geom_b=geom_b)


def InsideSurf(geom_id, surf_indx, pt):
    """Whether a 3D point lies inside the closed surface."""
    return _call('live_inside_surf', geom_id=geom_id, surf_indx=surf_indx,
                 point=[float(v) for v in (pt[0], pt[1], pt[2])])


def CompPntRST(geom_id, surf_indx, r, s, t):
    """3D point at a parametric (R, S, T) coordinate."""
    return _Vec3d(_call('live_comp_pnt_rst', geom_id=geom_id, surf_indx=surf_indx,
                        r=float(r), s=float(s), t=float(t)))


def ConvertRSTtoLMN(geom_id, surf_indx, r, s, t):
    """``(l, m, n)`` for an (R, S, T) coordinate."""
    return tuple(_call('live_convert_rst_lmn', geom_id=geom_id, surf_indx=surf_indx,
                       values=[float(r), float(s), float(t)]))


def ConvertLMNtoRST(geom_id, surf_indx, l, m, n):
    """``(r, s, t)`` for an (L, M, N) coordinate."""
    return tuple(_call('live_convert_lmn_rst', geom_id=geom_id, surf_indx=surf_indx,
                       values=[float(l), float(m), float(n)]))


def ProjPnt01Guess(geom_id, surf_indx, pt, u0, w0):
    """Projection from a starting guess: ``(distance, u, w)``."""
    return tuple(_call('live_proj_pnt01_guess', geom_id=geom_id, surf_indx=surf_indx,
                       point=[float(v) for v in pt], extra=[float(u0), float(w0)]))


def AxisProjPnt01(geom_id, surf_indx, iaxis, pt):
    """Projection along a coordinate axis: ``(distance, u, w)``."""
    return tuple(_call('live_axis_proj_pnt01', geom_id=geom_id, surf_indx=surf_indx,
                       point=[float(v) for v in pt], extra=[int(iaxis)]))


def AxisProjPnt01Guess(geom_id, surf_indx, iaxis, pt, u0, w0):
    """Axis projection from a starting guess: ``(distance, u, w)``."""
    return tuple(_call('live_axis_proj_pnt01_guess', geom_id=geom_id, surf_indx=surf_indx,
                       point=[float(v) for v in pt], extra=[int(iaxis), float(u0), float(w0)]))


def ProjPnt01I(geom_id, pt):
    """Projection that also picks the surface: ``(distance, surf, u, w)``."""
    return tuple(_call('live_proj_pnt01_i', geom_id=geom_id, point=[float(v) for v in pt]))


def AxisProjPnt01I(geom_id, pt, iaxis):
    """Axis projection that also picks the surface: ``(distance, surf, u, w)``."""
    return tuple(_call('live_axis_proj_pnt01_i', geom_id=geom_id, iaxis=int(iaxis),
                       point=[float(v) for v in pt]))


def FindRST(geom_id, surf_indx, pt):
    """``(distance, r, s, t)`` for the closest parametric point."""
    return tuple(_call('live_find_rst', geom_id=geom_id, surf_indx=surf_indx,
                       point=[float(v) for v in pt]))


def FindRSTGuess(geom_id, surf_indx, pt, r0, s0, t0):
    """``(distance, r, s, t)`` from a starting guess."""
    return tuple(_call('live_find_rst_guess', geom_id=geom_id, surf_indx=surf_indx,
                       point=[float(v) for v in pt], guess=[float(r0), float(s0), float(t0)]))


def _vec3d_list(values):
    return [_Vec3d((item[0], item[1], item[2])) for item in values]


def GetXSecAlias(xsec_id):
    return _call('live_xsec_alias', xsec_id=xsec_id)


def SetXSecAlias(xsec_id, alias):
    return _call('live_xsec_set_alias', xsec_id=xsec_id, alias=alias)


def GetXSecCurveAlias(xsec_id):
    return _call('live_xsec_curve_alias', xsec_id=xsec_id)


def SetXSecCurveAlias(xsec_id, alias):
    return _call('live_xsec_set_curve_alias', xsec_id=xsec_id, alias=alias)


def GetXSecContinuity(xsec_id):
    return _call('live_xsec_continuity', xsec_id=xsec_id)


def SetXSecContinuity(xsec_id, continuity):
    if type(continuity) is not int:
        raise ValueError('XSec continuity must be an integer')
    return _call('live_xsec_set_continuity', xsec_id=xsec_id, continuity=continuity)


def _get_xsec_curve_values(kind, xsec_id, side):
    if type(side) is not int:
        raise ValueError('XSec side must be an integer')
    return _call('live_xsec_' + kind, xsec_id=xsec_id, side=side)


def _set_xsec_curve_values(kind, xsec_id, side, values):
    if type(side) is not int:
        raise ValueError('XSec side must be an integer')
    if len(values) != 4:
        raise ValueError('Four curve values (top, right, bottom, left) are required')
    fields = []
    for value in values:
        if type(value) not in (int, float) or value != value or value in (float('inf'), float('-inf')):
            raise ValueError('XSec curve values must be finite numbers')
        fields.append(float(value))
    return _call('live_xsec_set_' + kind, xsec_id=xsec_id, side=side, fields=fields)


def GetXSecTanAngles(xsec_id, side):
    return _get_xsec_curve_values('tan_angles', xsec_id, side)


def SetXSecTanAngles(xsec_id, side, top, right, bottom, left):
    return _set_xsec_curve_values('tan_angles', xsec_id, side, (top, right, bottom, left))


def GetXSecTanSlews(xsec_id, side):
    return _get_xsec_curve_values('tan_slews', xsec_id, side)


def SetXSecTanSlews(xsec_id, side, top, right, bottom, left):
    return _set_xsec_curve_values('tan_slews', xsec_id, side, (top, right, bottom, left))


def GetXSecTanStrengths(xsec_id, side):
    return _get_xsec_curve_values('tan_strengths', xsec_id, side)


def SetXSecTanStrengths(xsec_id, side, top, right, bottom, left):
    return _set_xsec_curve_values('tan_strengths', xsec_id, side, (top, right, bottom, left))


def GetXSecCurvatures(xsec_id, side):
    return _get_xsec_curve_values('curvatures', xsec_id, side)


def SetXSecCurvatures(xsec_id, side, top, right, bottom, left):
    return _set_xsec_curve_values('curvatures', xsec_id, side, (top, right, bottom, left))


def GetXSecWidth(xsec_id):
    return _call('live_xsec_width', xsec_id=xsec_id)


def GetXSecHeight(xsec_id):
    return _call('live_xsec_height', xsec_id=xsec_id)


def SetXSecWidth(xsec_id, width):
    return _call('live_xsec_set_width', xsec_id=xsec_id, width=float(width))


def SetXSecHeight(xsec_id, height):
    return _call('live_xsec_set_height', xsec_id=xsec_id, height=float(height))


def SetXSecWidthHeight(xsec_id, width, height):
    return _call('live_xsec_set_width_height', xsec_id=xsec_id, width=float(width), height=float(height))


def InsertXSec(geom_id, index, type):
    return _call('live_insert_xsec', geom_id=geom_id, index=index, shape=type)


def InsertXSecByID(xsec_id, type):
    return _call('live_insert_xsec_by_id', xsec_id=xsec_id, shape=type)


def CutXSec(geom_id, index):
    return _call('live_delete_xsec', xsec_surf_id=geom_id, index=index)


def CutXSecByID(xsec_id):
    return _call('live_delete_xsec_by_id', xsec_id=xsec_id)


def CopyXSec(geom_id, index):
    return _call('live_copy_xsec', geom_id=geom_id, index=index)


def CopyXSecByID(xsec_id):
    return _call('live_copy_xsec_by_id', xsec_id=xsec_id)


def PasteXSec(geom_id, index):
    return _call('live_paste_xsec', geom_id=geom_id, index=index)


def PasteXSecByID(xsec_id):
    return _call('live_paste_xsec_by_id', xsec_id=xsec_id)


def DeleteXSec(geom_id, index):
    """Desktop name for removing a section by index on a geom."""
    return CutXSec(geom_id, index)


def ChangeXSecShape(xsec_surf_id, index, type):
    xsec = GetXSec(xsec_surf_id, index)
    return _call('live_change_xsec_shape', xsec_id=xsec, shape=type)


def ChangeXSecShapeByID(xsec_id, type):
    return _call('live_change_xsec_shape', xsec_id=xsec_id, shape=type)


def GetSubSurfIDVec(geom_id):
    return _call('live_sub_surfs', geom_id=geom_id)


def GetNumSubSurf(geom_id):
    return len(GetSubSurfIDVec(geom_id))


def GetSubSurf(geom_id, index_or_name):
    """Return a sub-surface ID by index, or all IDs with a matching name."""
    if isinstance(index_or_name, str):
        return _call('live_sub_surfs_by_name', geom_id=geom_id, name=index_or_name)
    return _indexed_id(GetSubSurfIDVec(geom_id), index_or_name)


def AddSubSurf(geom_id, type, surfindex=0):
    return _call('live_add_sub_surf', geom_id=geom_id, type=type, surf_index=surfindex)


def DeleteSubSurf(*args):
    """Delete by ``(geom_id, sub_id)`` or the native ``(sub_id,)`` overload."""
    if len(args) == 1:
        return _call('live_delete_sub_surf', sub_id=args[0])
    if len(args) == 2:
        return _call('live_delete_sub_surf', geom_id=args[0], sub_id=args[1])
    raise TypeError('DeleteSubSurf expects (sub_id) or (geom_id, sub_id)')


def ReorderSubSurf(geom_id, sub_id, reorder_type):
    return _call('live_reorder_sub_surf', geom_id=geom_id, sub_id=sub_id, reorder_type=reorder_type)


def GetSubSurfType(sub_id):
    return _call('live_sub_surf_type', sub_id=sub_id)


def GetSubSurfParmIDs(sub_id):
    return _call('live_sub_surf_parm_ids', sub_id=sub_id)


def GetSubSurfName(*args):
    if len(args) == 1:
        return _call('live_sub_surf_name', sub_id=args[0])
    if len(args) == 2:
        return _call('live_sub_surf_name', geom_id=args[0], sub_id=args[1])
    raise TypeError('GetSubSurfName expects (sub_id) or (geom_id, sub_id)')


def SetSubSurfName(*args):
    if len(args) == 2:
        return _call('live_set_sub_surf_name', sub_id=args[0], name=args[1])
    if len(args) == 3:
        return _call('live_set_sub_surf_name', geom_id=args[0], sub_id=args[1], name=args[2])
    raise TypeError('SetSubSurfName expects (sub_id, name) or (geom_id, sub_id, name)')


def GetSubSurfIndex(sub_id):
    return _call('live_sub_surf_index', sub_id=sub_id)


def GetAllSubSurfIDs():
    return _call('live_all_sub_surfs')


# ---------------------------------------------------------------- sets

def GetNumSets():
    return _call('live_num_sets')


def GetSetName(index):
    return _call('live_set_name', index=index)


def GetSetNames():
    return [GetSetName(i) for i in range(GetNumSets())]


def SetSetName(index, name):
    return _call('live_set_set_name', index=index, name=name)


def GetSetIndex(name):
    """Index of a named set, or -1 when it does not exist."""
    if not isinstance(name, str) or not name:
        raise ValueError('A set name is required')
    return _call('live_set_index', name=name)


def GetGeomSet(name):
    """Geometry IDs by native set index or exact set name."""
    if type(name) is int:
        return GetGeomSetAtIndex(name)
    if not isinstance(name, str) or not name:
        raise ValueError('A set name is required')
    return _call('live_geom_set', name=name)


def GetGeomSetAtIndex(index):
    """Geometry IDs in the set at this index."""
    if type(index) is not int or index < 0:
        raise ValueError('Set index must be a non-negative integer')
    return _call('live_geom_set_at_index', index=index)


def GetSetFlag(geom_id, set_index):
    return _call('live_get_set_flag', geom_id=geom_id, set_index=set_index)


def SetSetFlag(geom_id, set_index, flag):
    return _call('live_set_set_flag', geom_id=geom_id, set_index=set_index, flag=bool(flag))


# ---------------------------------------------------------------- parameter info

def GetParmInfo(parm_id):
    return _call('live_parm_info', parm_id=parm_id)


def GetParmInfoByName(geom_id, name, group):
    return _call('live_parm_info', parm_id=_parm_id(geom_id, name, group))


def GetParmValByID(parm_id):
    return _call('live_parm_info', parm_id=parm_id)['value']


def SetParmValByID(parm_id, value):
    return _call('live_parm_set_by_id', parm_id=parm_id, value=float(value))


def _parm_id(geom_id, name, group):
    for pid in GetGeomParmIDs(geom_id):
        info = GetParmInfo(pid)
        if info['name'] == name and info['group'] == group:
            return pid
    raise OpenVSPError(f'Parameter {group}/{name} not found on {geom_id}')


# ---------------------------------------------------------------- scripting shims

def Print(*args):
    """AngelScript-style Print: joins the arguments, optional trailing newline flag.

    The example scripts call ``Print("value = ", false)`` then ``Print(x)``, so a
    trailing bool selects whether a newline is written.
    """
    newline = True
    if args and isinstance(args[-1], bool):
        newline = args[-1]
        args = args[:-1]
    text = ''.join(_as_text(value) for value in args)
    sys.stdout.write(text + ('\n' if newline else ''))
    sys.stdout.flush()


def _as_text(value):
    if isinstance(value, str):
        return value
    if isinstance(value, bool):
        return '1' if value else '0'
    if isinstance(value, float):
        return repr(value)
    return str(value)


def CloseTo(a, b, tol=1e-8):
    """AngelScript closeTo(): absolute difference within a tolerance."""
    return abs(float(a) - float(b)) <= float(tol)


closeTo = CloseTo


def PrintResults(result_id):
    """Print every field of a result, as the ScriptMgr helper does."""
    if not result_id:
        Print('PrintResults: no result ID', True)
        return
    Print('Results: ' + result_id, True)
    for name in GetAllDataNames(result_id):
        kind = GetResultsType(result_id, name)
        try:
            if kind == INT_DATA:
                value = GetIntResults(result_id, name, 0)
            elif kind == DOUBLE_DATA:
                value = GetDoubleResults(result_id, name, 0)
            elif kind == STRING_DATA:
                value = GetStringResults(result_id, name, 0)
            elif kind == VEC3D_DATA:
                value = [(v.x(), v.y(), v.z()) for v in GetVec3dResults(result_id, name, 0)]
            else:
                value = f'<type {kind:d}>'
        except OpenVSPError as exc:
            value = f'<error: {exc}>'
        Print(f'  {name}: {value}', True)


def GetNumTotalErrors():
    """Legacy free function; the queue lives on ErrorMgrSingleton now."""
    return ErrorMgrSingleton.getInstance().GetNumTotalErrors()


def PopLastError():
    return ErrorMgrSingleton.getInstance().PopLastError()


# ---------------------------------------------------------------- generated API

# Bridged functions that return a value but change the session (a new id, a
# result, a moved point). Natives name the verb first, so a prefix is enough;
# their failures must carry a write outcome rather than "nothing happened".
_WRITE_PREFIXES = ('Add', 'Apply', 'Clear', 'Compute', 'Copy', 'Cut', 'Delete', 'Export',
                   'Import', 'Insert', 'Load', 'Move', 'Paste', 'Read', 'Remove', 'Reorder',
                   'Reset', 'Rotate', 'Save', 'Scale', 'Set', 'Transform', 'Translate', 'Update',
                   'Write')


def _is_write(name, returns):
    return returns == 'void' or name.startswith(_WRITE_PREFIXES)


def _api_wrappers():
    """Build one wrapper per native function listed in live_api_table.

    Those functions only take plain inputs and return a scalar or a string list,
    so the shape table is enough to marshal them through the generic bridge.
    """
    from live_api_table import DEFAULTS, FILE_ARGUMENTS, FUNCTIONS, SHAPES

    def make(name, shape):
        types, returns = SHAPES[shape]
        defaults = DEFAULTS.get(name, ())
        file_args = FILE_ARGUMENTS.get(name, ())
        # A returned id does not mean the call was a read: Add* and Compute* write.
        write = _is_write(name, returns)

        def resolved(index, given):
            if index < len(given):
                return given[index], None
            spec = defaults[index] if index < len(defaults) else None
            if spec is None:
                return None, 'missing'
            kind, value = spec
            if kind == 'lit':
                return value, None
            constant = globals().get(value)
            return (constant, None) if constant is not None else (None, 'missing')

        def wrapper(*args):
            if len(args) > len(types):
                raise TypeError(f'{name} expects at most {len(types):d} argument(s), got {len(args):d}')
            filled = []
            for index in range(len(types)):
                value, problem = resolved(index, args)
                if problem:
                    raise TypeError(f'{name} is missing argument {index + 1:d}')
                filled.append(value)
            filled = list(filled)
            for index in file_args:
                # Files live in the workspace: resolve here so no bridged call
                # can read or write outside /work.
                filled[index] = _resolve_path(filled[index])
            args = tuple(filled)
            values = []
            for arg_idx, (kind, value) in enumerate(zip(types, args, strict=False)):
                if kind == 'string':
                    value = _unwrap_geom_dict(value)
                    if not isinstance(value, str):
                        detail = (
                            f'dict with keys {sorted(value.keys())[:8]}'
                            if isinstance(value, dict)
                            else type(value).__name__
                        )
                        raise TypeError(f'{name} arg #{arg_idx + 1} expects a string ID, got {detail}')
                    values.append(value)
                elif kind == 'int':
                    if type(value) is not int:
                        raise TypeError(f'{name} expects an integer argument')
                    values.append(value)
                elif kind == 'bool':
                    values.append(bool(value))
                elif kind == 'vec3d':
                    if not hasattr(value, '__len__') or len(value) != 3:
                        raise TypeError(f'{name} expects a vec3d argument')
                    values.append(f'{float(value[0])!r},{float(value[1])!r},{float(value[2])!r}')
                elif kind == 'vector<vec3d>':
                    values.append('\n'.join(f'{p[0]!r},{p[1]!r},{p[2]!r}' for p in value))
                elif kind == 'vector<double>':
                    values.append('\n'.join(repr(float(v)) for v in value))
                elif kind == 'vector<int>':
                    if any(type(v) is not int for v in value):
                        raise TypeError(f'{name} expects integer values')
                    values.append('\n'.join(str(v) for v in value))
                else:
                    values.append(float(value))
            result = _call('live_api_write' if write else 'live_api',
                           fn=name, shape=shape, args=values,
                           _batch_void=(write and returns == 'void'))
            if returns == 'vec3d':
                return _Vec3d(result)
            if returns == 'vector<vec3d>':
                # Native returns vec3d objects; keep that shape for scripts that
                # call .x()/.y()/.z() on the points.
                return [_Vec3d(point) for point in result]
            return result

        wrapper.__name__ = name
        wrapper.__qualname__ = name
        wrapper.__doc__ = f'Native OpenVSP API bridged by signature ({shape}).'
        return wrapper

    return {name: make(name, shape) for name, shape in FUNCTIONS.items()}


globals().update(_api_wrappers())


def _inject_enums():
    """Add every APIDefines.h enumerator the hand-written facade does not set."""
    from enum_table import ENUMS

    injected = 0
    for name, value in ENUMS.items():
        if name not in globals():
            globals()[name] = value
            injected += 1
    return injected


_ENUM_COUNT = _inject_enums()


# ---------------------------------------------------------------- analyses

def ListAnalysis():
    """Names of every analysis the engine knows (not all are callable here)."""
    return _call('live_list_analysis')


def GetAnalysisInputNames(analysis):
    if not isinstance(analysis, str) or not analysis:
        raise ValueError('An analysis name is required')
    return _call('live_analysis_input_names', analysis=analysis)


def GetAnalysisInputType(analysis, name):
    """RES_DATA_TYPE of an analysis input (-1 when unknown)."""
    if not isinstance(analysis, str) or not analysis:
        raise ValueError('An analysis name is required')
    if not isinstance(name, str) or not name:
        raise ValueError('An analysis input name is required')
    return _call('live_analysis_input_type', analysis=analysis, name=name)


def SetAnalysisInputDefaults(analysis):
    return _call('live_analysis_defaults', analysis=analysis)


def _get_analysis_input(kind, analysis, name, index):
    if type(index) is not int or not 0 <= index <= 2147483647:
        raise ValueError('Analysis input index must be a non-negative 32-bit integer')
    return _call('live_analysis_get_' + kind, analysis=analysis, name=name, index=index)


def GetIntAnalysisInput(analysis, name, index=0):
    return _get_analysis_input('int', analysis, name, index)


def GetDoubleAnalysisInput(analysis, name, index=0):
    return _get_analysis_input('double', analysis, name, index)


def GetStringAnalysisInput(analysis, name, index=0):
    return _get_analysis_input('string', analysis, name, index)


def _set_analysis_input(kind, analysis, name, values, index):
    if type(index) is not int or not 0 <= index <= 2147483647:
        raise ValueError('Analysis input index must be a non-negative 32-bit integer')
    if not isinstance(analysis, str) or not analysis:
        raise ValueError('An analysis name is required')
    if not isinstance(name, str) or not name or '\0' in name:
        raise ValueError('An analysis input name is required')
    if not isinstance(values, (list, tuple)):
        raise ValueError('Analysis input values must be a list or tuple')
    items = list(values)
    if kind == 'int':
        for value in items:
            if type(value) is not int or not -2147483648 <= value <= 2147483647:
                raise ValueError('Expected 32-bit integer analysis input values')
        items = [int(value) for value in items]
    elif kind == 'double':
        for value in items:
            if type(value) not in (int, float):
                raise ValueError('Expected numeric analysis input values')
        items = [float(value) for value in items]
    else:
        for value in items:
            if not isinstance(value, str) or '\0' in value:
                raise ValueError('Expected string analysis input values without NUL')
    return _call('live_analysis_set_' + kind, analysis=analysis, name=name,
                 index=index, values=items)


def SetIntAnalysisInput(analysis, name, values, index=0):
    return _set_analysis_input('int', analysis, name, values, index)


def SetDoubleAnalysisInput(analysis, name, values, index=0):
    return _set_analysis_input('double', analysis, name, values, index)


def SetStringAnalysisInput(analysis, name, values, index=0):
    return _set_analysis_input('string', analysis, name, values, index)


def GetVSPAEROFiles():
    """Standard VSPAERO outputs for the current model, with existence and size.

    Each entry is ``{'path', 'exists', 'size'}``; ``size`` is -1 when missing.
    """
    return _call('live_vspaero_files')


def GetVSPAEROSettingsID():
    """Native settings container ID, independent of the name stored in a .vsp3."""
    return _call('live_vspaero_settings_id')


def GetVSPAERORefWingID():
    return _call('live_vspaero_ref_wing')


def SetVSPAERORefWingID(geom_id):
    return _call('live_vspaero_set_ref_wing', geom_id=geom_id)


def GetVSPAEROModeID():
    return _call('live_vspaero_mode')


def SetVSPAEROModeID(mode_id):
    return _call('live_vspaero_set_mode', mode_id=mode_id)


def GetVSPAEROCGModeID():
    return _call('live_vspaero_cg_mode')


def SetVSPAEROCGModeID(mode_id):
    return _call('live_vspaero_set_cg_mode', mode_id=mode_id)


def GetVSPAEROPath():
    """Directory the engine looks in for the solver programs ("/bin" here)."""
    return _call('live_vspaero_path')


def AddVSPAEROControlSurfaceGroup():
    """Create a control surface group; returns its group ID."""
    return _call('live_vspaero_add_cs_group')


def AutoGroupVSPAEROControlSurfaces():
    """Group every control surface by its own name, as the screen's Auto Group."""
    return _call('live_vspaero_auto_group')


def _control_group_index(value):
    """Accept a zero-based index, a group ID, or an existing group name."""
    groups = list(globals()['GetControlSurfaceGroupIDVec']())
    if type(value) is int and 0 <= value < len(groups):
        return value
    if isinstance(value, str):
        if value in groups:
            return groups.index(value)
        matches = [index for index, group in enumerate(groups)
                   if GetVSPAEROControlGroupName(index) == value]
        if len(matches) == 1:
            return matches[0]
    raise ValueError('A control surface group index, ID, or unique name is required')


def DeleteVSPAEROControlSurfaceGroup(index):
    return _call('live_vspaero_delete_cs_group', index=_control_group_index(index))


def AddAllToVSPAEROControlSurfaceGroup(index):
    return _call('live_vspaero_add_all_cs_group', index=_control_group_index(index))


def RemoveAllFromVSPAEROControlSurfaceGroup(index):
    return _call('live_vspaero_remove_all_cs_group', index=_control_group_index(index))


def GetVSPAEROControlGroupName(index):
    return _call('live_vspaero_get_cs_name', index=_control_group_index(index))


def SetVSPAEROControlGroupName(name, index):
    if not isinstance(name, str) or not name:
        raise ValueError('A control surface group name is required')
    return _call('live_vspaero_set_cs_name', name=name, index=_control_group_index(index))


def GetVSPAEROOutput():
    """Tail of the running (or last) VSPAERO solver output."""
    return _call('live_vspaero_output')


def KillVSPAERO():
    """Ask a running VSPAERO solver to stop, like the screen's Kill Solver."""
    return _call('live_vspaero_kill')


def ExecAnalysis(analysis):
    return _call('live_analysis_run', analysis=analysis)


# ---------------------------------------------------------------- results

def GetAllResultsIDs():
    return _call('live_results_ids')


def GetAllResultsNames():
    """Return the distinct names of results currently in the ResultsMgr."""
    return _call('live_results_names')


def FindResultsID(name, index=0):
    """Return the ID of the index-th result with this name, or '' if absent."""
    if not isinstance(name, str) or not name:
        raise ValueError('A result name is required')
    if type(index) is not int or index < 0:
        raise ValueError('Result index must be a non-negative integer')
    return _call('live_find_results_id', name=name, index=index)


def FindLatestResultsID(name):
    """Return the ID of the newest result with this name, or '' if absent."""
    if not isinstance(name, str) or not name:
        raise ValueError('A result name is required')
    return _call('live_find_latest_results_id', name=name)


def GetNumResults(name):
    """Return how many results with this name are stored."""
    if not isinstance(name, str) or not name:
        raise ValueError('A result name is required')
    return _call('live_num_results', name=name)


def DeleteResult(result_id):
    """Delete one result by ID; unknown IDs are ignored by the ResultsMgr."""
    if not isinstance(result_id, str) or not result_id:
        raise ValueError('A result ID is required')
    return _call('live_delete_result', result_id=result_id)


def DeleteAllResults():
    """Delete every result in the ResultsMgr."""
    return _call('live_delete_all_results')


def GetResultSnapshotCapabilities():
    """Return bridge capabilities; callers must not infer IDs or consistency."""
    return _call('live_result_objects_capabilities')


def GetResultSnapshots(result_ids, fallback=False):
    """Explicit IDs only. Fallback uses separate jobs and is not a snapshot."""
    if not isinstance(result_ids, (list, tuple)) or not 1 <= len(result_ids) <= 32:
        raise ValueError('At most 32 explicit result IDs are supported')
    ids = list(result_ids)
    if any(not isinstance(x, str) or not 1 <= len(x) <= 128 or not all(33 <= ord(c) <= 126 for c in x) for x in ids):
        raise ValueError('Result IDs must be printable ASCII strings of 1..128 bytes')
    raw = request('live_result_objects', json.dumps({'result_ids': ids}, allow_nan=False))
    if isinstance(raw, str):
        envelope = json.loads(raw)
        error = envelope.get('error') or {}
        if fallback and not envelope.get('ok') and (error.get('code') == 'UNSUPPORTED_OPERATION' or error.get('message') in ('Unsupported live operation', 'Unknown operation', 'unknown request: liveResultObjects')):
            out = []
            for result_id in ids:
                try:
                    entry = _batch_result_cache(result_id)
                    out.append({'id': result_id, 'status': 'ok', 'data': entry} if entry is not None else {'id': result_id, 'status': 'over_limit_or_unsupported'})
                except OpenVSPError as exc:
                    if str(exc) != 'Unknown result ID':
                        raise
                    out.append({'id': result_id, 'status': 'unknown'})
            return out
        raise OpenVSPError((envelope.get('error') or {}).get('message', 'Batch result read failed'))
    data = bytes(raw.to_py() if hasattr(raw, 'to_py') else raw)
    if len(data) > 512 * 1024 or len(data) < 8 or data[:4] != b'VRM1':
        raise OpenVSPError('Invalid batch result header')
    count = struct.unpack_from('<I', data, 4)[0]
    if count != len(ids):
        raise OpenVSPError('Batch result count mismatch')
    pos, out = 8, []
    for result_id in ids:
        if pos + 8 > len(data): raise OpenVSPError('Truncated batch result')
        status, size = struct.unpack_from('<II', data, pos); pos += 8
        if status == 1 and size == 0: out.append({'id': result_id, 'status': 'unknown'})
        elif status == 2 and size == 0: out.append({'id': result_id, 'status': 'over_limit_or_unsupported'})
        elif status == 0 and size >= 12 and size <= 512 * 1024 and pos + size <= len(data):
            payload = data[pos:pos + size]; pos += size
            # Reuse the strict VRO1 decoder without another bridge request.
            try:
                entry = _decode_vro1(payload)
            except ValueError as exc:
                raise OpenVSPError('Malformed VRO1 result payload') from exc
            if entry is None:
                raise OpenVSPError('Malformed VRO1 result payload')
            out.append({'id': result_id, 'status': 'ok', 'data': entry})
        else: raise OpenVSPError('Invalid batch result item')
    if pos != len(data): raise OpenVSPError('Trailing batch result bytes')
    return out


def GetResultTree(result_id):
    """Fetch a recursive JSON result tree in one engine request (Phase 3)."""
    return _call('live_result_tree', result_id=result_id)


def _tree_objects(tree):
    return {item['id']: item for item in tree.get('objects', [])}


def parse_results_tree(result_id):
    """Fetch one recursive tree and return both its envelope and ID index."""
    tree = GetResultTree(result_id)
    return tree, _tree_objects(tree)


def _meta(result_id):
    if _RESULT_PARSE_CACHE is None:
        return None
    return _RESULT_PARSE_CACHE.setdefault(result_id, {'names': None, 'name': None, 'types': {}, 'values': {}})


def GetAllDataNames(result_id):
    cached = _meta(result_id)
    if cached is not None and cached['names'] is not None:
        return cached['names']
    value = _call('live_result_names', result_id=result_id)
    if cached is not None:
        cached['names'] = value
    return value


def GetResultsName(result_id):
    cached = _meta(result_id)
    if cached is not None and cached['name'] is not None:
        return cached['name']
    value = _call('live_result_name', result_id=result_id)
    if cached is not None:
        cached['name'] = value
    return value


def GetNumData(result_id, data_name):
    return _call('live_result_num_data', result_id=result_id, name=data_name)


def GetResultsType(result_id, data_name):
    cached = _meta(result_id)
    if cached is not None and data_name in cached['types']:
        return cached['types'][data_name]
    value = _call('live_result_type', result_id=result_id, name=data_name)
    if cached is not None:
        cached['types'][data_name] = value
    return value


def GetResultShape(result_id, data_name, index=0):
    """Diagnostic: rows/cols/total of one result field without transferring it."""
    return _call('live_result_shape', result_id=result_id, name=data_name, index=index)


def GetIntResults(result_id, data_name, index=0):
    return _numeric_values(result_id, data_name, index, INT_DATA)


def GetBinaryResults(result_id, data_name, index=0):
    """Read bounded binary chunks, preserving IEEE-754 values and ragged rows."""
    return _binary_results(result_id, data_name, index, None)


def _binary_results(result_id, data_name, index, wanted_kind):
    result, row, offset, expected_kind, expected_rows, row_length = [], 0, 0, None, None, None
    string_bytes = bytearray()
    while True:
        raw = request('live_result_binary_field', json.dumps({'result_id': result_id, 'name': data_name, 'index': index, 'row': row, 'offset': offset}, allow_nan=False))
        if isinstance(raw, str):
            response = json.loads(raw)
            raise OpenVSPError((response.get('error') or {}).get('message', 'Binary result failed'))
        data = bytes(raw.to_py() if hasattr(raw, 'to_py') else raw)
        if len(data) < 28 or data[:4] != b'VRB2':
            raise OpenVSPError('Invalid binary result header')
        kind, rows, actual_row, length, actual_offset, count = struct.unpack_from('<6I', data, 4)
        if kind not in (INT_DATA, INT_MATRIX_DATA, DOUBLE_DATA, DOUBLE_MATRIX_DATA, VEC3D_DATA, STRING_DATA):
            raise OpenVSPError('Unsupported binary result type')
        if wanted_kind is not None and kind != wanted_kind and expected_kind is None:
            return []
        if expected_kind is None:
            expected_kind, expected_rows = kind, rows
            if kind in (INT_DATA, DOUBLE_DATA) and rows != 1:
                raise OpenVSPError('Invalid binary result shape')
        if kind != expected_kind or rows != expected_rows or actual_row != row or actual_offset != offset or row > rows:
            raise OpenVSPError('Inconsistent binary result chunk')
        if row_length is not None and length != row_length:
            raise OpenVSPError('Result changed during binary read')
        if row == rows and (rows != 0 or length != 0 or count != 0):
            raise OpenVSPError('Invalid empty binary result')
        if kind == VEC3D_DATA and row < rows and length != 3:
            raise OpenVSPError('Invalid vector result shape')
        size, fmt = (1, None) if kind == STRING_DATA else ((4, 'i') if kind in (INT_DATA, INT_MATRIX_DATA) else (8, 'd'))
        if offset > length or count != min(4096, length - offset) or len(data) != 28 + count * size:
            raise OpenVSPError('Invalid binary result chunk length')
        if kind == STRING_DATA and offset + count > length:
            raise OpenVSPError('Invalid string byte range')
        if row == rows:
            return []
        if kind == STRING_DATA:
            string_bytes.extend(data[28:])
        else:
            if offset == 0:
                result.append([])
            result[-1].extend(struct.unpack_from(f'<{count:d}{fmt}', data, 28))
        offset += count
        row_length = length
        if offset == length:
            if kind == STRING_DATA:
                try:
                    result.append(string_bytes.decode('utf-8'))
                except UnicodeDecodeError as exc:
                    raise OpenVSPError('Invalid UTF-8 in binary result') from exc
                string_bytes = bytearray()
            row += 1
            offset, row_length = 0, None
            if row == rows:
                return result[0] if kind in (INT_DATA, DOUBLE_DATA) else result


def _numeric_values(result_id, data_name, index, kind):
    cached = _meta(result_id)
    key = (data_name, int(index), kind)
    if cached is not None and key in cached['values']:
        return cached['values'][key]
    # A valid field of another type has the same empty result as before.
    value = _binary_results(result_id, data_name, index, kind)
    if cached is not None:
        cached['values'][key] = value
    return value


def GetDoubleResults(result_id, data_name, index=0):
    return _numeric_values(result_id, data_name, index, DOUBLE_DATA)


def GetStringResults(result_id, data_name, index=0):
    return _numeric_values(result_id, data_name, index, STRING_DATA)


def GetDoubleMatResults(result_id, data_name, index=0):
    return _numeric_values(result_id, data_name, index, DOUBLE_MATRIX_DATA)


def _decode_vro1(data):
    try:
        if len(data) > 512 * 1024 or data[:4] != b'VRO1': raise ValueError('invalid VRO1 header')
        pos = 4
        def number():
            nonlocal pos
            if pos + 4 > len(data): raise ValueError('truncated number')
            value, = struct.unpack_from('<I', data, pos); pos += 4; return value
        def text():
            nonlocal pos
            size = number()
            if size > len(data) - pos: raise ValueError('truncated string')
            value = data[pos:pos + size].decode('utf-8'); pos += size; return value
        def vector(fmt):
            nonlocal pos
            n = number(); size = struct.calcsize(fmt)
            if n > 32768 or n > (len(data) - pos) // size: raise ValueError('invalid vector size')
            add_items(n)
            values = list(struct.unpack_from(f'<{n:d}{fmt}', data, pos)); pos += n * size; return values
        name, count = text(), number()
        if count > 1024: raise ValueError('too many fields')
        entry = {'names': [], 'name': name, 'types': {}, 'values': {}}
        items = 0
        def add_items(n):
            nonlocal items
            if n > 32768 - items: raise ValueError('too many aggregate items')
            items += n
        for _ in range(count):
            field, kind = text(), number()
            if field in entry['types']: return None
            if kind == INT_DATA: value = vector('i')
            elif kind == DOUBLE_DATA: value = vector('d')
            elif kind == STRING_DATA:
                n = number()
                if n > 32768: raise ValueError('too many values')
                add_items(n)
                value = [text() for _ in range(n)]
            elif kind == INT_MATRIX_DATA:
                n = number()
                if n > 32768: raise ValueError('too many values')
                add_items(n)
                value = [vector('i') for _ in range(n)]
            elif kind == DOUBLE_MATRIX_DATA:
                n = number()
                if n > 32768: raise ValueError('too many values')
                add_items(n)
                value = [vector('d') for _ in range(n)]
            elif kind == VEC3D_DATA:
                n = number()
                if n > 32768 or n > (len(data) - pos) // 24: return None
                add_items(n)
                value = [list(struct.unpack_from('<3d', data, pos + 24 * i)) for i in range(n)]; pos += n * 24
            else: return None
            entry['names'].append(field); entry['types'][field] = kind; entry['values'][(field, 0, kind)] = value
        return entry if pos == len(data) else None
    except (UnicodeDecodeError, struct.error, OverflowError) as exc:
        raise ValueError('invalid VRO1 payload') from exc


def _batch_result_cache(res_id):
    """Decode one VRO1 object; malformed/unsupported data safely falls back."""
    raw = request('live_result_object', json.dumps({'result_id': res_id}, allow_nan=False))
    if isinstance(raw, str):
        envelope = json.loads(raw)
        if not envelope.get('ok'):
            raise OpenVSPError((envelope.get('error') or {}).get('message', 'Result object read failed'))
        return None
    data = bytes(raw.to_py() if hasattr(raw, 'to_py') else raw)
    if len(data) > 512 * 1024 or data[:4] != b'VRO1': return None
    try:
        return _decode_vro1(data)
    except (ValueError, UnicodeDecodeError, struct.error, OverflowError):
        return None


def parse_results_object(res_id, vsp_instance=None):
    """Desktop parser, with an operation-scoped cache that cannot go stale later."""
    import openvsp_utilities
    # Preserve the facade's instance validation before any bridge request.
    get_instance(vsp_instance)
    global _RESULT_PARSE_CACHE
    previous = _RESULT_PARSE_CACHE
    if previous is None:
        _RESULT_PARSE_CACHE = {}
    try:
        if res_id not in _RESULT_PARSE_CACHE:
            try:
                entry = _batch_result_cache(res_id)
                if entry is not None:
                    _RESULT_PARSE_CACHE[res_id] = entry
            except OpenVSPError:
                # Older engines and unsupported snapshots use the original reads.
                pass
        return openvsp_utilities.parse_results_object(res_id, sys.modules[__name__])
    finally:
        if previous is None:
            _RESULT_PARSE_CACHE = None


def _tree_result(result_id, parsed):
    item = parsed.get(result_id)
    if item is None:
        raise OpenVSPError(f'Result tree object missing: {result_id}')
    names = []
    fields = {}
    for field in item.get('fields', []):
        if field['name'] not in names:
            names.append(field['name'])
        fields[field['name']] = field.get('value')
    return namedtuple(item.get('name') or 'Results', names)(**fields)


def parse_results_object_fast(res_id, vsp_instance=None):
    """Fast live parser: fetch the recursive ResultsMgr graph once."""
    tree, parsed = parse_results_tree(res_id)
    return _tree_result(res_id, parsed), tree, parsed


def parse_surface_patches_fast(export_set, remove_degenerate=True, vsp_instance=None):
    """SurfacePatches helper using one recursive result-tree request."""
    import numpy as np
    from surface_patches import Surface, SurfaceComponent, SurfacePatch
    SetIntAnalysisInput('SurfacePatches', 'Set', [export_set])
    root = ExecAnalysis('SurfacePatches')
    tree, objects = parse_results_tree(root)

    def value(result_id, name):
        item = objects.get(result_id)
        if item is None:
            raise OpenVSPError(f'Result tree object missing: {result_id}')
        for field in item.get('fields', []):
            if field['name'] == name:
                return field.get('value')
        return []

    components = []
    for comp_id in value(root, 'components'):
        surfaces = []
        for surf_id in value(comp_id, 'surfaces'):
            patches = []
            for patch_id in value(surf_id, 'patches'):
                x = value(patch_id, 'x')
                if remove_degenerate and (len(x) <= 1 or len(x[0]) <= 1):
                    continue
                patches.append(SurfacePatch(value(patch_id, 'comp_id')[0], value(patch_id, 'surf_index')[0],
                                            value(patch_id, 'patch_index')[0], np.array(x),
                                            np.array(value(patch_id, 'y')), np.array(value(patch_id, 'z')),
                                            np.array(value(patch_id, 'nx')), np.array(value(patch_id, 'ny')),
                                            np.array(value(patch_id, 'nz'))))
            surfaces.append(Surface(value(surf_id, 'comp_id')[0], value(surf_id, 'surf_index')[0], patches))
        if surfaces:
            components.append(SurfaceComponent(value(comp_id, 'name')[0], value(comp_id, 'id')[0], surfaces))
    return components


class _Vec3d:
    def __init__(self, xyz):
        self._xyz = xyz

    def x(self): return self._xyz[0]
    def y(self): return self._xyz[1]
    def z(self): return self._xyz[2]

    # A vec3d is also a 3-element sequence, so a point read from the model can be
    # handed straight back to an API that takes one.
    def __len__(self): return 3
    def __getitem__(self, index): return self._xyz[index]
    def __iter__(self): return iter(self._xyz)
    def to_list(self): return [self._xyz[0], self._xyz[1], self._xyz[2]]

    def __repr__(self):
        return f'vec3d({self._xyz[0]!r}, {self._xyz[1]!r}, {self._xyz[2]!r})'


def GetVec3dResults(result_id, data_name, index=0):
    return [_Vec3d(p) for p in _numeric_values(result_id, data_name, index, VEC3D_DATA)]


class vec3d(_Vec3d):
    """Construct a native-compatible three component value for vector API arguments."""
    def __init__(self, x=0.0, y=0.0, z=0.0):
        super().__init__((float(x), float(y), float(z)))
