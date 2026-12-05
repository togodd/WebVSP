# WebVSP × OpenVSP Agent 平台架构与实施计划（v3.3 · 全栈引擎贯通与专业航空概念设计版）

**平台目标**：从第一性原理打造通用、专业、低耦合高内聚、且与 WebVSP 传统 OpenVSP 概念建模系统深度融合的 AI 赋能飞机概念设计平台。浏览器中的 **OpenVSP 3.55.0 C++/WASM 引擎、FLTK 镜像、3D 视口、VSPAERO 查看器、Pyodide Python WASM 控制台** 与后端 **极简 CodeAct Agent（9 工具 / ≤ 12 KB）** 形成单一全栈系统：引擎层直接暴露原生能力、消除外部 XML 抓取妥协；设计方法遵循 Raymer + NASA OpenVSP 官方闭环；数值计算复用开源生态、绝不造轮子；验证体系全面聚焦真实端到端 E2E。

## 进展基线（截至 2026-12-05）

- **`2ed4a08b`（Phase 0 + Phase 1）**：清债 −2 万行、传统界面双向融合、原子事务 Rebase 与安全撤回、断连与 Docker 重启持久化。
- **`52a6538a`（Phase 2）**：共享 `vspkit` 强化、`python_api` 自省、交付卡与传统 Python 控制台一键互通、`LinkMgr`/`AdvLinkMgr` 环检测。
- **`f64349d0`（Step 1）**：六边形解耦（`EngineExecutor` Port、`AnalysisCodec`、上帝类拆解）、9 工具 / 11.95 KB、传统 FLTK `.polar` 纳管对比、`ambiance`+`pint`、95.8% 冗余测试清理与真实 LLM 现场校准。
- **当前工作树（Step 2 已验收待提交）**：C++/WASM 解除 `UseModeFlag=0` 硬编码并新增 `agentParmSnapshot`、`agentVspaeroMeta`、`focusGeomEditor`（全仓零 `.vsp3` XML 硬刮）；Project 级 5 对象工程账本（`SCHEMA_VERSION=4`）以 `design_ledger` 取代 `task_update`（**9 工具 / 11,843 B**）；引入后端 headless **`AeroSandbox 4.2.10`** 删除 18 个手写 `app/engineering/` 文件（仅余 4 个高内聚小文件）与 4 个旧后端单测（仅余 `test_safe_migrations.py`）；E2E-3 8/8 与双线程真实 LLM 实测全通过。[WebVSP 模块边界](../../AGENTS.md) · [架构地图](../architecture/map.md) · [架构决策](../architecture/decisions.md)

## 一、第一性原理与六条平台公理

1. **全栈贯通 OpenVSP 3.55.0 原生引擎（C++/WASM + Pyodide），消灭外部脆弱妥协。** 引擎原生支持 `Mode`、`VarPreset`、`AdvLink`、`.des`、`agentParmSnapshot`、`agentVspaeroMeta` 与 `focusGeomEditor`，零 `.vsp3` XML 硬刮、零脆弱像素点击。
2. **遵循专业飞机概念设计闭环（Raymer + NASA OpenVSP Ground School）。** 围绕 5 个项目级物理耦合对象演进：`MissionSpec`、`ConstraintEnvelope`（$T/W$ vs $W/S$）、`ModelBaseline`（`.vsp3` + `.des`/`AdvLink`/`VarPreset`/`Mode`）、`WeightBalanceEnvelope`（前/后 CG 包线 vs $X_{np}$ 全包线静裕度）、`MultiAnalysisBuildup` & `CoupledInvalidationDAG`（同快照 `MassProp + ParasiteDrag + VSPAERO + WaveDrag` + FLTK `.polar` / 外部 CSV，改载荷/几何自动 `stale` 并阻断无条件推荐）。
3. **极简正交工具 + CodeAct（Anthropic 2025–2026 范式）。** 维持 **≤ 9 个公开工具、Schema ≤ 12 KB**：`vsp_inspect`、`vsp_edit`（100% 可 Rebase）、`vsp_python`（人机共享 `vspkit`）、`vsp_analyze`（含 FLTK 纳管）、`vsp_compare`、`workspace`、`design_ledger`、`knowledge`、`ask_user`。
4. **全面复用成熟开源航空生态，绝不自造轮子。** 浏览器 Pyodide 采用 `openvsp` + `vspkit` + `numpy`/`scipy` + vendored `ambiance`；后端 Docker Python 采用 `ambiance` + `pint` + `numpy`/`scipy` + headless **`AeroSandbox`**（反向自动微分概念筛选、灵敏度与 Pareto 权衡）；几何、质量、寄生阻力、波阻与气动真值永远以 OpenVSP 3.55.0 原生引擎为权威。
5. **六边形低耦合高内聚 + 风险分层 HITL。** 4 个极简 Port（`EngineExecutor`、`ArtifactRepo`、`LedgerRepo`、`KnowledgePort`）+ `AnalysisCodec` 插件注册表；前端 `agent/` 严守 `transport / engine / ui` 三层边界；按可逆性分层审批。
6. **E2E 唯一验真，单元测试能没有就没有。** 仅保留 E2E 无法替代的极简硬守卫（SQLite 迁移、C++ 生产宏、原生 Python 模块一致、循环依赖、文档链接与 Schema 体积），业务验证全部走真实端到端 E2E。

