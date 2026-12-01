"""Audit a compact VSPAERO case set for convergence, references, and coverage."""
import json
import math


def finite(value):
    return type(value) in (int, float) and math.isfinite(value)


def _recorded_converged(case):
    return case.get("recorded_converged", case.get("converged")) is True


def audit(data):
    cases = data.get("cases") or []
    reference = data.get("reference") or (data.get("metrics") or {}).get("recorded_reference") or {}
    required_cl = data.get("required_cl")
    findings = []
    if not cases:
        return {"verdict": "unusable", "converged": 0, "total": 0,
                "cl_range": None, "required_cl": required_cl,
                "findings": ["The case set has no operating points."]}
    if not all(isinstance(case, dict) for case in cases):
        return {"verdict": "unusable", "converged": 0, "total": len(cases),
                "cl_range": None, "required_cl": required_cl,
                "findings": ["At least one case record is invalid."]}
    converged = sum(1 for case in cases if _recorded_converged(case))
    if converged < len(cases):
        findings.append(f"{len(cases) - converged} cases are not recorded as converged.")
    sref = reference.get("sref")
    valid_area = finite(sref) and sref > 0
    if not valid_area:
        findings.append("No positive reference area is recorded.")
    cls = [case["cl"] for case in cases if _recorded_converged(case) and finite(case.get("cl"))]
    complete_lift = all(finite(case.get("cl")) for case in cases)
    cl_range = (min(cls), max(cls)) if cls else None
    if not complete_lift:
        findings.append("At least one finite lift coefficient is missing.")
    if required_cl is not None:
        if not finite(required_cl):
            findings.append("The required lift coefficient is not finite.")
        elif cl_range is None:
            findings.append("No converged lift data is available for coverage.")
        elif not cl_range[0] <= required_cl <= cl_range[1]:
            findings.append("The required lift coefficient is outside the sampled range.")
    valid_drag = all(finite(case.get("cd")) and case["cd"] > 0 for case in cases)
    if not valid_drag:
        findings.append("At least one drag coefficient is missing or non-positive.")
    blocking = not valid_drag or not valid_area or not complete_lift
    verdict = "unusable" if blocking else ("usable" if not findings else "needs_resweep")
    return {
        "verdict": verdict,
        "converged": converged,
        "total": len(cases),
        "cl_range": [round(cl_range[0], 4), round(cl_range[1], 4)] if cl_range else None,
        "required_cl": required_cl,
        "findings": findings,
    }


def run(payload):
    data = json.loads(payload) if isinstance(payload, str) else dict(payload or {})
    return audit(data)


if __name__ == "__main__":
    import sys
    raw = sys.stdin.read() if len(sys.argv) < 2 else sys.argv[1]
    print(json.dumps(run(json.loads(raw or "{}")), ensure_ascii=False))
