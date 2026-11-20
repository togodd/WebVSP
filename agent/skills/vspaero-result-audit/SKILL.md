---
name: vspaero-result-audit
description: 审计一次 VSPAERO 扫描结果。检查每个工况是否收敛、参考面积是否记录、扫描 CL 是否覆盖巡航所需 CL，给出 usable / needs_resweep / unusable 结论。用于在引用升阻比之前判断数据是否可信。
version: 1.0
allowed-tools: python.run
---
# VSPAERO 结果审计

用途：在说“L/D 是多少”之前，先判断这份扫描能不能用。

## 审计项

1. 每个工况的 `converged` 是否为真；有未收敛工况时不能判为可用。
2. `reference.sref` 存在且大于 0；缺失时升力系数不可比。
3. 扫描 CL 范围是否包住巡航所需 CL；不在范围内只能算外推。
4. 最大 CL 是否明显低于 1.0，说明攻角范围不足。
5. 阻力系数是否全为 0（无效数据）。

## 输入

```json
{"cases": [{"alpha": 2, "cl": 0.4, "cd": 0.03, "converged": true}],
 "reference": {"sref": 1.4}, "required_cl": 0.42}
```

## 输出

```json
{"verdict": "usable|needs_resweep|unusable", "converged": 1, "total": 1,
 "cl_range": [0.4, 0.4], "required_cl": 0.42, "findings": []}
```

## 判据

- 全收敛 + 有 sref + 覆盖 required_cl → `usable`
- 数据可解释但需补扫 → `needs_resweep`
- 无工况 / 无阻力数据 / 无 sref → `unusable`
