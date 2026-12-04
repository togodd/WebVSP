# 飞行器概念设计平台重构

2026-12-01 用户批准实施、原生引擎重编与彻底删除废弃工具、Skills、测试。
取代此前 OPTIMIZATION_EXECUTION 中的工具和技能目标。旧实验是失败基线，不能充当新版本验收。

2026-12-03 常规固定翼任务的生产故障已完成证据复核。实施顺序、文件与验收命令见 [故障评审](FIXED_WING_INCIDENT_REVIEW.md) 和 [Phase 执行蓝图](FIXED_WING_EXECUTION_PLAN.md)。Batch 1 交接见 [Batch 1 交接](FIXED_WING_BATCH1_HANDOFF.md)。

2026-12-03 通用多构型概念设计平台（含多模态参考图闭环、共享领域模型、Capability Registry 与正交 Trait Pack 体系）架构已定稿，见 [通用飞行器平台总设计](UNIVERSAL_AIRCRAFT_PLATFORM_DESIGN.md)（在 Batch 1–3 收口后进入 Stage 1–4 实施）。

## 实现约束

- 方案列表实际为 15 个顶层工具（ask_user 与 task_update 分开计数）。发布 Schema 提供顶层和常用结构；通过 `vsp_inspect(action="contract")` 查询精确的嵌套合同。执行层在审批、预算和副作用前校验完整结构与语义。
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

## 2026-12-02 C.5 收口

- **C.5.1 — `bc3289d5`**：候选集合通过原生批量读回，单件与批量回执均校验集合归属。内置 Skill 正文均小于 2,800 B；可执行配方移入按需加载的参考文件。从原文运行配方的 Chromium 回归发现并修正隔离 Python 的原生配平入口。配平产生五轮原生迭代，但独立终点复算未满足残差门槛；报告保留失败证据。
- **C.5.2 — `95d39889`**：15 个工具的实际紧凑 HTTP Schema 为 **27,970 B**，加入 28,000 B 门禁；带默认分隔空格的同一内容为 30,119 B。精确的嵌套结构按需读取，执行仍走完整校验。删除旧桥接路由，连续无效动作进入进度保护。真实 B777 回归验证主翼面积增加 1%、投影展长不变，根弦、子几何与集合均原生读回。
- **C.5.3**：评测从保存字节验证原生几何、控制面、命名集合、存储质量、分析工况和真实 BEM 字节；E8 核对第二轮交付、位移、旧文件哈希和求解器副作用。E2 选择与已保存文件 SHA 匹配的最新原生结果，按有效工况独立复算；旧失败尝试不参与最终判定。工况覆盖、系数一致和标准收敛（最大残差的 `log10 ≤ -2`）分别验收。评测进程健康检查确认本次临时 home；超时或提前退出时不启动浏览器，默认清理临时树和子进程。

本机验证：后端 **407**、评测器 **32**、前端 **740** 项测试通过；Schema 门禁、Ruff、前端构建与静态检查、Python-live、原生 API 审计、生产守卫矩阵及有界队列测试通过。真实 Chromium/WASM 独立复算覆盖四轴 16 个工况和含两档舵偏的 32 个工况，原生设置和按工况匹配的系数一致。另通过工作台 UI、推进耦合和工作区求解结果刷新校验。八次尾迹迭代在已测样例中可复现约 `-1.2` 的残差；可重复不代表已收敛。

本机 Docker 项目 `webvsp-local` 已替换，Web `sha256:a15d7ffeb875...`、Agent `sha256:d687a7e4010...` 均 healthy，Web 绑定 `127.0.0.1:8090`。Web 从源码构建并执行原生模型往返检查；同源 HTTP、生产浏览器冒烟和上述两组独立复算均通过。生产 VSPAERO WASM 的构建哈希与本机不同，两边分别验证。Docker Desktop 代理无法获取 GHCR 的固定版本，Agent 构建复用了上一生产容器内同一版本的 `uv 0.11.10`，仍使用仓库 Dockerfile 的其余步骤和锁文件。升级前备份为 `/home/togo/.local/state/webvsp/backups/platform-c53-20261202T060326Z/data`；两库完整性检查通过，项目、产物、线程、事件和检查点记录计数一致。

