"""VSPAERO 扫描审计：收敛、参考面积、CL 覆盖。"""
import json


def audit(data):
    cases = data.get("cases") or []
    reference = data.get("reference") or {}
    required_cl = data.get("required_cl")
    findings = []

    if not cases:
        return {"verdict": "unusable", "converged": 0, "total": 0,
                "cl_range": None, "required_cl": required_cl,
                "findings": ["扫描没有任何工况"]}

    converged = sum(1 for case in cases if case.get("converged"))
    if converged < len(cases):
        findings.append(f"{len(cases) - converged} 个工况未收敛")

    sref = reference.get("sref")
    if not sref or sref <= 0:
        findings.append("没有记录参考面积，升力系数不可比")

    cls = [float(case["cl"]) for case in cases if case.get("cl") is not None]
    cl_range = (min(cls), max(cls)) if cls else None
    if required_cl is not None:
        if cl_range is None:
            findings.append("没有 CL 数据，无法判断覆盖")
        elif not (cl_range[0] <= required_cl <= cl_range[1]):
            findings.append(
                f"巡航所需 CL {required_cl} 不在扫描范围 "
                f"{cl_range[0]:.2f}–{cl_range[1]:.2f} 内，属于外推")

    if cl_range and cl_range[1] < 1.0:
        findings.append(f"最大 CL 仅 {cl_range[1]:.2f}，攻角范围可能不足")

    cds = [float(case["cd"]) for case in cases if case.get("cd") is not None]
    invalid_drag = bool(cds) and max(cds) <= 0
    if invalid_drag:
        findings.append("所有工况阻力系数为 0，数据无效")

    blocking = (invalid_drag
                or "没有记录参考面积" in " ".join(findings)
                or "没有 CL 数据" in " ".join(findings))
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
