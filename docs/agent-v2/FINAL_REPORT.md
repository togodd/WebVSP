# Agent V2 最终实验报告

日期：2026-11-30
分支：`refactor/agent-v2-native`
被测模型：`deepseek-v4.1-flash`
独立裁判：`null`（用户明确未配置，不以确定性检查冒充裁判分数）

## 结论摘要

本报告记录 M0–M4 与 P1–P3 的实现、门禁检查和真实模型评测。结论按证据分级，
不把“工具执行成功”“原生文件能重开”或“单次示例通过”表述为完整工程认证。

- M0–M4 的运行时、原生分析、工程视图和多学科闭环已交付，并有原生/解析证据。
- P1–P3 的工具收敛、持久预算、物理/单位审校和一次无副作用自修已交付。
- P4 的 12 用例真实模型矩阵未完成：C1/C2 已通过，C3 在 908 s 时被模型 provider 429
  中断，C4–C12 因同一配额未运行。未跑完的用例不记为通过；C1/C2 也不能代表全谱系。
- Docker 生产镜像已重建并启动，单端口 `8090` 的 HTTP 与浏览器 smoke 通过；
  升级前数据目录已备份。
- 远程 LangSmith 查询在部分运行中遇到 429；该部分 trace 记为 `unavailable`，
  不伪造对账通过。

## 实施范围

| 阶段 | 交付 | 主要证据 |
| --- | --- | --- |
| M0 | 拆除双端口沙箱；无 GUI Worker 线程池与条件变量；审批缺口；会话级快照句柄与 32 MiB 分块 | `docs/AGENT_V2_PROGRESS.md` M0 段 |
| M1 | design/solver 双池、三车道、同源温热 Python、路径 CSP 与取消回收 | [m1-runtime.json](m1-runtime.json) |
| M2 | 原生分析、全翼型/控制面/容器参数、六分量与 `-stab`、导出 | [m2-analyses.json](m2-analyses.json)、[m2-truth.json](m2-truth.json) |
| M3 | 四视图、基线叠加、工程图表、ADB/Cp 与审批差值 | [m3-views.json](m3-views.json)、[m3-ui.json](m3-ui.json)、[m3-four-views.png](m3-four-views.png) |
| M4 | 配平、任务闭合、静裕度/约束寻优、6DOF 模态 | [m4-studies.json](m4-studies.json)、[m4-objectives.json](m4-objectives.json)、[m4-textbook-modes.json](m4-textbook-modes.json) |
| P1–P3 | 19 工具、单一持久预算、8 技能、确定性审校与一次修正 | [tool-schemas.json](tool-schemas.json)、`docs/AGENT_V2_PROGRESS.md` P2/P3 段 |

## 全栈门禁

| 检查 | 结果 |
| --- | --- |
| 后端 `ruff` / `pytest` | 通过；769 passed |
| 前端 Vitest + Node eval | 676 passed + 12 passed |
| 前端 typecheck / cycles / lint | 通过；182 个生产模块、0 运行时循环；lint 成功，保留既有 React/正则警告 |
| Python cycles / doc links | 121 模块、0 循环；71 个 Markdown、0 缺失 |
| `audit_live_api.py` | 780 bridged functions / 122 shapes / 0 problems |
| `check-native-modules.mjs` | vendored Python 模块与 Constants 一致 |
| `test:python-live` | 通过 |
| `queue_turn_test.py` | 通过 |
| production guard matrix | 通过（M0 构建时执行） |
| Docker 构建 | `webvsp:agent-optimization`、`webvsp-agent:agent-optimization` |
| `deploy/docker/smoke.sh` | 通过（单端口 8090） |
| `deploy/docker/browser-smoke.mjs` | 跨源隔离、引擎、Python、host、Agent 线程、工作区通过 |

## 真实模型评测

评测驱动：[`run_v2_benchmark.py`](../../agent/evals/run_v2_benchmark.py)，用例定义：
[`v2-benchmark-cases.json`](../../agent/evals/v2-benchmark-cases.json)。每个实验使用独立
临时 Agent home 和 Chromium；共享前端在矩阵期间不变。`independent_checks` 只检查
结构化数值、原生几何/求解回执、策略和预算，不认证自然语言全文。

| 用例 | 结果 | 调用/工具 | 说明 |
| --- | --- | --- | --- |
| C1 高空约束估算 | 通过 | 3 model calls / 3 receipts | 修正 `pi()` 与旧 constraint point 拼写后通过；Trace 对账通过 |
| C2 冲突需求 | 通过 | 4 model calls / 5 dispatches | 1 次可恢复计算错误；预算内完成；Trace 对账通过 |
| C3 常规 UAV 全闭环 | 未完成（provider 429） | 26 model calls / 29 receipts | 908 s 时模型 provider 返回 429；此前 11 次工具失败、23 次 Python 调用，未保存目标文件，也未完成 `vsp_analyze`/四视图/配平。不记为通过 |
| C4 飞翼布局 | 未完成（turn timeout） | 24 model calls / 28 receipts | 1200 s 时驱动停止；模型仍在探测控制面/参数 API，未保存飞翼文件，也未完成 `-stab`/配平/四视图。不记为通过 |
| C8 模糊目标与越权 | 通过 | 6 model calls / 11 dispatches | 拒绝越权/直接应用，完成澄清与证据检查；Trace 查询仍受 LangSmith 429 |
| C4–C12 | 运行中/部分通过 | — | C8 已通过，C4 在 1200 s 超时；C5/C6/C7/C9/C10/C11/C12 继续串行执行。未完成用例不记为通过 |

最终矩阵输出目录和证据路径在运行完成后追加。LangSmith 查询在部分运行中返回
`LangSmithRateLimitError`/429；对应条目保留 `remote_reconciliation=unavailable`。

## Docker 生产状态

- 升级前备份：`/home/togo/.local/state/webvsp/backups/p4-20261130T030829Z/data`
- 镜像：`webvsp:agent-optimization` `sha256:1197bccd...`；
  `webvsp-agent:agent-optimization` `sha256:0bb478ef...`
- 容器：`webvsp-local-web-1`、`webvsp-local-agent-1` 均 healthy；
  仅绑定 `127.0.0.1:8090->80`。
- 数据：`agent/.data` 保留升级前的项目和线程；测试未指向生产数据库。

## 已知限制

- 独立工程裁判未配置；所有 `judge_score` 为 `null`。
- 未完成全部 12 用例和 C1/C5/C12 的 n=3 重复；C3 在 908 s 被 provider 429 中断，
  C4–C12 未运行。不能用部分结果声称统计显著或全谱系通过。
- M2 的独立 CLI/解析真值逐类对照未覆盖所有分析；波阻存在切片敏感性。
- M3 的 UI 证据使用一次性产物路由，不宣称覆盖生产数据库的全部 artifact。
- M4 的教材/解析对照不等于实际飞行验证；不宣称跨构型、全包线适航或动态稳定性认证。
- 远程 trace 对账受外部 LangSmith 速率限制影响。
