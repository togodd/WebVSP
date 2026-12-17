"""Native airfoil profile writing (NACA, VKT, CST/Kulfan, .dat file, coordinates)."""
from __future__ import annotations

import math
import re

from vspkit_airfoil_coords import (  # noqa: F401
    _AIRFOIL_PARAMETER_NAMES,
    AirfoilCoordinates,
    _airfoil_station_indices,
    _bounded_coordinates,
    _collapse_consecutive_duplicates,
    _normalized_airfoil_sides,
    _selected_airfoil_stations,
    _shape_name,
    _xyz_rows,
    airfoil_profile,
)
from vspkit_core import (
    _api,
    _batch_active,
    _unwrap_geom_id,
    _write_parm,
    _write_parms_many,
    vsp,
)


def _extract_cst_spec(spec):
    """Normalize both {upper, lower} and AeroSandbox kulfan_parameters dicts."""
    raw_up = spec.get('upper_weights') if 'upper_weights' in spec else spec.get('upper')
    raw_lo = spec.get('lower_weights') if 'lower_weights' in spec else spec.get('lower')
    if raw_up is None or raw_lo is None:
        raise ValueError('CST airfoil requires upper/lower (or upper_weights/lower_weights)')
    try:
        upper = [float(v) for v in raw_up]
        lower = [float(v) for v in raw_lo]
    except (TypeError, ValueError) as exc:
        raise ValueError('CST weights must be finite numeric sequences') from exc
    if not (2 <= len(upper) <= 32 and 2 <= len(lower) <= 32):
        raise ValueError('CST needs 2..32 finite coefficients per side')
    if not all(math.isfinite(v) for v in upper + lower):
        raise ValueError('CST needs 2..32 finite coefficients per side')
    te_raw = spec.get('TE_thickness', spec.get('te_thickness'))
    te_thickness = None
    if te_raw is not None:
        te_thickness = float(te_raw)
        if not math.isfinite(te_thickness) or te_thickness < 0.0 or te_thickness >= 0.5:
            raise ValueError('CST TE_thickness must be finite in [0, 0.5)')
    le_raw = spec.get('leading_edge_weight')
    le_weight = None
    if le_raw is not None:
        le_weight = float(le_raw)
        if not math.isfinite(le_weight):
            raise ValueError('CST leading_edge_weight must be finite')
    return upper, lower, te_thickness, le_weight


