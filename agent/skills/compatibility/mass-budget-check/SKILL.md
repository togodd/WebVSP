---
name: mass-budget-check
description: 质量预算闭合校核。给定 MTOW、空重、能源（电池/燃油）、载荷与航电，检查重量表是否闭合、余量多少、能源质量占比是否落在该量级无人机的常见区间。
version: 1.1.0
---

# 质量预算闭合校核

用途：判断一份重量表是否自洽，以及能源占比是否可疑。**不要**用没给出的数据凑数：缺项就写“缺”。

## 方法

1. 已计入质量 `Σ = 空重 + 能源 + 载荷 + 航电`；
2. 闭合误差 `Δ = MTOW − Σ`；`|Δ|/MTOW ≤ 2%` 视为闭合；
3. 能源占比 `= 能源/MTOW`；小型电动无人机常见 **15%–40%**，低于 10% 续航多半不够，高于 45% 结构余量不足；
4. 余量 `spare = Δ`，即还没分配掉的质量。

## 一次算完（粘进 calculate 或 python_run）

```python
mtow, empty, energy, payload, avionics = 10.0, 3.8, 1.44, 1.0, 0.5
accounted = empty + energy + payload + avionics
delta = mtow - accounted
print(dict(accounted_kg=round(accounted,3), closure_error_kg=round(delta,3),
           closure_fraction=round(delta/mtow,4), closure_ok=abs(delta/mtow) <= 0.02,
           energy_fraction=round(energy/mtow,3), spare_kg=round(delta,3)))
```

判定：`closure_ok` 为假 → 重量表不完整；`energy_fraction` 越界 → 在结论里点明，并说明它可能带来什么后果（续航不足 / 结构余量小）。

质量预算与几何必须互相印证：MTOW / 翼面积就是 `W/S`，与 `wing-sizing-check` 用同一组数。