## 二、Step 3 细化方案：双端算力突破 + `AeroSandbox`×`OpenVSP` 多保真权衡闭环 + 决策可视化

经对照 [build_wasm.ps1](../../web/wasm/build_wasm.ps1#L85) 与 Emscripten 实证调研：**不折腾 Emscripten 存在同步开销与调试库问题的 OpenMP `libomp`**，而是采用更科学的**双端并行与算力分层**架构：

```mermaid
flowchart TB
  subgraph Screen["毫秒级多学科筛选与灵敏度（后端 AeroSandbox AD + IPOPT）"]
    AD["约束包线 T/W–W/S + 精确解析灵敏度 ∂MTOW/∂x + Pareto 权衡前沿"]
  end

  subgraph Port["统一 EngineExecutor Port（同一 .vsp3 哈希与不可变 AnalysisEvidence 契约）"]
    Wasm["BrowserWasmExecutor（默认零安装 & GitHub Pages）：vspaero.wasm -msimd128 + WorkerPool 粗粒度多工况/多候选并行 + 句柄零冗余拷贝"]
    Native["NativeOpenVspExecutor（Docker 可选 Sidecar）：同源 src/ 原生 C++ OpenVSP 3.55.0 + OpenMP VSPAERO（NCPU>1，10–30× 提速，标签关闭不中断）"]
  end

  subgraph Verify["Project 5 对象工程账本 + 交互式决策视图（LedgerPanel）"]
    Ledger["5 对象账本 + 多候选权衡矩阵 + 约束包线图 + CG/中性点裕度条 + 一键直跳 FLTK/3D/ADB"]
  end

  AD -- "输出 Top 2–3 候选 .des / VarPreset" --> Port
  Port -- "回填真实 MassProp/ParasiteDrag/VSPAERO" --> Ledger
  Ledger -- "校准阻力极曲线与空重系数" --> AD
```

### Step 3 四项核心工程

| 子项 | 核心目标与第一性原理依据 | 做什么（增量与不造轮子） | 减法与架构纪律 |
| --- | --- | --- | --- |
| **3A · 浏览器 WASM 实用提速（零安装 & Pages 受益）** | 规避 Emscripten OpenMP 陷阱，走收益确定、零同步开销的向量化与粗粒度并行 | ① 为 `vspaero.wasm` / `vsp_wasm` / `vsp_worker` 评估并启用 128-bit WASM SIMD（`-msimd128`），在真实 `.vsp3` 上量化开启前后耗时与数值一致性（容差内一致）；<br>② 复用现有隔离 Worker 池实现多控制舵偏/多候选扫角的**粗粒度 Worker 并行**（受控并发 `min(4, hardwareConcurrency/2)`）；<br>③ 核验 Pyodide ↔ 隔离 Worker 间快照句柄复用，避免连续建模+分析重复传输大块 base64。 | 不引入不稳定的 Emscripten `libomp`；保持 [pages.yml](../../.github/workflows/pages.yml) 独立构建 100% 绿灯。 |
| **3B · Docker 可选原生多核 `NativeOpenVspExecutor`** | 突破单核 1.5 GB WASM 上限与浏览器标签页生命周期限制，且直接复用本仓库 `src/`（零第三方黑盒） | ① 新增可选 Docker Sidecar（`deploy/docker/vsp-worker.Dockerfile` + Compose profile），从本仓库 `src/` 编译 Linux 原生无头 `vsp` + `openvsp` Python + OpenMP 多核 `vspaero`（`NCPU > 1`）；<br>② 实现 Step 1 预留的 `EngineExecutor` Port 第二个适配器 `NativeOpenVspExecutor`（与 `BrowserWasmExecutor` 共享完全相同的 `.vsp3` 哈希、不可变证据与 `AnalysisCodec` 契约，支持按配置/并发阈值路由）；<br>③ 长求解在后台原生运行，**刷新或关闭浏览器标签页不中断作业**，重连后直接回读完整证据与 ADB 产物。 | 上层 `ModelingService`、`AnalysisService`、`LedgerService` 与工具层**零业务改动**（检验六边形解耦真伪）；保持无 Sidecar 模式下 100% 退回浏览器 WASM 运行。 |
| **3C · `AeroSandbox` AD 灵敏度 & Pareto 权衡 ↔ OpenVSP 多保真校准闭环** | 把 Raymer 概念设计闭环做深：先用可微物理秒级找方向，再用原生 OpenVSP 3D 物理验真并反向校准，绝不盲目黑盒搜索 | ① 扩展 [screening.py](../../agent/backend/app/engineering/screening.py) 暴露 `AeroSandbox` 反向自动微分能力：**解析灵敏度**（$\partial\text{MTOW}/\partial\text{AR}$、$\partial\text{Energy}/\partial C_{D0}$ 等）与 **有边界 2D Pareto 权衡采样**（严格受物理上下界与项目 `MissionSpec` 约束）；<br>② 将筛选出的 Top 2–3 差异化候选经 `vspkit`/`.des`/`VarPreset` 生成真实 3D OpenVSP 模型，经 `EngineExecutor` 跑原生 `MassProp` + `ParasiteDrag` + `VSPAERO`，回填 `design_ledger` 多候选对比，明确标出筛选值与原生实算偏差及导致排序翻转的敏感假设；<br>③ 在 [LedgerPanel.tsx](../../web/frontend/src/agent/ui/LedgerPanel.tsx) 增加轻量 SVG 工程决策图（无需重型图表库）：**$T/W$–$W/S$ 约束包线图**、**CG 包线 vs 中性点 $X_{np}$ 裕度条**、**多候选权衡对比表**（点击任意候选一键 3D 叠加 / 跳 FLTK / 开 ADB）。 | 工具数仍锁死 **≤ 9 个**、Schema **≤ 12 KB**（经既有 `design_ledger` 动作扩展，不新增顶层工具）；不造黑盒全局大优化器，不造机型模板目录。 |
| **3D · 最后一轮残余测试清理 + 真实工程对照试点** | 彻底扫清 `agent/evals/` 遗留旧评测包袱，用真实工程任务验证平台净收益 | ① 审计 [agent/evals/](../../agent/evals) 中属于旧 E1–E9 / Stage 1 的废弃测试与夹具（如 `test_evaluation_source.py`、`test_resource_guard.py`、`stage1-cases.json`、`verify_langsmith_trace.py` 等），核查 CI 与调用方后清理无用文件，仅保留 `measure_tool_schemas.py`、零 Swap cgroup 运行器与核心 E2E 判据；<br>② 跑通 **E2E-4 全栈双执行端一致性 + 断连续跑 + 多保真权衡验收**，并做真实 Provider 端到端概念设计试点（对比「已有模型改型」与「同任务双拓扑权衡」的耗时、独立复开与数值复算）。 | **新增内部单元测试数 = 0**；全部 5 项硬守卫与 `production_guard/run.cmake` 全绿。 |

## 三、唯一验证体系（4 条真实 E2E + 5 项硬守卫）

- **4 条真实 E2E**：
  1. **E2E-1（传统协同 + FLTK 纳管 + Docker 重启）**：[agent-phase1.mjs](../../web/frontend/scripts/e2e/agent-phase1.mjs)
  2. **E2E-2（自由拓扑 + `AdvLink`/`VarPreset`/`Mode`/`.des` + 控制台 1:1 复现）**：[agent-phase2.mjs](../../web/frontend/scripts/e2e/agent-phase2.mjs)
  3. **E2E-3（5 对象工程账本 + 多分析合成 + 载荷失效 + 原生 `focusGeomEditor` + 反事实破坏 + 重启）**：[agent-step2.mjs](../../web/frontend/scripts/e2e/agent-step2.mjs)
  4. **E2E-4（Step 3 双执行端一致性 + 断连不中断 + `AeroSandbox`×`OpenVSP` 多保真权衡 + 真实 LLM 试点 + Docker 冒烟）**：Step 3 收口验收脚本 + [smoke.sh](../../deploy/docker/smoke.sh) + [browser-smoke.mjs](../../deploy/docker/browser-smoke.mjs)
- **5 项硬守卫**：`web/wasm/tests/production_guard/run.cmake`、`web/frontend/scripts/build/check-native-modules.mjs`、`scripts/check-python-cycles.py`、`scripts/check-doc-links.py`、`agent/evals/measure_tool_schemas.py`（加 `ruff`、`test_safe_migrations.py` 与前端 `typecheck / check:cycles / build`）。