按当前范围未调用真实模型。E1–E8 的模型执行、人工工程评审和重复性仍在 Phase D；以上结果只验收确定性代码、评测器与部署。

## 2026-12-02 Phase D0

在生产构建的 Chromium/WASM 上，对 E2 代表模型（含独立平尾、垂尾及各自舵面）扫迎角 0°、2°、4°；对 E8 的常规模型在迎角 2° 抽测外段扭转 −4°、0°、2°。下表是每一组的最差终点 `log10(MaxResidual)` 和本机调用耗时（含浏览器桥接开销，E8 为单点区间）。

| 每次求解的尾迹迭代 | E2 最差残差 | E2 三工况耗时 | E8 最差残差 | E8 单点耗时 |
| ---: | ---: | ---: | ---: | ---: |
| 8 | −0.969 | 3.86 s | −0.952 | 0.64–2.45 s |
| 16 | −1.088 | 4.98 s | −1.127 | 2.84–2.98 s |
| 20 | −1.175 | 5.59 s | −0.990 | 3.04–3.05 s |
| 25 | −1.098 | 6.49 s | −1.134 | 3.34–3.35 s |
| 30 | −1.132 | 7.38 s | −1.004 | 3.55–3.77 s |
| 40 | −1.225 | 9.59 s | −1.002 | 4.14–4.15 s |
| 60 | −1.261 | 14.30 s | −1.004 | 5.15–5.26 s |

没有找到能让两个夹具达到标准收敛的实用迭代数；残差也不随步数单调变好。E2/E8 采用 16 次迭代和独立的探索性上限 −0.8，给实测结果留出余量。只有所有点达 −2 才能标注标准收敛；否则须在答复披露探索性状态。缺失、非有限、超上限或无法复算的 E2 结果仍不通过；E8 仍校验完整网格、求解预算、最佳点和快照出处。通用研究默认 30 次、配平默认 8 次，标准残差默认 −2；本次研究没有提供修改通用或配平默认值的依据。

验收：E2 三个保存字节工况独立复算一致，终点残差为 −1.373、−1.172、−1.088；E8 显式设定探索性阈值后完成 8/8 网格求解，终点残差 −1.218 至 −1.127，采样最佳点为 +2°、L/D 15.320。该值仅用于样本网格排序。两层参数校验的错误回执均给出可直接查询的公开工具契约。

后端 407 项、评测器 34 项测试通过；15 个工具的 Schema 仍为 27,970 B。已更新本机 Docker Agent（镜像 `sha256:de935cf45117...`）；两个容器健康，同源 HTTP 和 Chromium 冒烟通过。升级前备份与部署数据的 SQLite 完整性和各表计数一致，备份目录为 `/home/togo/.local/state/webvsp/backups/platform-d0-20261202T063620Z/data`。

复现方式见[评测说明](../../agent/evals/README.md)。D0 无真实 LLM 调用；E1–E8 的模型验收和人工工程评审留到后续阶段。


## 2026-12-02 Phase S1 / D0.5 / S2 收口

- S1 / D0.5 提交 `43b70299` 限制隔离引擎驻留、失败任务复用次数、快照和网格缓存，减少求解输出消息和输入拷贝，并补充 Python 清理、后台轮询、Docker 资源限制和评测进程树/Swap 保护。
- S2 提交 `8a037254` 已重编并封顶原生 WASM 堆，GUI、VSPAERO/vsploads 为 1.5 GiB，隔离引擎为 1 GiB；原生结果树和进程记录也有容量上限。
- 生产地址的 20 轮原生设计与求解压测全部完成，driver exit 为 0，耗时 53.35 s，进程树内存峰值 909,277,184 B（约 867 MiB），预热后增长区间 163,598,336 B，Swap 增长 0。原始证据为本机 `/tmp/opencode/s2-stress-prod.json`。该压力样例用于资源回收验收，真实模型工程验收继续由 Phase D 执行。
- 当前 Web 镜像为 `sha256:1e1c1164d9678d6af532c7dff4eda56eca6dde4f81f3c6fffa21480a4d970745`，Agent 为 `sha256:1b3877f007fadee5b0690f4427a76562981bbffdee2ade43e7b62dd92bf2b2ec`。两容器健康。
- 收尾恢复已验证的 pthread 构建配置，E5 题干显式给出 `max_log10_residual=-1.2`；实时 Python 求解轮询同时识别 `liveAnalysisRun` 与兼容入口 `live_analysis_run`。
- Phase D1 使用 `deepseek-v4.1-flash`，在临时 home 串行执行 E1–E4。评测保留 provider 代理并给 loopback 设置直连，避免连接配置导致启动失败。人工工程评审、重复性及 E5–E8 仍待后续验收。
- Phase E 跟进线程事件裁剪、dimensionCache 容量、取消令牌和检查点历史压缩。

