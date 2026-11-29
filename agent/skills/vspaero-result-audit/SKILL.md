---
name: vspaero-result-audit
description: 审计一次 VSPAERO 扫描结果，判断能不能引用它的 L/D 与 CM。按 analysis_get_run 的真实字段检查收敛、参考量、CL 覆盖与脏数据（非正阻力、CL 异常），给出 verified / consistent / sampled / unverified / unusable，并标出它绑定的是候选还是实时模型。
version: 1.3.0
---

# VSPAERO 结果审计

用途：在说“L/D 是多少”之前，先判断这份扫描能不能用。数据不合格时，结论只能是趋势或需要重扫。

## 读哪些字段（`analysis_get_run` 的真实返回）

| 字段 | 含义 |
|---|---|
| `run_status` | `succeeded` 才可能可用；`failed` / `queued` / `running` 不能下结论 |
| `design_binding` | 这次运行属于哪个候选或实时模型：`candidate_ref`、`candidate_label`、`derived_from`、`live_model`、`snapshot_matches`；`snapshot_matches: false` 时立即停止比较 |
| `quality.grade` | `verified` / `consistent` / `sampled` / `unverified` / `unusable`，含义见下 |
| `metrics.reference_is_verified_effective_config` | 只有实际求解设置、几何输入和完整参考量都存在且自洽才为 `true` |
| `metrics.recorded_reference` | `sref`、`bref`、`cref`、`xcg`… 系数归一化基准 |
| `cases[]` | `alpha`、`cl`、`cd`、`ld`、`cmy`、`residual`、`recorded_converged`；不是旧的 `cl_by_alpha[]` |
| `metrics.recorded_converged_count` | 收敛点计数；`quality.all_cases_converged` 是三态，不一定是布尔 |

## 审计项（逐条给结论）

1. `run_status` 必须是 `succeeded`；否则 `unusable`，只报告失败状态。
2. 看 `design_binding`：`live_model: true` 表示实时模型运行，不是候选 A/B；未绑定候选时不要把它写成“候选基线”。`snapshot_matches` 必须为 true。
3. `metrics.reference_is_verified_effective_config` 必须为 true；否则最高只能是 `unverified`，
   不能把 `recorded_reference` 当成已验证的参考量。
4. `sref`、`bref`、`cref` 存在且 > 0；缺失则 CL 不可比。
5. 先看 `quality.physically_consistent`：升力随迎角单调、阻力为正、零升附近数值合理。
   自洽但残差偏大 = `consistent`，**可以**用于趋势、比较和初步选型，只要同时给出残差。
6. 再看 `quality.all_cases_converged`：全部过残差门槛才是 `verified`。
   残差单项超标不构成“不能报数”的理由，也不是加大迭代次数的充分理由——
   迭代次数无效时（例如 5→20 结果不变），问题通常在网格、参考量或几何，不在收敛。
7. CL 范围是否包住巡航所需 CL：`CL = 2W/(ρV²S)`。不在范围内只能算外推。
8. 脏数据检查：`cd ≤ 0`、`cl` 与攻角反向、`cl` 全程不变 → 直接 `unusable`，不要解释。
9. 参考量一致性：`sref` 与几何 `TotalArea` 对不上时，CL/CD 不可比，必须说明。

## 等级怎么读

- `verified`：来源、有效求解设置与参考量完整，物理筛查通过，且全部采样点收敛。
- `consistent`：物理筛查通过，但收敛不完整；报告数值和残差，不声称“已验证”。
- `sampled`：样本不足/无法判断趋势；只报告记录值，不外推。
- `unverified`：缺少有效配置、参考量或来源绑定；不能当成本次几何的验证结果。
- `unusable`：物理筛查失败；不报告性能数值。

## 一次算完（粘进 calculate 或 python_run）

```python
cases = [{"alpha": -4, "cl": -0.135, "cd": 0.0139},
         {"alpha": -2, "cl": -0.068, "cd": 0.0111},
         {"alpha": 0,  "cl": 0.0,    "cd": 0.0102},
         {"alpha": 2,  "cl": 0.068,  "cd": 0.0111},
         {"alpha": 4,  "cl": 0.135,  "cd": 0.0139}]
residuals = [-1.21, -1.36, -12.35, -1.36, -1.21]   # 来自 cases[].residual
sref = 1.625
required_cl = 0.25

ordered = sorted(cases, key=lambda c: c["alpha"])
monotonic = all(b["cl"] > a["cl"] for a, b in zip(ordered, ordered[1:]))
positive_drag = all(c["cd"] > 0 for c in cases)
cls = [c["cl"] for c in cases]
covered = min(cls) <= required_cl <= max(cls)
converged = sum(r <= -3 for r in residuals)
grade = ("unusable" if not (monotonic and positive_drag) or not sref
         else "verified" if converged == len(cases)
         else "consistent")  # 仅作本地复核；最终以 analysis_get_run.quality.grade 为准
print(dict(grade=grade, converged=converged, total=len(cases),
           monotonic=monotonic, positive_drag=positive_drag,
           cl_range=(min(cls), max(cls)), covered=covered,
           mean_residual=sum(residuals)/len(residuals)))
```

## 结论怎么写

- `verified` → 可直接引用；仍要写明参考量与工况、`design_binding`。
- `consistent` → **照常给出 CL/CD/L/D 与 Cma**，同时标注残差；可用于趋势、比较和初步选型，
  不可用于定型或认证级结论。
- `unusable` → 不给数值结论，列出触发项（负阻力、升力反向、没有 sref、参考量不符）。
- `unverified` 只能当历史数据引用，不能与本次几何绑定；缺有效配置时不要用 `evidence_verify` 的 `best_ld` 洗白。

`unusable` / `unverified` 需要一次新的、绑定候选且配置完整的运行；`consistent` 先检查几何与参考量是否有问题，再决定是否加密网格。
