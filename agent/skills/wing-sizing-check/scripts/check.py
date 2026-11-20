"""机翼尺寸与翼载校核：只用标准库，可在 Pyodide 中运行。"""
import json
import math

RHO = 1.225
G = 9.80665


def check(mtow_kg, wing_area_m2, span_m, cruise_speed_kmh, cl_max=1.2):
    if mtow_kg <= 0 or wing_area_m2 <= 0 or span_m <= 0:
        raise ValueError("重量、面积、翼展必须为正")
    weight_n = mtow_kg * G
    speed = cruise_speed_kmh / 3.6
    aspect_ratio = span_m ** 2 / wing_area_m2
    wing_loading = weight_n / wing_area_m2
    cl_cruise = 2 * weight_n / (RHO * speed ** 2 * wing_area_m2)
    stall_speed = math.sqrt(2 * weight_n / (RHO * wing_area_m2 * cl_max))
    margin = speed / stall_speed if stall_speed else 0.0

    findings = []
    if stall_speed > 18:
        findings.append(f"失速速度 {stall_speed:.1f} m/s 高于 18 m/s，起降风险")
    if aspect_ratio < 5:
        findings.append(f"展弦比 {aspect_ratio:.1f} 偏低，诱导阻力大")
    if margin < 1.3:
        findings.append(f"失速裕度 {margin:.2f} 低于 1.3，抗扰性差")
    if cl_cruise > 0.8 * cl_max:
        findings.append(f"巡航 CL {cl_cruise:.2f} 已达 CLmax 的 80%，没有失速余量")

    return {
        "weight_n": round(weight_n, 2),
        "wing_loading_n_m2": round(wing_loading, 2),
        "wing_loading_kg_m2": round(weight_n / G / wing_area_m2, 3),
        "aspect_ratio": round(aspect_ratio, 3),
        "cl_required_cruise": round(cl_cruise, 4),
        "stall_speed_mps": round(stall_speed, 3),
        "stall_margin": round(margin, 3),
        "findings": findings,
        "verdict": "pass" if not findings else "review",
    }


ALIASES = {
    "mtow_kg": ("mtow_kg", "takeoff_mass_kg", "mass_kg", "mtow", "weight_kg"),
    "wing_area_m2": ("wing_area_m2", "area_m2", "wing_area", "sref"),
    "span_m": ("span_m", "wingspan_m", "span"),
    "cruise_speed_kmh": ("cruise_speed_kmh", "cruise_kmh", "speed_kmh", "cruise_speed"),
}


def _pick(data, key):
    for name in ALIASES[key]:
        if name in data and data[name] is not None:
            return float(data[name])
    raise ValueError(f"缺少参数 {key}（可用别名：{', '.join(ALIASES[key])}）")


def run(payload):
    data = json.loads(payload) if isinstance(payload, str) else dict(payload or {})
    return check(_pick(data, "mtow_kg"), _pick(data, "wing_area_m2"),
                 _pick(data, "span_m"), _pick(data, "cruise_speed_kmh"),
                 float(data.get("cl_max", 1.2)))


if __name__ == "__main__":
    import sys
    raw = sys.stdin.read() if len(sys.argv) < 2 else sys.argv[1]
    print(json.dumps(run(raw or "{}"), ensure_ascii=False))
