---
name: mass-budget-check
description: 质量预算闭合校核。给定最大起飞重量、空重、电池/燃油、载荷与航电，检查质量是否闭合、剩余余量、以及电池质量占比是否落在该量级无人机的合理区间。
version: 1.0
allowed-tools: python.run
---
# 质量预算闭合校核

用途：判断一份重量表是否自洽，以及电池占比是否可疑。

## 方法

1. 闭合误差 = MTOW − (空重 + 能源 + 载荷 + 航电)；允许 ±2% 内视为闭合。
2. 能源质量占比 = 能源 / MTOW；电动小型无人机常见 15%–40%。
3. 余量 = MTOW × (1 − 空重占比 − 能源占比) − 载荷 − 航电。

## 输入

```json
{"mtow_kg": 10, "empty_kg": 3.8, "energy_kg": 1.44, "payload_kg": 1.0, "avionics_kg": 0.5}
```

## 输出

```json
{"closure_error_kg": 0.26, "closure_ok": true, "energy_fraction": 0.144,
 "spare_kg": 0.26, "findings": [], "verdict": "pass"}
```
