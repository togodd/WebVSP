"""Combine attributable native measurements at a common frozen flight point."""
from math import cos, radians
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.agent3.convergence import convergence_grade, standard_convergence

from .measurements import (
    finite,
    mass,
    match,
    result_fields,
    scalar,
    static_margin,
    sweep,
)

METHOD = "native-buildup/1"
KINDS = ("comp_mass", "parasite_drag", "vspaero_sweep", "vspaero_stability", "wave_drag")


class BuildupInput(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    version: int | None = Field(default=None, ge=0)
    snapshot_ref: str | None = Field(
        default=None,
        min_length=1,
        max_length=100,
        description="Optional snapshot_ref to auto-bind baseline and auto-match latest native physics evidence.",
    )
    evidence: dict[str, str] | None = Field(default=None, min_length=1, max_length=5)
    alpha_deg: float | None = None
    required_cl: float | None = None
    cd_wave: float | None = Field(default=None, ge=0.0, le=2.0)
    include_dynamics: bool = True
    dynamics: dict[str, Any] | None = None
    include_loads_weight: bool = False
    loads: dict[str, Any] | None = None

    @model_validator(mode="after")
    def known(self):
        if self.evidence is not None and (set(self.evidence) - set(KINDS)):
            raise ValueError("Evidence keys must be comp_mass, parasite_drag, vspaero_sweep, vspaero_stability or wave_drag")
        if (self.alpha_deg is None) == (self.required_cl is None):
            raise ValueError("Specify exactly one aerodynamic target")
        return self


def _transonic_cd_wave_from_airfoil(mach: float, airfoil_studies: list[dict[str, Any]] | None) -> tuple[float | None, str | None]:
    """Estimate transonic wave drag via Lock's 4th-power law from recorded NeuralFoil/Korn airfoil study."""
    for study in reversed(airfoil_studies or []):
        if not isinstance(study, dict):
            continue
        sm = study.get("summary") or {}
        cond = study.get("condition") or {}
        m_dd_2d = sm.get("mach_dd")
        if not finite(m_dd_2d) or float(m_dd_2d) <= 0.0:
            continue
        raw_sweep = (
            cond.get("sweep_c4_deg")
            if finite(cond.get("sweep_c4_deg"))
            else (study.get("sweep_c4_deg") if finite(study.get("sweep_c4_deg")) else sm.get("sweep_c4_deg"))
        )
        sweep_deg = float(raw_sweep) if finite(raw_sweep) else 0.0
        cos_l = max(0.35, cos(radians(sweep_deg)))
        # Swept wing drag-divergence Mach scales ~ 1/cos(Lambda)^0.5 (Raymer/Korn simple sweep correction)
        m_dd_3d = float(sm["mach_dd_3d"]) if finite(sm.get("mach_dd_3d")) else float(m_dd_2d) / (cos_l ** 0.5)
        m_crit_3d = m_dd_3d - 0.108
        cd_w = 20.0 * max(0.0, mach - m_crit_3d) ** 4
        return round(float(cd_w), 6), f"airfoil_2d_lock_transonic({study.get('airfoil', 'study')}, sweep={sweep_deg:.1f}deg, Mdd3D={m_dd_3d:.3f})"
    return None, None


def build(
    snapshot_sha256,
    length_unit,
    records,
    sources,
    request,
    loaded,
    valid_cgs=None,
    airfoil_studies=None,
    mission=None,
):
    gaps = {}
    summary = {"method_version": METHOD, "snapshot_sha256": snapshot_sha256,
               "length_unit": length_unit, "sources": sources, "gaps": gaps,
               "status": "unverified", "reason": None,
               "mass": None, "drag": {}, "stability": None}
    measured = mass(records.get("comp_mass", {}))
    if not measured or measured["length_unit"] != length_unit:
        gaps["comp_mass"] = "Use stored or explicit-density MassProp with the declared model length unit."
    else:
        summary["mass"] = measured
    if "vspaero_sweep" not in records:
        gaps["vspaero_sweep"] = "Supply a converged steady sweep at the requested point."
        summary["reason"] = "Missing converged steady sweep"
        return summary
    if not records["vspaero_sweep"].get("solver_build"):
        raise ValueError("Use a native sweep with recorded solver build provenance")
    reference, case, flow = sweep(records["vspaero_sweep"], request.alpha_deg, request.required_cl)
    if measured:
        candidates = [measured["cg"], *(valid_cgs or [])]
        if not any(all(match(value, reference[key]) for key, value in zip(("xcg", "ycg", "zcg"), cg, strict=False)) for cg in candidates):
            sweep_cg = [reference.get("xcg"), reference.get("ycg"), reference.get("zcg")]
            cg0 = measured["cg"]
            raise ValueError(
                f"Sweep moment center {sweep_cg} differs from the native MassProp baseline or declared load cases {candidates} "
                f"(all 3 axes Xcg, Ycg, Zcg must match within 1e-4). Fix in 1 call WITHOUT editing geometry or re-running comp_mass: "
                f"re-run vsp_analyze(analyses=['vspaero_sweep', 'vspaero_stability']) on the SAME snapshot_ref with "
                f"options.settings Xcg={cg0[0]:.6f}, Ycg={cg0[1]:.6f}, Zcg={cg0[2]:.6f} (and reuse the existing comp_mass & parasite_drag evidence)."
            )
    flow = dict(flow)
    lu_norm = str(length_unit or "m").strip().lower()
    if lu_norm == "m":
        flow.setdefault("vinf_unit", "m/s")
        flow.setdefault("rho_unit", "kg/m**3")
    elif lu_norm == "ft":
        flow.setdefault("vinf_unit", "ft/s")
        flow.setdefault("rho_unit", "slug/ft**3")
    summary.update(reference=reference, condition=flow, log10_max_residual=case["log10_max_residual"],
                   convergence_grade=convergence_grade(case["log10_max_residual"]),
                   standard_converged=standard_convergence(case["log10_max_residual"]),
                   lift=case["cl"], pitching_moment=case.get("cmy"))
    loads = (records["vspaero_sweep"].get("data") or {}).get("spanwise_loads") or []
    matched_load = next(
        (entry for entry in loads if isinstance(entry, dict) and match(entry.get("alpha_deg"), flow["alpha_deg"])),
        None,
    )
    if matched_load and isinstance(matched_load.get("surfaces"), list):
        summary["spanwise"] = matched_load["surfaces"]
        lfields = matched_load.get("fields") or {}
        ys, cls = lfields.get("Yavg") or [], lfields.get("cl") or []
        sheets = lfields.get("VortexSheet") or []
        chords = lfields.get("Chord") or []
        clcc = lfields.get("cl*c/cref") or []
        bref = float(reference.get("bref") or 0.0)
        cref = float(reference.get("cref") or 0.0)
        if ys and cls and len(ys) == len(cls):
            primary_sheet = matched_load["surfaces"][0].get("vortex_sheet") if matched_load["surfaces"] else None
            idxs = [
                i for i in range(len(ys))
                if finite(ys[i]) and finite(cls[i])
                and (primary_sheet is None or (i < len(sheets) and sheets[i] == primary_sheet))
            ]
            idxs.sort(key=lambda i: float(ys[i]))
            if len(idxs) > 48:
                step = max(1, len(idxs) // 48)
                idxs = idxs[::step]
            half_b = bref / 2.0 if bref > 0 else max((abs(float(ys[i])) for i in idxs), default=1.0)
            summary["spanwise_profile"] = [
                {
                    "y": round(float(ys[i]), 5),
                    "eta": round(float(ys[i]) / max(half_b, 1e-6), 5),
                    "cl": round(float(cls[i]), 5),
                    "cl_c_cref": round(
                        float(clcc[i]) if i < len(clcc) and finite(clcc[i])
                        else (float(cls[i]) * float(chords[i]) / cref if (i < len(chords) and cref > 0) else float(cls[i])),
                        5,
                    ),
                }
                for i in idxs
            ]
    drag = summary["drag"]
    if finite(case.get("cdi")) and case["cdi"] >= 0:
        drag["induced"] = case["cdi"]
    else:
        gaps["induced_drag"] = "Use a receipt with the native CDi column."
    if not finite(flow["vinf"]) or not finite(flow["rho"]) or flow["vinf"] <= 0 or flow["rho"] <= 0:
        gaps["freestream"] = "Supply verified positive airspeed and density."
    if "parasite_drag" in records:
        parasite = records["parasite_drag"]
        fields = result_fields(parasite, "Parasite_Drag")
        inputs = parasite.get("effective_inputs") or {}
        pd_lu = scalar(inputs.get("LengthUnit"))
        pd_vu = scalar(inputs.get("VelocityUnit"))
        if lu_norm not in {"m", "ft"} or (pd_lu, pd_vu) not in {(2, 1), (4, 0)}:
            raise ValueError(
                f"ParasiteDrag buildup requires consistent SI (m, LengthUnit=2, VelocityUnit=1) or "
                f"Imperial (ft, LengthUnit=4, VelocityUnit=0) length and speed units "
                f"(got length_unit={length_unit!r}, LengthUnit={pd_lu!r}, VelocityUnit={pd_vu!r})."
            )
        ft_to_m = 0.3048
        slug_ft3_to_kg_m3 = 14.5939029372 / (ft_to_m ** 3)
        pd_l_scale = ft_to_m if pd_lu == 4 else 1.0
        pd_v_scale = ft_to_m if pd_vu == 0 else 1.0
        pd_rho_scale = slug_ft3_to_kg_m3 if pd_lu == 4 else 1.0
        sw_l_scale = ft_to_m if lu_norm == "ft" else 1.0
        sw_v_scale = ft_to_m if lu_norm == "ft" else 1.0
        sw_rho_scale = slug_ft3_to_kg_m3 if lu_norm == "ft" else 1.0

        def _scale(val: Any, factor: float) -> float | None:
            return float(val) * factor if finite(val) else None

        diffs = []
        for obs, label, value, tol in (
            (_scale(fields.get("FC_Sref"), pd_l_scale * pd_l_scale), "sref", _scale(reference["sref"], sw_l_scale * sw_l_scale), 1e-4),
            (_scale(fields.get("FC_Vinf"), pd_v_scale), "vinf", _scale(flow["vinf"], sw_v_scale), 1e-3),
            (fields.get("FC_Mach"), "mach", flow["mach"], 1.5e-2),
            (_scale(fields.get("FC_Rho"), pd_rho_scale), "rho", _scale(flow["rho"], sw_rho_scale), 1.5e-2),
        ):
            if not (finite(obs) and finite(value) and abs(obs - value) <= max(tol * max(abs(obs), abs(value)), 1e-6)):
                diffs.append(f"{label} (parasite={obs!r} vs sweep={value!r})")
        re_expected = (fields["Re_L"] / pd_l_scale) * (reference["cref"] * sw_l_scale) if finite(fields.get("Re_L")) else None
        if not (finite(re_expected) and finite(flow["reynolds"]) and abs(re_expected - flow["reynolds"]) <= max(2e-2 * max(abs(re_expected), abs(flow["reynolds"])), 1e-6)):
            diffs.append(f"reynolds (parasite Re_L*cref={re_expected!r} vs sweep={flow['reynolds']!r})")
        if diffs:
            raise ValueError(
                "ParasiteDrag reference area, Mach, Reynolds, airspeed or density differs: "
                f"{'; '.join(diffs)}. Re-run vsp_analyze(vspaero_sweep) with options.settings "
                '{"Sref":..., "Vinf":..., "Rho":..., "MachStart":<parasite Mach>, "ReCref":<parasite Re_L*cref>}.'
            )
        cd0 = fields.get("Total_CD_Total")
        if not finite(cd0) or cd0 < 0:
            raise ValueError("ParasiteDrag did not return a finite CD0")
        drag["parasite"] = cd0
    else:
        gaps["parasite_drag"] = "Supply matching ParasiteDrag CD0."
    if "wave_drag" in records:
        wave = records["wave_drag"]
        fields = result_fields(wave, "WaveDrag")
        sref = scalar((wave.get("effective_inputs") or {}).get("NativeReferenceArea"))
        wave_mach = fields.get("Mach")
        if flow["mach"] <= 1 or not match(wave_mach, flow["mach"]):
            raise ValueError(
                f"OpenVSP WaveDrag is Eminton-Lord supersonic-only (M > 1.0) and requires matching Mach "
                f"(got wave_drag Mach={wave_mach!r} vs sweep Mach={flow['mach']!r}). "
                + (
                    "For transonic Mach in [0.7, 1.0], omit wave_drag from evidence and pass cd_wave on al.buildup(...) or run al.airfoil(...) first."
                    if flow["mach"] <= 1.0
                    else f"Re-run vsp_analyze(wave_drag) with inputs.Mach={{'type':'double','values':[{flow['mach']:.6f}]}}."
                )
            )
        value = fields.get("CDWave")
        if not finite(value) or value < 0:
            raise ValueError("WaveDrag did not return a finite coefficient")
        if not finite(sref) or sref <= 0:
            raise ValueError("WaveDrag did not return a positive NativeReferenceArea")
        # Eminton-Lord wave drag area (D_w / q = CDWave * Sref_wave) is area-invariant;
        # rescale analytically when OpenVSP WaveDragSettings.Sref (default 100) differs from sweep Sref.
        if not match(sref, reference["sref"]):
            rescaled = value * (sref / reference["sref"])
            drag["wave"] = rescaled
            summary["wave_drag_sref_rescaled"] = {
                "native_sref": sref,
                "target_sref": reference["sref"],
                "raw_cd_wave": value,
                "rescaled_cd_wave": rescaled,
            }
        else:
            drag["wave"] = value
        summary["wave_drag_source"] = "native_openvsp_wavedrag"
    elif 0.7 <= flow["mach"] <= 1.0:
        req_cd_w = getattr(request, "cd_wave", None)
        mission_cd_w = (mission or {}).get("cd_wave") if isinstance(mission, dict) else None
        if finite(req_cd_w) and float(req_cd_w) >= 0.0:
            drag["wave"] = float(req_cd_w)
            summary["wave_drag_source"] = "buildup_cd_wave"
            summary["wave_applicability"] = (
                f"Transonic buildup (Mach={flow['mach']:.3f}) closed with declared buildup cd_wave "
                "(OpenVSP Eminton-Lord WaveDrag applies only to supersonic M > 1.0)."
            )
        elif finite(mission_cd_w) and float(mission_cd_w) >= 0.0:
            drag["wave"] = float(mission_cd_w)
            summary["wave_drag_source"] = "mission_cd_wave"
            summary["wave_applicability"] = (
                f"Transonic buildup (Mach={flow['mach']:.3f}) closed with mission.cd_wave "
                "(OpenVSP Eminton-Lord WaveDrag applies only to supersonic M > 1.0)."
            )
        else:
            est_w, est_src = _transonic_cd_wave_from_airfoil(flow["mach"], airfoil_studies)
            if est_w is not None:
                drag["wave"] = est_w
                summary["wave_drag_source"] = est_src
                summary["wave_applicability"] = (
                    f"Transonic buildup (Mach={flow['mach']:.3f}) closed via {est_src} "
                    "(OpenVSP Eminton-Lord WaveDrag applies only to supersonic M > 1.0)."
                )
            else:
                gaps["wave_drag"] = (
                    f"Transonic Mach={flow['mach']:.3f} in [0.7, 1.0] cannot use supersonic-only OpenVSP WaveDrag; "
                    "run al.airfoil(...) inside run_python(runtime='engineering') for NeuralFoil/Lock transonic wave drag or supply cd_wave."
                )
    elif flow["mach"] > 1.0:
        gaps["wave_drag"] = "Supersonic Mach > 1.0 requires matching native OpenVSP WaveDrag in evidence."
    else:
        summary["wave_applicability"] = "Low-subsonic buildup assumes no wave contribution (Mach < 0.7)"
    if {"induced", "parasite"} <= drag.keys() and "freestream" not in gaps:
        summary["drag"]["sub_total"] = drag["induced"] + drag["parasite"]
        if "wave_drag" not in gaps:
            drag["total"] = drag["sub_total"] + drag.get("wave", 0)
    if "vspaero_stability" in records:
        if records["vspaero_stability"].get("solver_build") != records["vspaero_sweep"].get("solver_build"):
            raise ValueError("Stability and sweep solver builds differ")
        summary["stability"] = static_margin(records["vspaero_stability"], reference, flow, loaded)
    else:
        gaps["vspaero_stability"] = "Supply a matching converged native 6-DOF stability point at the aft loaded CG."
    sweep_std = bool(summary.get("standard_converged", False))
    stab_std = (
        bool(summary["stability"].get("standard_converged", True))
        if isinstance(summary.get("stability"), dict)
        else True
    )
    if gaps:
        summary["status"] = "unverified"
        summary["reason"] = "; ".join(f"{k}: {v}" for k, v in gaps.items())
    elif not (sweep_std and stab_std):
        summary["status"] = "exploratory"
        summary["reason"] = (
            "VSPAERO solution reached only coarse convergence (log10(MaxResidual) > -2.0); "
            "re-run with higher WakeNumIter before treating results as verified."
        )
    else:
        summary["status"] = "pass"
        summary["reason"] = None
    from app.engineering.fidelity import fidelity_card
    summary["fidelity"] = fidelity_card("buildup_vspaero")
    return summary