本次收尾验证通过评测器 36 项、前端 84 文件 / 742 项测试、211 模块依赖环检查、TypeScript 与前端生产构建、文档链接检查。构建保留现有分包大小与无效动态导入警告。

## 2026-12-03 Phase 1 与 Phase 2 真模型证据

Provider 为 OpenCode Go `deepseek-v4.1-flash`，下表主验收使用 `reasoning_effort=none`。
耗时按单题浏览器记录，Token 为 provider 统计。每个峰值来自该题所属的串行
cgroup 范围。Phase 1 整轮耗时 185.98 s。Phase 2 的 4/4 来自逐题复测，
对应源码摘要和原始文件收录在 `t2.1-accepted-cases.json`。

| 题目 | 检查 | 轮次 | 耗时 s | 输入 Token | 输出 Token | 峰值 MiB | 证据目录 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| E1 | 9/9 | 3 | 18.85 | 30,798 | 1,242 | 542 | Phase 1 `phase1-matrix/E1-r1` |
| E2 | 26/26 | 8 | 76.46 | 118,444 | 3,913 | 542 | Phase 1 `phase1-matrix/E2-r1` |
| E3 | 18/18 | 10 | 49.36 | 140,458 | 2,394 | 542 | Phase 1 `phase1-matrix/E3-r1` |
| E4 | 10/10 | 2 | 26.87 | 20,511 | 778 | 542 | Phase 1 `phase1-matrix/E4-r1` |
| E5 | 36/36 | 8 | 76.39 | 117,202 | 2,770 | 497 | Phase 2 `l2-none-r4/E5-r1` |
| E6 | 27/27 | 13 | 54.75 | 198,583 | 2,870 | 1,051 | Phase 2 `e5-e6-final/E6-r1` |
| E7 | 22/22 | 18 | 115.70 | 339,387 | 7,191 | 504 | Phase 2 `l2-none-r5/E7-r1` |
| E8 | 35/35 | 17 | 121.66 | 309,488 | 3,591 | 504 | Phase 2 `l2-none-r5/E8-r1` |

证据根目录为 `/home/togo/.local/state/webvsp/evals/phase1-20261203`
和 `/home/togo/.local/state/webvsp/evals/phase2-20261203`。
表内运行的 Swap 增长和 OOM kill 均为 0。E5 操稳最大残差 −1.273。
配平做了 5 次原生求解，保留残差筛选失败、CL 和 CMy 不闭合的试验记录。
配平的输入哈希绑定交付的原始几何，候选试验快照另有哈希。
E8 覆盖 8 个等距点，第二轮求解启动 0 次，原文件哈希一致，主翼读回向上 0.2 m。

### 重复性与思考档位

`repeat-none` 的 E2/E5/E8 为 3/6。E2 两份模型将 4 m 当作几何总展长，
额外的 3° 上反使投影展长成为 3.994518 m。
E5 一次达 25 轮并因原生调用错误超门禁。E8 两次均通过。
补充投影展长指引后，`repeat-none-after-fixes` 的 E2 为 1/2、E5 为 2/2，
与前批 E8 合计 5/6。剩余 E2 因两次无效 Python 调用失败，因此稳定默认档条件尚未达到。