def _parse_airfoil_spec(spec):
    raw = str(spec).strip()
    text = raw.upper()
    if isinstance(spec, dict):
        kind = str(spec.get("type", "")).lower()
        raw_code = str(spec.get("code", "")).strip().upper()
        digits = re.sub(r'^NACA[\s-]*', '', raw_code).strip()
        if not kind and (spec.get("file") or spec.get("path")):
            kind = "dat_file"
            spec = {**spec, "path": spec.get("file") or spec.get("path")}
        elif not kind and ('upper_weights' in spec and 'lower_weights' in spec):
            kind = "cst"
        elif kind in ("kulfan", "kulfan_cst", "cst_airfoil"):
            kind = "cst"
        elif kind in ("file", "dat", "airfoil_file"):
            kind = "dat_file"
        elif kind in ("", "four_series", "naca4", "4") and not digits and ("thickness" in spec or "tc" in spec):
            tc = float(spec.get("thickness", spec.get("tc")))
            camber = float(spec.get("camber", 0.0))
            camber_loc = float(spec.get("camber_loc", spec.get("camber_location", 0.4)))
            return spec, "four_series", vsp.XS_FOUR_SERIES, tc, camber, camber_loc
    else:
        kind = "naca" if text.startswith("NACA") else text.lower()
        digits = re.sub(r'^NACA[\s-]*', '', text).strip() if text.startswith("NACA") else text
        if kind.startswith("file:") or kind.endswith(".dat"):
            spec = {"type": "dat_file", "path": raw[5:] if raw.lower().startswith("file:") else raw}
            kind = "dat_file"
    is_explicit_six = kind in ("six_series", "naca6")
    if not is_explicit_six and (kind in ("naca4", "4") or (kind == "naca" and len(digits) == 4) or (digits.isdigit() and len(digits) == 4)):
        return spec, kind, vsp.XS_FOUR_SERIES, int(digits[2:]) / 100.0, int(digits[0]) / 100.0, int(digits[1]) / 10.0
    is_five_digit = bool(re.fullmatch(r'[1-6][1-5]0(?:0[1-9]|[1-9][0-9])', digits))
    if not is_explicit_six and (kind in ("naca5", "5") or (is_five_digit and (kind == "naca" or digits.isdigit()))):
        if not is_five_digit:
            raise ValueError('Native five-digit profiles require non-reflex NACA codes; use CST/points for reflex')
        return spec, kind, vsp.XS_FIVE_DIGIT, int(digits[3:]) / 100.0, int(digits[0]) * .15, int(digits[1]) * .05
    m6 = re.fullmatch(r'(6[3-5]A|6[3-7])[-\s]?(\d)(\d{2})', digits)
    if m6:
        series_code, cli_digit, tc_digits = m6.group(1), int(m6.group(2)), int(m6.group(3))
        if tc_digits < 1:
            raise ValueError('NACA 6-series thickness must be >= 1%')
        spec_dict = {
            "type": "six_series",
            "series": series_code,
            "ideal_cl": cli_digit / 10.0,
            "tc": tc_digits / 100.0,
            "a": 0.8 if series_code.endswith("A") else 1.0,
        }
        return spec_dict, "six_series", vsp.XS_SIX_SERIES, spec_dict["tc"], spec_dict["ideal_cl"], spec_dict["a"]
    if not is_explicit_six and ((kind == "naca" and len(digits) == 5 and digits.isdigit()) or (digits.isdigit() and len(digits) == 5)):
        raise ValueError('Native five-digit profiles require non-reflex NACA codes; use CST/points for reflex')
    if is_explicit_six and isinstance(spec, dict):
        if spec.get("code") is not None:
            raise ValueError(
                f"Unsupported NACA 6-series code {spec.get('code')!r}; supported native series are 63/64/65/66/67 and 63A/64A/65A."
            )
        if "series" not in spec or "tc" not in spec or "ideal_cl" not in spec:
            raise ValueError("NACA 6-series dict requires 'code' or explicit 'series', 'tc', and 'ideal_cl'")
        series_norm = str(spec["series"]).strip().upper()
        if series_norm not in ('63', '64', '65', '66', '67', '63A', '64A', '65A'):
            raise ValueError(f"Unsupported NACA 6-series {spec['series']!r}; supported native series are 63/64/65/66/67 and 63A/64A/65A.")
        return {**spec, "series": series_norm}, kind, vsp.XS_SIX_SERIES, spec['tc'], spec['ideal_cl'], spec.get('a', 1.)
    if kind in ('cst', 'dat_file', 'points'):
        return spec, kind, (vsp.XS_CST_AIRFOIL if kind == 'cst' else vsp.XS_FILE_AIRFOIL), None, None, None
    if kind in ("biconvex", "bi"):
        return spec, kind, vsp.XS_BICONVEX, float(spec.get("tc", 0.04)) if isinstance(spec, dict) else 0.04, 0.0, 0.4
    if kind in ("wedge",):
        return spec, kind, vsp.XS_WEDGE, float(spec.get("tc", 0.04)) if isinstance(spec, dict) else 0.04, 0.0, 0.4
    if kind in ("vkt", "vkt_airfoil") and isinstance(spec, dict):
        return spec, kind, vsp.XS_VKT_AIRFOIL, None, None, None
    if kind in ("naca4_modified", "naca4_mod") and isinstance(spec, dict):
        return spec, kind, vsp.XS_FOUR_DIGIT_MOD, None, None, None
    if kind in ("naca5_modified", "naca5_mod") and isinstance(spec, dict):
        return spec, kind, vsp.XS_FIVE_DIGIT_MOD, None, None, None
    if kind in ("one_six_series", "1_six_series") and isinstance(spec, dict):
        return spec, kind, vsp.XS_ONE_SIX_SERIES, None, None, None
    if isinstance(spec, str):
        try:
            from vspkit_airfoil_presets import get_airfoil_preset

            preset = get_airfoil_preset(raw)
            if isinstance(preset, dict) and isinstance(preset.get("kulfan"), dict):
                return {"type": "cst", **preset["kulfan"]}, "cst", vsp.XS_CST_AIRFOIL, None, None, None
        except (ImportError, KeyError):
            pass
    raise ValueError(f"Unsupported airfoil profile {spec!r}; use a native family, built-in preset (e.g. 'mh60', 's5010', 'clarky'), VKT/CST definition, .dat file, or coordinate loading.")


