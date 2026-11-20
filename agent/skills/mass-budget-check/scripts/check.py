"""质量预算闭合校核。"""
import json


ALIASES = {
    "mtow_kg": ("mtow_kg", "takeoff_mass_kg", "mass_kg", "mtow"),
    "empty_kg": ("empty_kg", "empty_mass_kg", "structure_kg"),
    "energy_kg": ("energy_kg", "battery_kg", "fuel_kg", "energy_storage_kg"),
    "payload_kg": ("payload_kg", "payload_mass_kg", "payload"),
    "avionics_kg": ("avionics_kg", "avionics_mass_kg", "systems_kg"),
}


def _pick(data, key, default=None):
    for name in ALIASES[key]:
        if name in data and data[name] is not None:
            return float(data[name])
    if default is not None:
        return default
    raise ValueError(f"缺少参数 {key}（可用别名：{', '.join(ALIASES[key])}）")


def check(mtow_kg, empty_kg, energy_kg, payload_kg=0.0, avionics_kg=0.0):
    if mtow_kg <= 0:
        raise ValueError("MTOW 必须为正")
    accounted = empty_kg + energy_kg + payload_kg + avionics_kg
    error = mtow_kg - accounted
    fraction = error / mtow_kg
    energy_fraction = energy_kg / mtow_kg
    findings = []
    if abs(fraction) > 0.02:
        findings.append(f"闭合误差 {error:+.2f} kg（{fraction * 100:+.1f}%）超过 ±2%")
    if energy_fraction < 0.10:
        findings.append(f"能源质量占比 {energy_fraction * 100:.1f}% 偏低，续航可能达不到")
    if energy_fraction > 0.45:
        findings.append(f"能源质量占比 {energy_fraction * 100:.1f}% 偏高，结构余量不足")
    if empty_kg <= 0:
        findings.append("空重为 0，重量表不完整")
    return {
        "accounted_kg": round(accounted, 3),
        "closure_error_kg": round(error, 3),
        "closure_fraction": round(fraction, 4),
        "closure_ok": abs(fraction) <= 0.02,
        "energy_fraction": round(energy_fraction, 4),
        "spare_kg": round(error, 3),
        "findings": findings,
        "verdict": "pass" if not findings else "review",
    }


def run(payload):
    data = json.loads(payload) if isinstance(payload, str) else dict(payload or {})
    return check(_pick(data, "mtow_kg"), _pick(data, "empty_kg"), _pick(data, "energy_kg"),
                 _pick(data, "payload_kg", 0.0), _pick(data, "avionics_kg", 0.0))


if __name__ == "__main__":
    import sys
    raw = sys.stdin.read() if len(sys.argv) < 2 else sys.argv[1]
    print(json.dumps(run(json.loads(raw or "{}")), ensure_ascii=False))