| 对照 | 通过率 | 轮次 | 耗时 s | 输入 Token | 输出 Token | 峰值 MiB |
| --- | ---: | --- | --- | --- | --- | ---: |
| E2 `none` 定向复测 | 1/2 | 7 / 11 | 61.61 / 86.61 | 99,440 / 183,407 | 2,713 / 5,156 | 1,129 |
| E5 `none` 定向复测 | 2/2 | 10 / 10 | 77.40 / 69.34 | 147,295 / 147,598 | 3,050 / 2,727 | 1,129 |
| E5 `design=low` 对照 | 1/1 | 23 | 155.93 | 518,929 | 7,809 | 426 |
| E8 `none` 重复 | 2/2 | 21 / 25 | 130.79 / 137.93 | 358,215 / 482,453 | 4,301 / 4,548 | 1,051 |

E1 两次复测耗时 25.29 / 22.52 s，分别 4 / 5 轮。轨迹包括参数遗漏或额外的
模型调用，现有审计无法将超时单独归因到网络 RTT，保留 20 s / 4 轮。
E4 复测 18.80 s、3 轮、全部通过，保留 30 s / 6 轮。
本机部署使用显式 `none` 供试用，以上重复结果尚不足以确认复杂任务的一致性。

### 泛化与人工复开

| 场景 | 检查 | 轮次 | 耗时 s | 输入 Token | 输出 Token | 峰值 MiB | 证据 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| G1 B777 原件改型 | 16/16 | 10 | 98.29 | 162,508 | 3,184 | 1,079 | `generalization/final-matrix/G1-r1` |
| G2 25 m/s 无人机两轮 | 15/15 | 12 | 87.19 | 193,754 | 5,405 | 1,070 | `generalization/g2-low-alpha/G2-r1` |

- G1 的 15 个部件、层级和命名集合保持一致。主翼面积 542.8187 → 559.1033，投影展长仍为 71.7191。相同原生设置的湿面积 2876.16 → 2901.94，存储质量 2375.00 → 2392.61。质量按模型值与 m/kg 假设解读。
- G2 的 VLM 最差残差 −1.280。第二轮未运行求解器，说明势流缺少失速分离和可信 CLmax 证据，航程缺推进链、电池可用能量与可信阻力数据。答复未给出失速速度或最大航程承诺。
- `reopen-audit.json` 复开 Phase 1/2 的 8 份文件及 G1 改型，共 9 份。主表面包围盒各轴非零，控制增益绑定和集合成员均能解析。包围盒只支持排查退化和筛选潜在干涉。早期 E7 有旋翼扫掠平面与机翼潜在重叠。后续 `e7-clearance` 将四盘中心降至 z=−0.55 m。独立复开（`reopen-e7-clearance.json`）测得桨叶到机翼的竖直净距至少 0.476 m，盘间边缘净距至少 0.400 m。该次的原生、BEM 和功率通过，工具可靠性失败。再试 `final-e7-clearance` 因原生参数查询错误提前结束，未生成新交付。

### T2.4 本机部署与资源审计

- 数据备份：`/home/togo/.local/state/webvsp/backups/phase2-20261202T194651Z/data`，`agent.db` 和 `checkpoints.db` 均通过 SQLite `integrity_check`，52 / 2 张表计数与停机前一致。
- Docker 构建：Agent 使用本地缓存的 `webvsp-uv:0.11.23` 完成重建。Web 使用现有同源 `dist` 通过 `prebuilt-web.Dockerfile` 打包，避免 Phase 2 重编 WASM。
- 运行镜像：Web `sha256:3fcc7708…`，Agent `sha256:f806cfb8…`。两个服务 healthy，端口仍为 `127.0.0.1:8090`。
- `./deploy/docker/smoke.sh` 通过。生产浏览器冒烟通过跨源隔离、引擎、Python、host、Agent thread 和 workspace。
- `/api/agent3/provider` 返回固定模型 `deepseek-v4.1-flash`、`fixed=true`、`configured=true`、`reasoning_effort=none`。
- 通过本机 Agent 的 HTTPS 代理完成同源 provider 连通测试。代理配置保存在忽略跟踪的本机环境文件。
- Docker 浏览器冒烟 cgroup 峰值 568 MiB，Swap 增长为 0。评测 cgroup 均未触发 `oom_kill`。

