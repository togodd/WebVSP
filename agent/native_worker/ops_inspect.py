"""Full candidate inspection for the Linux native OpenVSP worker (100% browser parity)."""
from __future__ import annotations

import re
from typing import Any

import openvsp as vsp

from native_worker.common import configuration_summary, finite, geom_tree, parm_info, vspaero_settings_container

_WING_SOURCE_PARMS = frozenset({
    "Span", "ProjectedSpan", "Area", "Root_Chord", "Tip_Chord",
    "Avg_Chord", "Taper", "Sweep", "Dihedral", "Twist",
})
_HEADLINE_TOTALS = frozenset({
    "TotalSpan", "TotalArea", "TotalChord", "TotalAR", "TotalProjectedSpan", "TotalLength",
})
_DRIVER_RE = re.compile(
    r"(?:span|chord|area|aspect|taper|sweep|dihedral|twist|length|width|height|diameter|"
    r"fine|thick|camber|location|rotation|pointmass|density|mass_area|ustart|uend|deflection)",
    re.I,
)
_SWEEP_KEYS = (
    "MachStart", "BetaStart", "ReCref", "Vinf", "Rho",
    "Sref", "bref", "cref", "Xcg", "Ycg", "Zcg", "WakeNumIter", "RefFlag",
)
_WING_SUMMARY_DIMS = ("TotalProjectedSpan", "TotalArea", "TotalChord", "TotalAR")
_WING_DRIVER_KEYS = (
    "Span", "Area", "Root_Chord", "Tip_Chord", "Taper", "Sweep",
    "Sweep_Location", "Dihedral", "Twist", "InLEMode", "OutLEMode", "InTEMode", "OutTEMode",
)
_MASS_KEYS = ("PointMass", "Mass_Area", "Density")
_SUBSURF_RANGE_KEYS = ("UStart", "UEnd", "Length_C_Start", "Length_C_End")
_VSPAERO_BRIEF_KEYS = (
    "GeomSet", "ThinGeomSet", "Sref", "bref", "cref", "RefFlag",
    "MachStart", "ReCref", "Vinf", "Rho", "WakeNumIter",
)


def _is_wing_source_parm(geom_type: str, parm: dict[str, Any]) -> bool:
    return (
        geom_type.lower() == "wing"
        and parm["groupName"] == "XSec"
        and parm["group"] == "XSec_0"
        and parm["name"] in _WING_SOURCE_PARMS
    )


def _priority(geom_type: str, p: dict[str, Any]) -> int:
    is_flag = p["type"] != 0 or p["name"].lower().endswith("flag")
    if is_flag or p["group"] == "EndCap" or p["groupName"] == "EndCap":
        return 3
    if p["name"] in _HEADLINE_TOTALS:
        return 0
    if geom_type.lower() == "wing" and re.fullmatch(r"XSec_[1-9]\d*", p["group"]) and p["name"] in _WING_SOURCE_PARMS:
        return 0
    if p["active"] and _DRIVER_RE.search(p["name"]) and p["group"] not in ("XSec_0", "Mass_Props"):
        return 1
    if p["group"] in ("XSec_0", "Mass_Props"):
        return 2
    return 1


