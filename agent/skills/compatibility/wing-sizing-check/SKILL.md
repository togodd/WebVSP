---
name: wing-sizing-check
description: 机翼几何与翼载校核。给定起飞重量、翼面积、翼展与巡航速度，算出展弦比、翼载、所需 CL、失速速度与失速裕度，并判断几何是否够用。用 calculate 或 python_run 执行文中的公式。
version: 1.1.0
---

# 机翼尺寸与翼载校核

用途：拿到重量和几何后，先判断“这块翼面够不够大、失速速度能不能接受”，再谈气动细节。

## 公式（单位：N、m、m/s）

| 量 | 关系 | 说明 |
|---|---|---|
| 重量 | `W = m·g`，g=9.80665 | 用 kg 换算成 N |
| 翼载 | `W/S` | 同时给 N/m² 与 kg/m² |
| 展弦比 | `AR = b²/S` | 低 AR 会抬高诱导阻力 |
| 巡航所需 CL | `CL = 2W/(ρ·V²·S)`，ρ=1.225 | 海平面标准密度 |
| 失速速度 | `V_s = sqrt(2W/(ρ·S·CLmax))`，CLmax 默认 1.2 | 可覆盖 |
| 失速裕度 | `V_cruise / V_s` | 低于 1.3 抗扰性差 |

## 判据

- 失速速度 > 18 m/s → 起降风险；
- `AR < 5` → 诱导阻力偏大，长航时不推荐；
- 失速裕度 < 1.3 → 抗扰性差；
- 巡航 `CL > 0.8·CLmax` → 没有失速余量。

结论只分 `pass` / `review`，并逐条列出触发项；不要把 `review` 说成“可以飞”。

## 一次算完（粘进 calculate 或 python_run）

```python
m, S, b, V_kmh, cl_max = 10.0, 1.4, 3.74, 50.0, 1.2
g, rho = 9.80665, 1.225
W = m*g
V = V_kmh/3.6
AR = b*b/S
W_S = W/S
cl = 2*W/(rho*V*V*S)
Vs = (2*W/(rho*S*cl_max))**0.5
margin = V/Vs
print(dict(W_N=round(W,1), wing_loading_N_m2=round(W_S,1), wing_loading_kg_m2=round(W_S/g,2),
           AR=round(AR,2), CL_cruise=round(cl,3), V_stall=round(Vs,2), margin=round(margin,2)))
```

把结果与 `design_candidate_inspect` 回读的 `TotalArea`/`TotalSpan` 对照：几何值与公式输入必须是同一组数。