## 2026-12-03 Phase 3–5 实测验收

分支 `refactor/agent-v2-native`。Phase 3–5 的代码提交为 `72bb6c84`、`1ca80cc0`、`2bc289e8`、`fe300790`、`9d6f96bf`、`e5591aae`、`9e8feb94`、`93d1ce90`。真实模型均为 OpenCode Go `deepseek-v4.1-flash`、`reasoning_effort=none`；每条浏览器评测和真模型 case 独立进入 cgroup v2 scope（`MemorySwapMax=0`），严格串行，未重编 C++/WASM。

### Phase 3：工作台上下文、交付卡与工作区联动

| 任务 | 提交 | 实测结论 |
| --- | --- | --- |
| 实时选区上下文 | `72bb6c84` | T3.1 读取 Wing/Fuselage 原生 ID 与尺寸，注入下一轮请求；视图、候选聚焦、应用/撤销和持久化 2 个几何均通过。 |
| 交付卡与导出 | `1ca80cc0` | T3.2 单卡汇总、4 个绘图页签、探索性徽标、保留的配平证据、6 个可验证下载、审批图片 URL 回收均通过。 |
| 工作区联动 | `2bc289e8` | T3.3 SSE 刷新、交付文件打开/定位/下载、工作区重载均通过。 |
| 端到端复验 | `fe300790` | T3.4 7 个绘图页签、重复开关浮层、30.7 s、cgroup 峰值 586 MiB、Swap 0。 |

证据根目录：`/home/togo/.local/state/webvsp/evals/phase3-20261203`。T3.1–T3.4 的断言字段全部通过，`browser_page_errors` 与 `browser_console_errors` 均为空。

### Phase 4：思考档位、工具阶段、实时取消与本地化恢复

| 任务 | 提交 | 实测结论 |
| --- | --- | --- |
| 每轮思考开关与探针 | `9d6f96bf` | 固定/自定义 provider 两种部署均将 `medium` 持久化并随回合发送；探针只返回延迟和模型信息。T4.1 分别 18.25 s / 17.30 s。 |
| 工具阶段映射与真机取消 | `e5591aae` | T4.2 在真实后端 + WASM + VSPAERO 运行中点击 Stop，46 ms 内双 Worker 终止，`active_workers=0`，后端 run 为 `cancelled`。 |
| 航空 starter、恢复卡与 Skill 护栏 | `9e8feb94` | T4.3 覆盖 5 个模型感知 starter、5 类本地化恢复动作；取消回归 141 ms。 |

证据根目录：`/home/togo/.local/state/webvsp/evals/phase4-20261203`。5 次运行的 cgroup 峰值为 549–990 MiB，Swap 和 OOM kill 均为 0。

### Phase 5：长会话有界化、生产同步与最终门禁

#### T5.1 长会话内存与持久化有界化

- 前端事件流保留最新 2,000 条，并保留未决审批/提问；线程游标上限 64，待投递表上限 16；几何尺寸缓存为 128 条 LRU，切换 epoch 清理旧键。
- 后端取消令牌在 `done`/`failed`/`cancelled` 终态释放，`a3cancel` 上限 256 并只淘汰终态 run。
- LangGraph SQLite 路径统一为 `agent/.data/checkpoints.db`，`busy_timeout=10000`；删除线程级联删除 checkpoint/writes；完成回合按 `keep=20` 裁剪历史，WAL 超过 8 MiB 时截断。既有历史 checkpoint 未做破坏性压缩。
- 提交 `93d1ce90`。后端新增 checkpoint/取消令牌回归后全量为 455 passed；前端新增边界测试后为 86 文件 / 778 passed。

#### T5.2 生产容器同步与资源实测

