"""VSPAERO 扫描审计：收敛、参考面积、CL 覆盖。"""
import json
import math


def finite(value):
    return type(value) in (int, float) and math.isfinite(value)


def _recorded_converged(case):
    """Accept analysis_get_run's field and the older plain `converged` spelling."""
    return case.get("recorded_converged", case.get("converged")) is True


def audit(data):
    cases = data.get("cases") or []
    reference = (data.get("reference")
                 or (data.get("metrics") or {}).get("recorded_reference") or {})
    required_cl = data.get("required_cl")
    findings = []

    if not cases:
        return {"verdict": "unusable", "converged": 0, "total": 0,
                "cl_range": None, "required_cl": required_cl,
                "findings": ["扫描没有任何工况"]}

    if not all(isinstance(case, dict) for case in cases):
        return {"verdict": "unusable", "converged": 0, "total": len(cases),
                "cl_range": None, "required_cl": required_cl, "findings": ["工况记录无效"]}
    converged = sum(1 for case in cases if _recorded_converged(case))
    if converged < len(cases):
        findings.append(f"{len(cases) - converged} 个工况未收敛")

    sref = reference.get("sref")
    valid_area = finite(sref) and sref > 0
    if not valid_area:
        findings.append("没有记录有效参考面积，升力系数不可比")

    cls = [case["cl"] for case in cases if _recorded_converged(case) and finite(case.get("cl"))]
    complete_lift = all(finite(case.get("cl")) for case in cases)
    cl_range = (min(cls), max(cls)) if cls else None
    if not complete_lift:
        findings.append("缺少有限 CL 数据，无法判断覆盖")
    if required_cl is not None:
        if not finite(required_cl):
            findings.append("巡航所需 CL 不是有效数字")
        elif cl_range is None:
            findings.append("没有收敛工况的 CL 数据，无法判断覆盖")
        elif not (cl_range[0] <= required_cl <= cl_range[1]):
            findings.append(
                f"巡航所需 CL {required_cl} 不在扫描范围 "
                f"{cl_range[0]:.2f}–{cl_range[1]:.2f} 内，属于外推")

    valid_drag = all(finite(case.get("cd")) and case["cd"] > 0 for case in cases)
    if not valid_drag:
        findings.append("有工况的 CD 缺失或非正，不能用于性能结论")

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
    payload = sys.stdin.read() if len(sys.argv) < 2 else sys.argv[1]
    print(json.dumps(run(json.loads(payload or "{}")), ensure_ascii=False))
