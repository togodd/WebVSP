# 飞行器概念设计平台重构

2026-12-01 用户批准实施、原生引擎重编与彻底删除废弃工具、Skills、测试。
取代此前 OPTIMIZATION_EXECUTION 中的工具和技能目标。旧实验是失败基线，不能充当新版本验收。

## 实现约束

- 方案列表实际为 15 个顶层工具（ask_user 与 task_update 分开计数）。发布 Schema 必须与运行校验一致，不能为了字节目标隐藏必填字段或裁断描述。
- 原生优先：采用原生翼型/文件读取、多维 VSPAERO 扫描、原生几何分析和导出；几何设计、质量、气动与飞行动力学证据分别记录。
- 原生 -trim 仅支持单控制组及单工况，必须检查输出、边界、残差与最终快照；其它情况使用有界求解。性能提升只报实测值。
- 保留公开项目/证据 API、已有记录及历史事件的只读展示；删除废弃可执行工具与重复实现。有效安全回归迁移到新接口，不能通过删除失败测试伪造通过。
- 不改授权模型；真实评测在临时 home 和工作区串行运行。部署数据迁移/升级前备份。

## 顺序与出口

1. 基线：保存未提交修改，核实原生 API、工具/调用方清单。
2. 原生能力：修复 BEM/子部件、分析和导出、集合/切片、声明式操作、Python 批量查参；独立重开产物验证。
3. 工具：15 个正交顶层入口，平铺类型化动作，先校验再审批/预算；紧凑模型回执、完整 artifact。
4. 方法：精简 Prompt、四套 Skills；清理死工具与旧测试、修复上下文和预算。
5. 评测：L0 契约/物理/审批回归；L1 约束冲突、常规设计、约束改型、安全；L2 非常规、超声速、eVTOL、寻优多轮。
6. 交付：前后端、Python、原生门禁；备份 Docker 数据、构建、部署和同源冒烟；记录实测与未达标项。

## 当前证据

基线 HEAD 和原始未提交文件已保存在 /tmp/webvsp-agent-refactor-20261201-232040。
实施和验收尚在进行；不得沿用旧 C1–C12 报告声称通过。

## 2026-12-02 收口记录

- 代码提交：`e9571727`（工具/技能/评测重建）、`eb944202`（原生分析与 vspkit 合同）、`b0a1d2eb`（平台回执 UI 与浏览器评测）。
- 工具面：15 个顶层入口，发布 Schema **69,435 B**；`vsp_design` 24 KB 的完整动作 Schema 与运行校验一致，未通过裁断必填字段压字节。
- 门禁：后端 **406 passed**；前端 **82 文件 / 737 tests**；typecheck、211 模块 cycles、lint、build、Python-live、queue turn、API 审计 780/122/0、文档链接 61/0、Python cycles 123/0、native modules 一致。
- 真实平台评测：`run_platform_evals.py --cases E1` 在 provider preflight 被 **HTTP 402 Payment Required** 拒绝，E1 未产生任何模型回合。当前账户余额/套餐不足，不能用单元测试或旧 C1–C12 报告冒充平台评测通过。
- 已定位的旧金丝雀问题：C3 在旧账户下耗时 417 s；C6 在大 B777 软件 WebGL/SwiftShader 阶段长期高 CPU 并超时。平台评测器已改用独立 preview 与内存/进程 watchdog，但真实 L1/L2 验收仍需可用 provider。
- Docker：`webvsp:agent-optimization` `sha256:73ef86c8...`，`webvsp-agent:agent-optimization` `sha256:7bb22d9f...`；
  `webvsp-local-web-1` / `webvsp-local-agent-1` healthy，仅 `127.0.0.1:8090`。升级前数据备份：
  `/home/togo/.local/state/webvsp/backups/platform-20261202T004015Z/data`（155 MB）。
  HTTP smoke 与生产浏览器 smoke 均通过（跨源隔离、引擎、Python、host、Agent thread、workspace）。