- 生产数据备份：`/home/togo/.local/state/webvsp/backups/phase5-20261203T015256Z/data`；`agent.db` 与 `checkpoints.db` 的 `PRAGMA integrity_check` 均为 `ok`。
- 前端以 `SAME_ORIGIN=1` 构建，8 个 JS/WASM 产物非空；Web 镜像 `webvsp:agent-optimization`（`sha256:fea183f13f7c…`），Agent 镜像 `webvsp-agent:agent-optimization`（`sha256:ae1703836046…`），未重编 WASM。回滚镜像 `webvsp:phase2-rollback` 与 `webvsp-agent:phase2-rollback` 保留。
- `webvsp-local-web-1` / `webvsp-local-agent-1` 健康，端口仅 `127.0.0.1:8090`；内存分别约 22 MiB / 256 MiB 与 108 MiB / 2 GiB。HTTP smoke 与生产浏览器 smoke 通过，provider 探针 `ok:true`、1.6 s、`via_proxy:true`。

| 压测/回归 | 结果 | cgroup 峰值 | Swap / OOM |
| --- | --- | ---: | --- |
| 20 轮原生设计 + VSPAERO | 20/20，driver 0，52.03 s，RSS 预热增长 158.3 MiB（采样 RSS 峰值 896.9 MiB） | 224.6 MiB | 0 / 0 |
| 生产浏览器 smoke | 跨源隔离、引擎、Python、host、Agent thread、workspace 全通过 | 544.9 MiB | 0 / 0 |
| UI 全量回归 | 38.27 s，页面/控制台错误 0，5 个 starter | 603.6 MiB | 0 / 0 |
| 实时取消回归 | Stop→最后 terminate 57 ms，`active_workers=0` | 660.6 MiB | 0 / 0 |

真模型 4-Case 串行金丝雀（每 case 独立 `3.2 GiB / 0 Swap` scope）：

| Case | 检查 | 模型轮次 | 求解器 | 耗时 s | 输入/输出 Token | 峰值 MiB | 结果 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| E1 | 9/9 | 2 | 0 | 10.09 | 20,216 / 1,018 | 979.5 | PASS |
| E2 | 26/26 | 7 | 1 | 52.36 | 99,208 / 2,570 | 510.2 | PASS |
| E3 | 18/18 | 8 | 0 | 49.01 | 101,272 / 1,778 | 474.2 | PASS |
| E5 | 36/36 | 9 | 6 | 67.27 | 132,038 / 2,796 | 427.6 | PASS |

4/4 的 `driver_exit` 均为 0，`memory.swap.peak` 和 `oom_kill` 均为 0。证据根目录：`/home/togo/.local/state/webvsp/evals/phase5-20261203`（含每次 `*.memory`）。

#### T5.3 全仓库门禁

| 门禁 | 结果 |
| --- | --- |
| 前端 typecheck / cycles / lint | 0 错误；215 个生产模块 0 循环；lint 仅保留既有 warning |
| 前端单测 | 86 文件 / 778 passed |
| 后端 ruff / pytest | ruff 0 错误；455 passed |
| `test:python-live` | 全部 OK，cgroup 峰值 120.2 MiB、Swap 0 |
| Native API 审计 | 780 bridged functions / 122 shapes / 0 problem |
| 文档链接 | 64 个 Markdown 文件，0 断链 |
| Python 循环 | 122 个模块，0 运行时循环 |
| 工具 Schema | 15 tools / 27,899 B（≤ 28,000 B） |
| Skill 体积 | 2,392 / 1,798 / 2,686 / 2,150 B（均 < 2,800 B） |

本次只提交分支，不自动 push 或合并 `main`。

## 2026-12-03 通用平台垂直切片

- [Slice A 视觉闭环交接](UNIVERSAL_SLICE_A_HANDOFF.md)：逐图量测、三轮视觉预算、同视角正交轮廓与冻结原生文件独立复开。
- [Slice B 可插拔组合交接](UNIVERSAL_SLICE_B_HANDOFF.md)：声明式 Trait、版本锁定、逐项适用域与零 Blueprint 原生回放。

Stage 1 全类型原语与 Stage 2 通用多学科引擎仍以[总设计](UNIVERSAL_AIRCRAFT_PLATFORM_DESIGN.md)为后续实施合同，以上切片不更改其成熟度验收状态。


## 2026-12-03 通用平台 Stage 1

