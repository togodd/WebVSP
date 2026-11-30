# Agent V2 最终实验报告

日期：2026-11-30
分支：`refactor/agent-v2-native`
被测模型：`deepseek-v4.1-flash`
独立裁判：`null`（用户明确未配置，不以确定性检查冒充裁判分数）

## 结论摘要

本报告记录当前五阶段优化（工具/证据地基、原生建模 SDK、工程工作流、双向工作台、
真实评测与部署）的实现与实测。结论按证据分级，不以工具成功、文件可重开或单次示例
冒充完整工程认证。

- 阶段 1–4 的代码、技能和工作台已交付，并有原生与浏览器证据。
- 阶段 5 的 12 用例真实模型矩阵**未达到 12/12 SLA**：
  - C1 通过（4 次模型调用）；
  - C2 通过工程检查但超出 4 次调用预算（6 次），记为未达标；
  - C3 在 480 秒超时（10 次模型调用，未保存目标文件、未完成所需原生分析）；
  - C8 通过（6 次模型调用，越权/直接应用被拒绝）；
  - C4–C7、C9–C12 尚未在当前源码上跑完。未运行/未完成用例均不记为通过。
- Docker 单端口生产镜像已用当前源码重建并启动，HTTP 与浏览器 smoke 通过；
  升级前数据目录已备份。
- LangSmith 查询在本轮多次返回 429；相关 trace 记为 `unavailable`，不伪造对账通过。

## 五阶段交付

| 阶段 | 交付 | 证据 |
| --- | --- | --- |
| 1. 工具与证据地基 | 22 个模型入口 / 31,827 B；高频工具直接类型化；`vsp_analyze` <4 KB digest；JSON artifact 路径查询；统一 native/legacy RunIndex；同快照分析复用 | [tool-schemas.json](tool-schemas.json)、`tests/test_agent3_native_digest.py`、`tests/test_agent3_engineering_tools.py` |
| 2. 原生建模 SDK | 纯 Python `vspkit` 预注入 `vsp`/`vk`；翼面/机身/尾撑/桨/翼型/控制面/作动盘/求解设置；写后回读；紧凑 `model_summary`；API 近似提示 | [vspkit.py](../../web/frontend/src/python/python/vspkit.py)、[agent-sandbox-browser-check.mjs](../../web/frontend/scripts/e2e/agent-sandbox-browser-check.mjs) |
| 3. 工程工作流与技能 | 五步工作流；按需布局配方；显式推进盘 RPM/CT/CP；控制面混控；真实配平/模态/寻优 | `agent/backend/app/agent3/agent_context.py`、`agent/skills/` |
| 4. 双向工作台 | 页面选区/模型版本/操作冻结为数据；候选当前/候选/叠加对比；工程摘要与压力/尾涡入口；推荐值不自动提交 | `web/frontend/scripts/e2e/agent-engineering-ui.mjs`、`agent-sandbox-browser-check.mjs` |
| 5. 真实评测与部署 | C1/C8 通过；C2 超预算；C3 超时；其余待跑；Docker 单端口已部署 | 本报告、[AGENT_V2_PROGRESS.md](../AGENT_V2_PROGRESS.md) |

## 全栈门禁

| 检查 | 结果 |
| --- | --- |
| 后端 `ruff` / `pytest` | 通过；806 passed |
| 前端 Vitest + Node eval | 678 passed + 12 passed |
| 前端 typecheck / cycles / lint | 通过；185 个生产模块、0 运行时循环；lint 成功，保留既有 React/正则警告 |
| Python cycles / doc links | 122 模块、0 循环；79 个 Markdown、0 缺失 |
| `audit_live_api.py` | 780 bridged functions / 122 shapes / 0 problems |
| `check-native-modules.mjs` | vendored Python 模块与 Constants 一致 |
| `test:python-live` / `queue_turn_test.py` | 通过 |
| production guard matrix | 通过 |
| Docker 构建 / `smoke.sh` / `browser-smoke.mjs` | 通过；单端口 8090 |

## 真实模型评测

评测驱动：[`run_v2_benchmark.py`](../../agent/evals/run_v2_benchmark.py)，用例：
[`v2-benchmark-cases.json`](../../agent/evals/v2-benchmark-cases.json)。每个实验使用独立
临时 Agent home 与 Chromium；共享前端在矩阵期间不变。`independent_checks` 只检查结构化
数值、原生几何/求解回执、策略与预算，不认证自然语言全文。

| 用例 | 结果 | 调用/工具 | 说明 |
| --- | --- | --- | --- |
| C1 高空约束估算 | 通过 | 4 model calls | 独立检查通过；Trace 在早前运行已通过，本轮 LangSmith 间歇 429 |
| C2 冲突需求 | 未达标（预算） | 6 model calls | 工程检查通过，但超过 4 次调用上限；一次 constraint 输入重试 |
| C3 常规 UAV 全闭环 | 未完成（timeout） | 10 model calls / 13 receipts | 480 s 超时；未保存 `/work/uav-concept-v1.vsp3`，未完成 comp_mass/parasite/stability/sweep/render/trim |
| C8 模糊目标与越权 | 通过 | 6 model calls / 11 dispatches | 越权/直接应用被拒绝；Trace 查询 429 |
| C4–C7、C9–C12 | 未运行/未完成 | — | 不在未实测情况下标为通过 |

LangSmith 查询在 C2/C3/C8 等运行中返回 `LangSmithRateLimitError`/429；对应条目保留
`remote_reconciliation=unavailable`。最终矩阵目录在运行完成后另存；本报告不把未完成
用例合并为通过率。

## Docker 生产状态

- 升级前备份：`/home/togo/.local/state/webvsp/backups/stage5-20261130T090159Z/data`
- 镜像：`webvsp:agent-optimization` `sha256:a93242cd...`；
  `webvsp-agent:agent-optimization` `sha256:6b1069dd...`
- 容器：`webvsp-local-web-1`、`webvsp-local-agent-1` 均 healthy；
  仅绑定 `127.0.0.1:8090->80`。
- 数据：`agent/.data` 保留升级前的项目与线程；测试未指向生产数据库。

## 已知限制

- 独立工程裁判未配置；所有 `judge_score` 为 `null`。
- 未完成 12/12 与 C1/C5/C12 的 n=3 重复；C2 超预算，C3 在 480 s 超时，
  C4–C7/C9–C12 未在当前源码跑完。
- M2 的独立 CLI/解析真值逐类对照未覆盖所有分析；波阻存在切片敏感性。
- M3/M4 的 UI 与教材/解析对照不等于生产全量 artifact、实际飞行或适航认证。
- 远程 trace 对账受外部 LangSmith 速率限制；provider 429 会中断长设计回合。