- 未达标/未执行：E1–E8 真实模型矩阵、重复性、provider 延迟 SLA；由于 402，当前只能声明构建、静态合同、确定性原生测试和部署通过。

## 2026-12-02 Phase A–C 收口

不依赖模型 provider 的 P0/P1 已逐项修复并独立提交：

| 提交 | 内容 |
| --- | --- |
| `0dedf3cc` | Skill 入口名、权限集合、重试列表、上下文清理、`digest`/`batch` 最终核验 |
| `88d93bbc` | 顶层标准 action Schema；15 工具 Schema 由 69,435 B 降至 **61,921 B**，保留完整动作校验并加入 64 KB 回归门禁 |
| `57e88cef` | 原生几何 set 读回（`liveNumSets`/`liveSetName`/`liveGetSetFlag`）与候选 `children` 回执 |
| `01c01902` | BEM 显式 `prop_id`/`SetBEMPropID` 回读；`rescale_wing` 相对容差与原生 check；`vspkit` 文件路径大小写、VKT/修改四/五位/one-six 翼型；trim 失败显式 `processExit`；pitch 多迎角 aerodynamic-center 映射；单点 `0/0` 的 `L/D` 保持未知而不拒绝整条极曲线 |
| `2c462375` | 删除无调用方的 `engineering/sizing.py`、`performance.py`、旧 `agent3/report.py` 与旧测试；`/api/agent3/report` 改用当前 evidence builder；模型/工具预算按完整 alpha/beta/Mach/Reynolds/control 网格预扣；ProgressGuard 识别 `TASK_BUDGET` |
| `69744281` | 三套核心 Skills 增加可直接粘贴的 JSON 配方并由真实工具契约测试；平台指标增加分析/研究快照血缘和有限系数检查；VSPAERO 工作区浏览器检查修复选择器竞态 |
| `befaeee3` | Skill 目录仅在完整正文能放进模型 ToolMessage 预算时附带正文；超限时只返回目录和 next_action，避免投影截断目录 |

验证结果（本机，2026-12-02）：

- 后端：**405 passed**；`ruff check app tests` 通过；API 审计 **780 bridged / 122 shapes / 0 problems**；native modules 字节一致；文档链接 61/0。
- 前端：**84 文件 / 739 tests**，typecheck、lint、依赖环通过。
- 真实 Chromium/WASM（无 LLM）：
  - `agent-vspkit.mjs`：原生 SDK/集合/质量/控制、声明式操作、独立重开、mass/切片/投影/几何检查、SVG/STL/BEM、直角网格、稳定性共 13 项通过。
  - `agent-engineering-ui.mjs`：4 个图表 tab、候选聚焦、应用/撤回、刷新持久化、最佳 L/D、无 page/console error。
  - `agent-propulsion-coupling.mjs`：prescribed actuator disk on/off 产生真实原生气动差异（CL +0.0857、CD -0.00509、CMy -0.00237）。
  - `workspace-vspaero-browser-check.mjs`：VSPAERO 写出 `.adb`，刷新后仍存在。
- Docker：`webvsp:agent-optimization` `sha256:99916483...`，`webvsp-agent:agent-optimization` `sha256:b57d36dc...`；两容器 healthy，仅 `127.0.0.1:8090`。HTTP smoke、生产浏览器 smoke（跨源隔离、引擎、Python、host、Agent thread、workspace）及生产原生 `agent-vspkit` 通过。升级前备份：`/home/togo/.local/state/webvsp/backups/platform-20261202T014322Z/data`（155 MB）。

仍未执行/未达标：真实 E1–E8 模型矩阵、重复性和 provider 延迟 SLA。Provider `/api/agent3/provider/test` 仍返回 **HTTP 402 Payment Required**，不能以确定性 E2E、单元测试或旧报告替代模型评测结论。