[Stage 1 交接](UNIVERSAL_STAGE1_HANDOFF.md)记录通用原语、全类型原生摘要、五组真实 Chromium/WASM 独立复开和生产构建预览证据。已验证 geometry.* 能力接通；COBRA 保持原生程序化曲面边界，STACK 面积仅声明为 PlanarSlice 估算，physics.ducted_fan 留给 Stage 2。详见[更新后的三态成熟度表](UNIVERSAL_AIRCRAFT_PLATFORM_DESIGN.md#42-openvsp-通用几何与审计能力成熟度表严格区分三态)。

## 2026-12-03 通用平台 Stage 2

[Stage 2 交接](UNIVERSAL_STAGE2_HANDOFF.md)记录共享任务/推进/质量领域合同、通用物理能力的独立解析基准、9 Trait / 8 Blueprint 与真实 WASM 跨构型双重复开矩阵。新增计算复用 flight_mechanics，Schema 为 15 tools / 27,959 B；原生任务先核验匹配的气动回执再积分，公开外形参考仅验收几何。高保真物理、部署/provider 与 Stage 0 遗留项见交接边界清单。

## 2026-12-04 最终收口：Stage 0 Phase 3 / 5 / 6

[最终收口交接](UNIVERSAL_RELEASE_READINESS_HANDOFF.md)记录：

- Phase 3：12 次空 Set 3 等价请求只真实派发 2 次，`analysis_used` / `solver_used` / `python_used` 增量均为 0，重复预算审批 0；确定失败在 `reserve_bundle` 之前命中缓存。
- Phase 5：Docker 同源 Worker CSP 正例真实建模读回，缺失 CSP 返回 `CSP_MISSING`，网络歧义返回 `CSP_UNVERIFIED`，两者均 `python_executions=0`；Worker 响应保留 COOP/COEP/CORP 与 Pyodide 白名单。
- Phase 6：临时项目 `webvsp-final-check`（端口 8091）通过 HTTP/浏览器/`agent-vspkit` 冒烟，Agent 镜像含 9 Trait / 8 Blueprint；真实 provider E1 通过，E2/E9 遇到 24 次调用超限、参数格式问题和后续 provider 502，未冒充通过。
- 门禁：后端 572 passed，前端 92 文件 / 815 passed，Schema 15 tools / 27,959 B（≤ 28,000 B）。
- 正式替换线上容器未执行；备份、停止写入、SQLite 完整性检查与镜像回滚顺序见交接清单。

## 2026-12-04 Gate 0：文档状态、Schema 缓冲与专业科学计算包

[Gate 0 交接](AUTODESIGN_GATE0_HANDOFF.md)记录基线 `3ff5e618` 上的收口结果：

- **文档基线**：修正总设计中过时的 `27,770 B / 230 B` 描述，统一为 Gate 0 实测 `15 tools / 27,574 B`（28,000 B 门禁余量 426 B，低于 27,650 B 阶段目标）。
- **Schema 缓冲**：无损精简 15 个顶层工具描述与 `ask_user` 文本；`knowledge` 显式覆盖 skills / packs / vision / KB / memory；工具参数、枚举与校验语义未改，`unavailable_actions = []`。
- **专业包底座**：`scipy` 与 `networkx` 已写入 `pyproject.toml` 并由 `uv.lock` 锁定（Python 3.11：scipy 1.17.1 / networkx 3.6.1；Python 3.12 容器：scipy 1.18.1 / networkx 3.7）。本阶段不引入 `pymoo`，留待 Stage 3。
- **手写算法替换**：控制分配改为 `scipy.optimize.lsq_linear`（保留无活跃约束时的最小范数解）、推进/拓扑图改用 `networkx.DiGraph`、极曲线改用 `numpy.interp`、视觉填洞改用 `scipy.ndimage.binary_fill_holes`。`atmosphere.py` 与 `units.py` 保持不动。
- **门禁**：后端 **577 passed**（含新增 5 项 Stage 2 替换回归），评测器 **42 passed**，ruff、文档链接、Python 循环与 `git diff --check` 全部通过。
- **状态边界**：E2/E9 仍为 `deterministic implementation passed / real provider acceptance pending`；本次未调用真实模型 provider。