def _rank(geom_type: str, parms: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [p for _, p in sorted(enumerate(parms), key=lambda pair: (_priority(geom_type, pair[1]), pair[0]))]


def _matches_query(p: dict[str, Any], query: str | None) -> bool:
    terms = [t.strip().lower() for t in re.split(r"[|,\s]+", query or "") if t.strip()]
    if not terms:
        return True
    hay = f"{p['name']} {p['group']} {p['groupName']}".lower()
    return any(t in hay for t in terms)


def _get_surfaces(gid: str) -> list[dict[str, Any]]:
    out = []
    for sid in vsp.GetXSecSurfIDVec(gid):
        n = vsp.GetNumXSec(sid)
        out.append({"id": sid, "xsecs": [vsp.GetXSec(sid, i) for i in range(n)]})
    return out


def _bbox(gid: str) -> dict[str, list[float]] | None:
    try:
        lo = vsp.GetGeomBBoxMin(gid, 0, True)
        hi = vsp.GetGeomBBoxMax(gid, 0, True)
        mn = [float(lo.x()), float(lo.y()), float(lo.z())]
        mx = [float(hi.x()), float(hi.y()), float(hi.z())]
        if all(finite(v) for v in mn + mx):
            return {"min": mn, "max": mx}
    except Exception:
        pass
    return None


def _read_sets(geom_ids: set[str], named_only: bool) -> list[dict[str, Any]]:
    count = min(64, vsp.GetNumSets())
    first = 3 if named_only else 0
    sets = []
    for idx in range(first, count):
        name = vsp.GetSetName(idx)
        members = [g for g in vsp.GetGeomSetAtIndex(idx) if g in geom_ids]
        if named_only and not members and name == f"Set_{idx - 3}":
            continue
        sets.append({"index": idx, "name": name, "geometry_ids": members})
    return sets


def _part_summary(geom: dict[str, Any], rows: list[dict[str, Any]]) -> dict[str, Any]:
    gtype = geom["type"].upper()
    dims: dict[str, float] = {}
    if gtype == "WING":
        for r in rows:
            if r["group"] == "WingGeom" and r["name"] in _WING_SUMMARY_DIMS and finite(r["value"]):
                dims[r["name"]] = float(r["value"])
    elif gtype == "FUSELAGE":
        for r in rows:
            if r["group"] == "Design" and r["name"] == "Length" and finite(r["value"]):
                dims["Length"] = float(r["value"])
        max_w = max((float(r["value"]) for r in rows if r["name"] == "Width" and finite(r["value"])), default=None)
        max_h = max((float(r["value"]) for r in rows if r["name"] == "Height" and finite(r["value"])), default=None)
        if max_w is not None:
            dims["MaxWidth"] = max_w
        if max_h is not None:
            dims["MaxHeight"] = max_h
    elif gtype in ("PROP", "PROPELLER"):
        for r in rows:
            if r["group"] == "Design" and r["name"] in ("Diameter", "NumBlade", "RPM") and finite(r["value"]):
                dims[r["name"]] = float(r["value"])
    else:
        for r in rows:
            if r["group"] == "Design" and r["name"] in ("Length", "Diameter", "Width", "Height", "Radius", "Span", "Chord") and finite(r["value"]):
                dims[r["name"]] = float(r["value"])
    subs = list(vsp.GetSubSurfIDVec(geom["id"]))
    ctrl_count = sum(1 for sid in subs if vsp.GetSubSurfType(sid) == vsp.SS_CONTROL)
    out: dict[str, Any] = {"type": gtype, "dimensions": dims, "control_count": ctrl_count}
    if gtype == "WING":
        airfoils = _extract_airfoil_summary(geom["id"], max_stations=2)
        if airfoils:
            out["airfoil_brief"] = airfoils
    pm = next((r["value"] for r in rows if r["group"] == "Mass_Props" and r["name"] == "PointMass" and finite(r["value"])), None)
    if pm is not None:
        mains = vsp.GetNumMainSurfs(geom["id"])
        total = vsp.GetTotalNumSurfs(geom["id"])
        if mains > 0 and total >= mains:
            out["stored_mass_kg"] = float(pm * total / mains)
    return out


def _extract_airfoil_summary(gid: str, max_stations: int = 32) -> list[dict[str, Any]]:
    surfs = list(vsp.GetXSecSurfIDVec(gid))
    if not surfs:
        return []
    out: list[dict[str, Any]] = []
    for s_idx, surf in enumerate(surfs):
        n_xsec = vsp.GetNumXSec(surf)
        for i in range(n_xsec):
            if len(out) >= max_stations:
                return out
            xid = vsp.GetXSec(surf, i)
            shape = int(vsp.GetXSecShape(xid))
            pids = [parm_info(p) for p in vsp.GetXSecParmIDs(xid)]
            m_map = {p["name"]: float(p["value"]) for p in pids if finite(p["value"])}
            entry: dict[str, Any] = {"surface": s_idx, "station": i, "shape": shape}
            for k in ("CamberInputFlag", "Camber", "CamberLoc", "ThickChord"):
                if k in m_map:
                    entry[k] = m_map[k]
            family = {k: m_map[k] for k in ("ThickChord", "IdealCl", "Series", "A") if k in m_map}
            if family:
                entry["parameters"] = family
            if shape == vsp.XS_CST_AIRFOIL:
                upper = [round(float(x), 6) for x in vsp.GetUpperCSTCoefs(xid)][:32]
                lower = [round(float(x), 6) for x in vsp.GetLowerCSTCoefs(xid)][:32]
                if len(upper) >= 2 and len(lower) >= 2 and all(finite(v) for v in upper + lower):
                    entry["cst_coefficients"] = {"upper": upper, "lower": lower}
            elif shape == vsp.XS_FOUR_SERIES and {"Camber", "CamberLoc", "ThickChord"} <= m_map.keys():
                c_dig = m_map["Camber"] * 100.0
                p_dig = m_map["CamberLoc"] * 10.0
                t_dig = m_map["ThickChord"] * 100.0
                c_i, p_i, t_i = round(c_dig), round(p_dig), round(t_dig)
                if (
                    abs(c_dig - c_i) <= 1e-7
                    and (c_i == 0 or abs(p_dig - p_i) <= 1e-7)
                    and abs(t_dig - t_i) <= 1e-7
                    and 0 <= c_i <= 9
                    and (c_i == 0 or 1 <= p_i <= 9)
                    and 1 <= t_i <= 99
                ):
                    entry["naca4"] = f"{c_i}{0 if c_i == 0 else p_i}{t_i:02d}"
            out.append(entry)
    return out


def _semantic_summary(geom: dict[str, Any], catalogue: list[dict[str, Any]], geom_ids: set[str]) -> dict[str, Any]:
    gtype = geom["type"].upper()
    part = _part_summary(geom, catalogue)
    mass_props = {
        r["name"]: float(r["value"])
        for r in catalogue
        if r["group"] == "Mass_Props" and r["name"] in _MASS_KEYS and finite(r["value"])
    }
    summary: dict[str, Any] = {
        "type": gtype,
        "dimensions": dict(part["dimensions"]),
        "mass_properties": mass_props,
    }
    if gtype == "WING":
        drivers: dict[str, dict[str, float]] = {}
        for r in catalogue:
            if r["active"] and re.fullmatch(r"XSec_[1-9]\d*", r["group"]) and r["name"] in _WING_DRIVER_KEYS and finite(r["value"]):
                drivers.setdefault(r["group"], {})[r["name"]] = float(r["value"])
        if drivers:
            summary["drivers"] = drivers
        airfoils = _extract_airfoil_summary(geom["id"], max_stations=32)
        if airfoils:
            summary["airfoils"] = airfoils
    elif gtype == "FUSELAGE":
        secs: list[dict[str, Any]] = []
        for s_idx, surf in enumerate(vsp.GetXSecSurfIDVec(geom["id"])):
            for i in range(vsp.GetNumXSec(surf)):
                if len(secs) >= 32:
                    break
                xid = vsp.GetXSec(surf, i)
                w = float(vsp.GetXSecWidth(xid))
                h = float(vsp.GetXSecHeight(xid))
                if finite(w) and finite(h) and w >= 0 and h >= 0:
                    secs.append({
                        "id": xid, "surface": s_idx, "station": i,
                        "shape": int(vsp.GetXSecShape(xid)),
                        "width": w, "height": h, "parameters": {},
                    })
        if secs:
            summary["sections"] = secs
    subs = []
    for sid in list(vsp.GetSubSurfIDVec(geom["id"]))[:32]:
        s_rows = [parm_info(p) for p in vsp.GetSubSurfParmIDs(sid)]
        s_range = {
            r["name"]: float(r["value"])
            for r in s_rows
            if r["name"] in _SUBSURF_RANGE_KEYS and finite(r["value"])
        }
        subs.append({
            "id": sid,
            "name": vsp.GetSubSurfName(geom["id"], sid),
            "type": int(vsp.GetSubSurfType(sid)),
            "range": s_range,
        })
    if subs:
        summary["subsurfaces"] = subs
    bb = _bbox(geom["id"])
    if bb:
        summary["bounds"] = [bb]
    sets = [s["name"] for s in _read_sets(geom_ids, True) if geom["id"] in s["geometry_ids"]][:64]
    if sets:
        summary["sets"] = sets
    return summary


def _vehicle_summary(geom_ids: set[str]) -> dict[str, Any]:
    named_sets = _read_sets(geom_ids, True)
    ctrl_groups = []
    for gid in list(vsp.GetControlSurfaceGroupIDVec())[:32]:
        gname = vsp.GetVSPAEROControlGroupNameByID(gid)
        c_rows = [parm_info(p) for p in vsp.FindContainerParmIDs(gid)]
        active = next((r["value"] for r in c_rows if r["name"] == "ActiveFlag" and finite(r["value"])), None)
        gains = {r["name"]: r["value"] for r in c_rows if re.fullmatch(r"Surf_.+_Gain", r["name"]) and finite(r["value"])}
        entry: dict[str, Any] = {"id": gid, "name": gname, "gains": gains}
        if active is not None:
            entry["ActiveFlag"] = active
        ctrl_groups.append(entry)
    cont = vspaero_settings_container()
    v_rows = [parm_info(p) for p in vsp.FindContainerParmIDs(cont)] if cont else []
    brief = {r["name"]: r["value"] for r in v_rows if r["group"] == "VSPAERO" and r["name"] in _VSPAERO_BRIEF_KEYS and finite(r["value"])}
    cfg = configuration_summary()
    return {
        "named_sets": named_sets, "control_groups": ctrl_groups, "vspaero_brief": brief,
        **({k: v for k, v in cfg.items() if v}),
        "mass_scope": "Stored PointMass across symmetric copies, assuming kg. Density and shell mass require comp_mass.",
        "truncated": False,
    }


def _read_links(offset: int, limit: int) -> dict[str, Any]:
    total = vsp.GetNumParmLinks()
    links = []
    for idx in range(offset, min(total, offset + limit)):
        lid = vsp.GetParmLinkID(idx)
        a_id = vsp.GetParmLinkAParm(lid)
        b_id = vsp.GetParmLinkBParm(lid)
        scale_pid = vsp.FindParm(lid, "Scale", "Link")
        off_pid = vsp.FindParm(lid, "Offset", "Link")
        scale = float(vsp.GetParmVal(scale_pid)) if (scale_pid and vsp.GetParmLinkScaleFlag(lid)) else 1.0
        off = float(vsp.GetParmVal(off_pid)) if (off_pid and vsp.GetParmLinkOffsetFlag(lid)) else 0.0
        links.append({"id": lid, "source": a_id, "target": b_id, "scale": scale, "offset": off})
    return {"total": total, "links": links, "next_offset": (offset + limit) if (offset + limit) < total else None}


def run_inspect(snapshot_sha: str, args: dict[str, Any]) -> dict[str, Any]:
    query = args.get("query") or {}
    offset = int(query.get("offset") or 0)
    limit = int(query.get("limit") or 20)
    include = list(query.get("include") or [])
    if "links" in include and not any((
        query.get("container_id"), query.get("container_name"),
        query.get("geometry_id"), query.get("geometry_ids"),
    )):
        links_payload = _read_links(offset, limit)
        if include == ["links"]:
            return {"snapshot_sha256": snapshot_sha, **links_payload}
    else:
        links_payload = None

    geoms = geom_tree()
    geom_ids = {g["id"] for g in geoms}
    def _page(items: list[Any]) -> list[Any]:
        return items[offset: offset + limit]
    def _next(total: int) -> int | None:
        return (offset + limit) if (offset + limit) < total else None

    sets = _read_sets(geom_ids, False) if "sets" in include else None
    analysis_settings = None
    if query.get("include_analysis_settings"):
        cont = vspaero_settings_container()
        analysis_settings = [parm_info(vsp.FindParm(cont, k, "VSPAERO")) for k in _SWEEP_KEYS if cont and vsp.FindParm(cont, k, "VSPAERO")]

    if query.get("container_id") or query.get("container_name"):
        if query.get("container_id") and query.get("container_name"):
            raise ValueError("Use one native container selector")
        cname_req = query.get("container_name")
        if query.get("container_id"):
            cid = query["container_id"]
        elif cname_req == "VSPAEROSettings":
            cid = vspaero_settings_container()
        else:
            c_matches = list(vsp.FindContainersWithName(str(cname_req or "")))
            if len(c_matches) > 1:
                raise ValueError(f"Container name {cname_req!r} is ambiguous ({len(c_matches)} containers)")
            cid = c_matches[0] if c_matches else ""
        if not cid:
            raise ValueError("Unknown native container")
        c_parms = [parm_info(p) for p in vsp.FindContainerParmIDs(cid)]
        pnames = [n.lower() for n in (query.get("parameter_names") or [])]
        pquery = query.get("parameter_query")
        if pnames and pquery:
            exact = [p for p in c_parms if p["name"].lower() in pnames]
            exact_ids = {p["id"] for p in exact}
            rows = exact + [p for p in c_parms if p["id"] not in exact_ids and _matches_query(p, pquery)]
        else:
            rows = [p for p in c_parms if (not pnames or p["name"].lower() in pnames) and _matches_query(p, pquery)]
        cname = query.get("container_name") if query.get("container_name") == "VSPAEROSettings" else vsp.GetContainerName(cid)
        return {
            "snapshot_sha256": snapshot_sha, "container_id": cid, "container_name": cname,
            "parameters": _page(rows), **({"analysis_settings": analysis_settings} if analysis_settings is not None else {}),
            **({"sets": sets} if sets is not None else {}), "total": len(rows), "next_offset": _next(len(rows)),
        }

    if query.get("geometry_ids"):
        parts = []
        for gid in list(query["geometry_ids"])[:12]:
            geom = next((g for g in geoms if g["id"] == gid), None)
            if not geom:
                continue
            rows = [parm_info(p) for p in vsp.GetGeomParmIDs(gid)]
            usable = [p for p in rows if p["active"] and p["value"] is not None and _DRIVER_RE.search(p["name"]) and not _is_wing_source_parm(geom["type"], p)]
            g_entry = {**geom, "summary": _part_summary(geom, rows)}
            bb = _bbox(gid)
            parts.append({
                "geometry": g_entry, "surfaces": _get_surfaces(gid),
                **({"drivers": usable[:10]} if usable else {}),
                **({"bbox": bb} if bb else {"bbox_missing": True}),
            })
        return {
            "snapshot_sha256": snapshot_sha, "parts": parts,
            "geometries": [p["geometry"] for p in parts],
            "vehicle_summary": _vehicle_summary(geom_ids),
            **({"sets": sets} if sets is not None else {}), "total": len(parts), "next_offset": None,
        }

    if not query.get("geometry_id"):
        req_names = [n.strip().lower() for n in (query.get("parameter_names") or []) if n.strip()]
        boxes: dict[str, dict[str, list[float]]] = {}
        out_geoms = []
        paged = _page(geoms)
        for g in paged:
            bb = _bbox(g["id"])
            if bb:
                boxes[g["id"]] = bb
        # Fetch off-page parent bboxes so detached checks work consistently across pagination boundaries.
        for g in paged:
            par_id = g.get("parent")
            if par_id and par_id not in boxes and par_id in geom_ids:
                pbb = _bbox(par_id)
                if pbb:
                    boxes[par_id] = pbb
        for g in paged:
            rows = [parm_info(p) for p in vsp.GetGeomParmIDs(g["id"])]
            usable = [p for p in rows if p["active"] and p["value"] is not None and _DRIVER_RE.search(p["name"]) and not _is_wing_source_parm(g["type"], p)]
            selected = usable[:10]
            if req_names:
                exact = [p for n in req_names for p in rows if p["name"].lower() == n][:64]
                seen_ids = {p["id"] for p in exact}
                selected = (exact + [p for p in selected if p["id"] not in seen_ids])[:64]
            detached = False
            if g.get("parent") and g["id"] in boxes and g["parent"] in boxes:
                own, par = boxes[g["id"]], boxes[g["parent"]]
                if not all(own["min"][a] <= par["max"][a] and own["max"][a] >= par["min"][a] for a in range(3)):
                    detached = True
            out_geoms.append({
                **g, **({"drivers": selected} if selected else {}),
                **({"detached": True} if detached else {}), "summary": _part_summary(g, rows),
            })
        return {
            "snapshot_sha256": snapshot_sha, "geometries": out_geoms,
            "vehicle_summary": _vehicle_summary(geom_ids),
            **({"analysis_settings": analysis_settings} if analysis_settings is not None else {}),
            **({"sets": sets} if sets is not None else {}),
            **({"links": links_payload["links"], "links_total": links_payload["total"]} if links_payload is not None else {}),
            "total": len(geoms), "next_offset": _next(len(geoms)),
        }

    geom = next((g for g in geoms if g["id"] == query["geometry_id"]), None)
    if not geom:
        raise ValueError("Geometry does not exist in the frozen candidate")
    surfaces = _get_surfaces(geom["id"])
    station = query.get("section")
    section_id = None
    if station:
        si, xi = int(station["surface_index"]), int(station["section_index"])
        if si >= len(surfaces) or xi >= len(surfaces[si]["xsecs"]):
            raise ValueError("Cross-section does not exist at those native indices")
        section_id = surfaces[si]["xsecs"][xi]
    pids = list(vsp.GetXSecParmIDs(section_id) if section_id else vsp.GetGeomParmIDs(geom["id"]))
    catalogue = [parm_info(p) for p in pids]
    explicit_sec = bool(station)
    def _visible(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        return items if explicit_sec else [p for p in items if not _is_wing_source_parm(geom["type"], p)]

    ambiguous: list[str] = []
    unmatched: list[str] = []
    if query.get("parameter_names"):
        req = list(dict.fromkeys(n.strip() for n in query["parameter_names"] if n.strip()))
        by_name: dict[str, list[dict[str, Any]]] = {}
        for p in catalogue:
            by_name.setdefault(p["name"].lower(), []).append(p)
        matching = [p for n in req for p in by_name.get(n.lower(), [])[:8]]
        vis_exact = _visible(matching)
        counts: dict[str, int] = {}
        for p in vis_exact:
            counts[p["name"].lower()] = counts.get(p["name"].lower(), 0) + 1
        exact_ids = {p["id"] for p in vis_exact}
        extra = _rank(geom["type"], _visible([p for p in catalogue if p["id"] not in exact_ids and _matches_query(p, query.get("parameter_query"))])) if query.get("parameter_query") else []
        chosen = vis_exact + extra
        ambiguous = [n for n in req if counts.get(n.lower(), 0) > 1]
        unmatched = [n for n in req if not counts.get(n.lower())]
    elif query.get("parameter_query"):
        chosen = _rank(geom["type"], _visible([p for p in catalogue if _matches_query(p, query["parameter_query"])]))
    else:
        inputs = [p for p in catalogue if p["active"] and p["value"] is not None and _DRIVER_RE.search(p["name"]) and not _is_wing_source_parm(geom["type"], p)]
        input_ids = {p["id"] for p in inputs}
        chosen = inputs + _visible([p for p in catalogue if p["id"] not in input_ids])

    fleet = []
    for item in geoms[:24]:
        t_rows = [parm_info(p) for p in vsp.GetGeomParmIDs(item["id"])]
        tots = {r["name"]: r["value"] for r in t_rows if r["value"] is not None and r["name"] in _HEADLINE_TOTALS}
        fleet.append({"id": item["id"], "name": item["name"], "type": item["type"],
                      "origin": item["origin"], **({"totals": tots} if tots else {})})
    out: dict[str, Any] = {
        "snapshot_sha256": snapshot_sha, "geometry": geom, "surfaces": surfaces,
        "semantic_summary": _semantic_summary(geom, catalogue, geom_ids),
        **({"section_id": section_id} if section_id is not None else {}),
        "parameters": _page(chosen), "fleet": fleet,
        **({"analysis_settings": analysis_settings} if analysis_settings is not None else {}),
        **({"sets": sets} if sets is not None else {}),
        **({"ambiguous_parameter_names": ambiguous} if ambiguous else {}),
        **({"unmatched_parameter_names": unmatched} if unmatched else {}),
        "total": len(chosen), "next_offset": _next(len(chosen)),
    }
    if "bbox" in include:
        bb = _bbox(geom["id"])
        if bb:
            out["bbox"] = bb
    if "children" in include:
        out["children"] = list(vsp.GetGeomChildren(geom["id"]))
    if "summary" in include:
        out["vehicle_summary"] = _vehicle_summary(geom_ids)
    return out