def set_airfoil(geom_id, spec, stations=None):
    """Apply a native airfoil family (including Kulfan CST) and read it back."""
    geom_id = _unwrap_geom_id(geom_id)
    requested_stations = stations
    spec, kind, shape, thickness, camber, camber_loc = _parse_airfoil_spec(spec)
    cst_parsed = _extract_cst_spec(spec) if kind == 'cst' else None
    expected_sides = None
    if kind == 'points':
        upper, lower = [], []
        for side, target in (('upper', upper), ('lower', lower)):
            points = spec[side]
            if not isinstance(points, (list, tuple)):
                raise ValueError(f'Airfoil {side} coordinates must be a list')
            for point in points:
                if not isinstance(point, (list, tuple)) or len(point) != 2:
                    raise ValueError(f'Airfoil {side} points need two finite values')
                target.append((point[0], point[1]))
        expected_sides = _normalized_airfoil_sides(upper, lower)

    surf = _api("GetXSecSurf")(geom_id, 0)
    count = _api("GetNumXSec")(surf)
    selected = _selected_airfoil_stations(stations, count)
    summaries = []
    for index in selected:
        _api("ChangeXSecShape")(surf, index, shape)
        section = _api("GetXSec")(surf, index)
        values = {"ThickChord": thickness}
        if shape == vsp.XS_FOUR_SERIES:
            values.update(CamberInputFlag=0, Camber=camber, CamberLoc=camber_loc or .2)
        elif shape == vsp.XS_FIVE_DIGIT:
            values.update(IdealCl=camber, CamberLoc=camber_loc)
        elif shape == vsp.XS_SIX_SERIES:
            series = ['63', '64', '65', '66', '67', '63A', '64A', '65A'].index(str(spec['series']))
            values.update(Series=series, IdealCl=camber)
            if series < 5:
                values['A'] = camber_loc
        elif shape == vsp.XS_VKT_AIRFOIL:
            values.update(Epsilon=spec['epsilon'], Kappa=spec['kappa'], Tau=spec['tau_deg'])
        elif shape == vsp.XS_FOUR_DIGIT_MOD:
            values.update(ThickChord=spec['thickness_ratio'], Camber=spec['camber'],
                          CamberLoc=spec['camber_location'], ThickLoc=spec['thickness_location'],
                          LERadIndx=spec['leading_edge_radius_index'])
        elif shape == vsp.XS_FIVE_DIGIT_MOD:
            values.update(ThickChord=spec['thickness_ratio'], IdealCl=spec['ideal_cl'],
                          CamberLoc=spec['camber_location'], ThickLoc=spec['thickness_location'],
                          LERadIndx=spec['leading_edge_radius_index'])
        elif shape == vsp.XS_ONE_SIX_SERIES:
            values.update(ThickChord=spec['thickness_ratio'], IdealCl=spec['ideal_cl'])
        nonzero = [(n, v) for n, v in values.items() if v is not None]
        if nonzero and _batch_active() and hasattr(vsp, '_batch_execute'):
            pids = vsp._batch_execute([{'op': 'live_xsec_parm', 'xsec_id': section, 'name': n} for n, _ in nonzero])
            _write_parms_many([(p, v) for p, (_, v) in zip(pids, nonzero, strict=False)], update=False, verify=True)
        else:
            for n, v in nonzero:
                _write_parm(_api("GetXSecParm")(section, n), v)
        summary = {'station': index, 'xsec_id': section, 'shape': shape, 'shape_name': _shape_name(shape)}
        if kind == 'cst' and cst_parsed is not None:
            up_w, lo_w, te_thick, le_weight = cst_parsed
            cont_le = _api("GetXSecParm")(section, "ContLERad")
            if cont_le:
                _api("SetParmVal")(cont_le, 0.0)
            vsp.SetUpperCST(section, len(up_w) - 1, up_w)
            vsp.SetLowerCST(section, len(lo_w) - 1, lo_w)
            if te_thick is not None:
                close_type_p = _api("GetXSecParm")(section, "TE_Close_Type")
                close_rel_p = _api("GetXSecParm")(section, "TE_Close_AbsRel")
                close_tc_p = _api("GetXSecParm")(section, "TE_Close_Thick_Chord")
                if te_thick > 0.0 and close_type_p and close_rel_p and close_tc_p:
                    _write_parms_many([
                        (close_type_p, getattr(vsp, 'CLOSE_SKEWBOTH', 3)),
                        (close_rel_p, getattr(vsp, 'REL', 1)),
                        (close_tc_p, te_thick),
                    ], update=True, verify=True)
                elif te_thick == 0.0 and close_type_p:
                    _write_parm(close_type_p, getattr(vsp, 'CLOSE_NONE', 0))
            vsp.Update()
            actual_up = [float(x) for x in vsp.GetUpperCSTCoefs(section)]
            actual_lo = [float(x) for x in vsp.GetLowerCSTCoefs(section)]
            if len(actual_up) != len(up_w) or any(abs(a - b) > 1e-9 for a, b in zip(actual_up, up_w, strict=False)):
                raise ValueError('Native CST upper coefficient readback mismatch')
            if len(actual_lo) != len(lo_w) or any(abs(a - b) > 1e-9 for a, b in zip(actual_lo, lo_w, strict=False)):
                raise ValueError('Native CST lower coefficient readback mismatch')
            summary['cst_coefficients'] = {'upper': actual_up, 'lower': actual_lo}
            summary['kulfan_parameters'] = {
                'upper_weights': actual_up, 'lower_weights': actual_lo,
                'TE_thickness': te_thick if te_thick is not None else 0.0,
            }
            if le_weight is not None and abs(le_weight) > 1e-9:
                summary['leading_edge_weight_note'] = (
                    'OpenVSP XS_CST_AIRFOIL uses pure Bernstein CST without the Kulfan LEM term; '
                    f'leading_edge_weight={le_weight:.6g} was not applied natively.'
                )
        elif kind == 'dat_file':
            vsp.ReadFileAirfoil(section, str(spec['path']))
            vsp.Update()
        elif kind == 'points':
            vsp.SetAirfoilPnts(section, *expected_sides)
            vsp.Update()
        else:
            vsp.Update()
        if vsp.GetXSecShape(section) != shape:
            raise ValueError('Native airfoil shape readback mismatch')
        if expected_sides is not None or kind == 'dat_file':
            actual_upper = _xyz_rows(vsp.GetAirfoilUpperPnts(section))
            actual_lower = _xyz_rows(vsp.GetAirfoilLowerPnts(section))
            if expected_sides is not None:
                for expected, actual, name in zip(expected_sides, (actual_upper, actual_lower), ('upper', 'lower'), strict=False):
                    if len(expected) != len(actual) or any(
                        abs(a - b) > 1e-6
                        for ep, ap in zip(expected, actual, strict=False)
                        for a, b in zip(ep, ap, strict=False)
                    ):
                        raise ValueError(f'Native airfoil {name} coordinate readback mismatch')
            if any(len(side) < 3 or any(not math.isfinite(v) for p in side for v in p) for side in (actual_upper, actual_lower)):
                raise ValueError('Native file airfoil returned invalid coordinates')
            if max(p[1] for p in actual_upper) - min(p[1] for p in actual_lower) <= 0:
                raise ValueError('Native file airfoil has no positive thickness')
            summary.update({
                'upper_count': len(actual_upper), 'lower_count': len(actual_lower),
                'max_thickness': max(p[1] for p in actual_upper) - min(p[1] for p in actual_lower),
                'leading_edge_gap': abs(actual_upper[0][1] - actual_lower[0][1]),
                'trailing_edge_gap': abs(actual_upper[-1][1] - actual_lower[-1][1]),
            })
        summaries.append(summary)
    _api("Update")()
    return {
        "ok": True, "geom_id": geom_id, "requested_stations": requested_stations,
        "resolved_stations": selected, "stations": summaries,
        "shape": int(shape), "shape_name": _shape_name(shape),
    }


def apply_airfoil_preset(geom_id, preset_name: str, *, stations="all") -> dict:
    """Apply a preset through the native CST/NACA writer and return native readback."""
    from vspkit_airfoil_presets import get_airfoil_preset

    preset = get_airfoil_preset(preset_name)
    spec = {"type": "cst", **preset["kulfan"]} if "kulfan" in preset else {"type": "biconvex", "tc": preset["max_thickness"]}
    result = set_airfoil(geom_id, spec, stations=stations)
    return {**result, "preset": preset["id"], "source": preset["source"]}
