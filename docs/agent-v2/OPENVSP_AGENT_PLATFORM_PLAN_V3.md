# WebVSP × OpenVSP Agent 平台架构与实施计划（v3.1 · 第一性原理与六边形解耦版）

**平台目标**：打造一个通用、专业、低耦合高内聚、且与 WebVSP 传统 OpenVSP 概念建模系统深度融合的工程平台。工程师在浏览器中使用真实的 OpenVSP 3.55.0（FLTK 镜像、3D 视口、VSPAERO 查看器、Pyodide Python 控制台）开展日常设计时，Agent 通过极简正交工具与共享 `vspkit`（CodeAct）协同建模、分析、对比与决策，所有参数关系、构型状态、脚本与工程证据在传统界面、跨会话项目与 Docker 部署中 100% 互通。

截至 2026-12-05，前置清理与深度融合底座已完成并提交：`2ed4a08b`（Phase 0 彻底清债 + Phase 1 传统界面双向融合）与 `52a6538a`（Phase 2 共享 `vspkit`、API 自省与 Python 控制台一键互通）。本文在此基线上确立**不造轮子、低耦合高内聚、仅用 E2E 验真**的后续三步最终路线。[WebVSP 模块边界](../../AGENTS.md) · [架构地图](../architecture/map.md) · [架构决策](../architecture/decisions.md)

## 一、第一性原理与五条平台公理

1. **OpenVSP 原生能力是一等公民，绝不在外部重造构型或物理轮子。** 遵循 NASA OpenVSP 官方概念设计工作流：参数联动用原生 `ParmLink`/`AdvLink`，设计变体用 `VarPreset`，飞行构型状态用 `Mode`，完整气动/阻力/质量真值用 `AnalysisMgr`（`MassProp` + `ParasiteDrag` + `VSPAERO` + `WaveDrag` + `PlanarSlice`/`Projection`/`FEAMesh`）。
2. **极简工具 + CodeAct（Anthropic 2025–2026 范式）。** 工具越少、正交性越强、Schema 越轻，真实模型表现越稳。公开工具收敛至 **≤ 9–10 个、Schema ≤ 12 KB**：
   - **原子补丁层（`vsp_edit`）**：仅保留 100% 支持精确读回与安全 XML Rebase 的已有模型局部改参操作；
   - **通用 CodeAct 层（`vsp_python` + 共享 `vspkit`）**：覆盖从零构建任意拓扑、`AdvLink`/`VarPreset`/`Mode`、通用配平与有边界参数扫描，与 WebVSP 传统 Python 控制台 100% 同源，生成即成为可编辑的 `/work/*.py` 资产。
3. **采用成熟开源航空 Python 库，拒绝手写低精度轮子。** 标准大气采用 **`ambiance`**（ICAO 1993，兼容后端与浏览器 Pyodide），单位量纲采用 **`pint`**，数值优化与求解采用 **`numpy`/`scipy`**；后端概念总体筛选、任务闭合与自动微分优化按需采用轻量 headless **`aerosandbox`**（仅装在后端 Docker Python，不进浏览器 Pyodide）。
4. **六边形分层（低耦合、高内聚、开放封闭、高可用）。** 严格单向依赖、零循环导入、用 4 个极简 Port 协议隔离易变基础设施（执行端 WASM/原生多核、持久化存储、工程账本、知识源），编排层零航空/OpenVSP 知识；新增 OpenVSP 分析器通过插件 Codec 注册，不改核心编排与 UI。
5. **E2E 唯一验真，彻底清理冗余内部单元测试。** 淘汰与重构强耦合的内部 Mock 单元测试（当前 `agent/backend/tests/` 与 `web/frontend/src/agent/**/*.test.ts*` 共 91 文件 / 11,969 行），全平台只保留 **4 条高信噪比真实端到端 E2E**（真实 Chromium/WASM + 真实 Docker Compose + 真实 LLM）与 **5 项轻量静态/构建硬守卫**。

## 二、目标架构（六边形 Ports & Adapters）

```mermaid
flowchart TB
  subgraph L3["Adapter 层（薄壳：零领域逻辑）"]
    HTTP["HTTP / SSE 路由（按领域拆分：threads / ledger / resources / provider）"]
    Tools["极简工具面（9 个正交工具，≤ 12 KB Schema，仅校验+转发+投影）"]
    Runtime["薄编排层（拆分：model_factory / run_coordinator / event_projector，零航空知识）"]
  end

  subgraph L2["Cohesive Services 层（高内聚垂直领域，互不耦合底层）"]
    Mod["ModelingService（100%可Rebase原子编辑 + vsp_python/vspkit + API自省）"]
    Ana["AnalysisService（AnalysisCodec 插件注册表 + 传统 FLTK .polar 纳管 + 受控对比）"]
    Led["LedgerService（Project 级航空工程账本 + Mass/CG/Aero/Mission 耦合失效 DAG）"]
    Wsp["WorkspaceService（/work 文件 + 受保护 Apply/Undo 协调）"]
  end

  subgraph L1["Ports 协议层（4 个极简 Protocol，隔离底层变化）"]
    P1["EngineExecutor Port（BrowserWasmExecutor | Docker NativeOpenVspExecutor）"]
    P2["ArtifactRepo Port（内容寻址 .vsp3 / 不可变证据 JSON / .py 脚本）"]
    P3["LedgerRepo Port（Project 级 SQLite 持久化）"]
    P4["KnowledgePort（项目文档 + packs/priors 溯源卡 + 精简 Skill）"]
  end

  subgraph L0["Pure Domain 层（纯模型与纯计算，零 IO / 零框架）"]
    Dom["SnapshotRef / AnalysisEvidence / DesignSpec / ConstraintEval / CompareResult"]
    OSS["成熟开源库：ambiance + pint + numpy/scipy（后端可选 headless aerosandbox）"]
  end

  L3 --> L2 --> L1 --> L0
```

### 架构健康红线（可量化、防回潮）

- **模块规模与耦合**：新重构模块单文件建议 ≤ 350 行，扇出 ≤ 8 个内部模块；禁止再出现类似 1,000 行 / 扇出 25 的上帝类；
- **前端三层隔离**：`agent/transport/`（纯 WS RPC 与 Worker，无 React）→ `agent/engine/`（纯事务、XML Rebase、`browserContext`、FLTK 同步，无 JSX）→ `agent/ui/`（薄展示组件与直跳触发，无原始 WASM/XML 解析）；
- **工具表面上限**：公开工具 ≤ 9–10 个，Schema ≤ 12 KB，`unavailable_actions=[]`；
- **高可用与优雅降级**：LLM 离线/超时时传统 WebVSP（FLTK + 3D + Python 控制台 + VSPAERO）100% 独立运行；标签页断连/刷新进入可恢复态不丢已完成制品；
- **零循环与零禁改**：`scripts/check-python-cycles.py` 与 `web/frontend run check:cycles` 恒为 0；`src/`、`Libraries/`、`agent/.data/`、`live_api_table.*` 保持 0 改动（Step 3 原生 Sidecar 仅在独立 `deploy/` 或适配层构建调用，不破坏上游源码）。

## 三、收敛后的极简工具面（9 个正交工具，≤ 12 KB）

| 工具 | 唯一职责 |
| --- | --- |
| `vsp_inspect` | 读实时模型 / 冻结候选 / `AdvLink` / `VarPreset` / `Mode` / `Set` / `vspkit` 与 `openvsp` API 自省 / 制品路径 |
| `vsp_edit` | 仅限 **100% 可安全 Rebase** 的已有模型原子补丁（数值参数、容器参数、质量、变换、重命名、集合、驱动组、翼面缩尺） |
| `vsp_python` | CodeAct 核心：在隔离引擎运行 `openvsp` + `vspkit`（任意拓扑建模、`AdvLink`/`VarPreset`/`Mode`、通用 `vk.trim`/`vk.study`）+ `numpy`/`scipy`/`ambiance`，脚本直通传统 Python 控制台 |
| `vsp_analyze` | 经 `AnalysisCodec` 注册表运行原生 `AnalysisMgr`（`MassProp`、`ParasiteDrag`、`VSPAERO`、`WaveDrag`、`PlanarSlice`、`Projection`、`FEAMesh`、`Export`），**或直接纳管传统 FLTK 跑出的 `/work/*.polar` + `.vspaero`** |
| `vsp_compare` | 任意两份冻结模型与不可变证据（含传统 FLTK 基线 vs Agent 改型）的受控同条件对比 |
| `workspace` | `/work` 读写、冻结/保存候选、打开模型、受保护的 `patch_edit` Rebase / `full_model` 应用 |
| `design_ledger` | Project 级跨会话工程账本（需求/约束、基线、证据链接、耦合失效查询，取代线程级 `task_update`） |
| `knowledge` | 项目文档、溯源先验卡（`agent/packs/priors/`）检索与精简 Skill 加载 |
| `ask_user` | 仅当缺失关键工程拍板时向工程师提问（可选保留轻量 `vsp_render` 输出三视图） |

## 四、三步最终落地计划

| 阶段 | 核心目标 | 增量与开源复用 | 架构解耦与彻底减法 | 唯一验收（E2E + 硬守卫） |
| --- | --- | --- | --- | --- |
| **Step 1 · 极简架构收敛 + 清空旧单测 + 真实 LLM 校准** | 落地低耦合六边形骨架与 CodeAct 极简工具面，彻底扫清旧单元测试包袱，并用真实大模型现场校准 | ① 定义 `EngineExecutor` Port 与 `AnalysisCodec` 注册表；拆分 [langchain_engine.py](../../agent/backend/app/agent3/langchain_engine.py)（→ `model_factory` / `run_coordinator` / `event_projector`）与 [routes/resources.py](../../agent/backend/app/agent3/routes/resources.py)（按领域拆分）；<br>② 收窄 `vsp_design` 为 100% 可 Rebase 的 `vsp_edit`；<br>③ 在 [vspkit.py](../../web/frontend/src/python/python/vspkit.py) 补齐 `AdvLink`、`VarPreset`、`Mode`（同步放开 [solver.ts](../../web/frontend/src/agent/isolated/solver.ts) 对受控 `Mode` 的支持）与通用 `vk.trim()`/`vk.study()`；<br>④ 后端引入 **`ambiance`** + **`pint`** 替代手写大气与单位；<br>⑤ 新增**传统 FLTK `/work/*.polar`+`.vspaero` 纳管 Codec**，让手工求解结果可与 Agent 候选直接 `vsp_compare`；<br>⑥ **跑真实 LLM 现场校准**，按实测摩擦收口回执与 Skill。 | ① **彻底删除** 701 行字符串模板 `study_tool.py`（`vsp_trim`/`vsp_study`）；<br>② 删除碎片 `engineering_math`、手写 `atmosphere.py`/`units.py` 与 `p45b-*.md` 题库 Skill；<br>③ **一次性清理 `agent/backend/tests/` 与 `web/frontend/src/agent/**/*.test.ts*` 中全部冗余内部 Mock 单元测试**（不碰传统 WebVSP 非 agent 核心协议测试），同步精简 `.github/workflows/agent-regression.yml` 转向 E2E + 5 项硬守卫。 | **E2E-1（传统协同 + FLTK `.polar` 纳管对比）+ E2E-2（`vspkit` 含 `AdvLink`/`VarPreset`/`Mode` + Python 控制台复现）+ E2E-4（真实 LLM 现场验收）**；工具 ≤ 9–10，Schema ≤ 12 KB；5 项静态/构建守卫全绿。 |
| **Step 2 · Project 级航空工程账本 + 多分析合成 + 反向跳转 UX** | 升级为跨会话、物理耦合的专业概念设计工作台 | ① 建立独立 `ledger/` 模块（`DesignSpec` → `ModelSnapshot`（`.vsp3` SHA + 质量/CG）→ 多分析证据合成 `MassProp + ParasiteDrag + VSPAERO + WaveDrag` + 传统 FLTK/外部 CSV → 自动 `stale` DAG，跨线程持久）；<br>② 后端引入轻量 headless **`aerosandbox`** 承接概念筛选、约束包线与任务闭合优化，取代手写低精度物理脚本；<br>③ 整理前端 `agent/` 为 `transport / engine / ui` 三层，交付卡增加「**点击变更零件直跳 FLTK 参数编辑器**」与阻力/质量/静裕度透明合成视图。 | 彻底淘汰线程级 `task_update` 清单（大幅瘦身 `task_state.py`/`task_tools.py` 仅留硬预算计数）；清理被 `aerosandbox` 与 OpenVSP 原生分析取代的手写 `app/engineering/` 冗余代码。 | **E2E-3（4 类耦合约束 + 载荷/几何变更自动失效 + 过期硬约束阻止推荐 + 新会话接续 + 反事实破坏全拒）+ Docker Compose 重启持久化验收**。 |
| **Step 3 · 双执行端（Browser WASM + Docker 原生多核 Worker）与工程试点** | 在不破坏零安装与 GitHub Pages 独立可用性的前提下，为 Docker 部署突破单核 WASM 算力与断连上限 | ① 复用 Step 1 的 `EngineExecutor` Port，为 Docker Compose 新增可选的**同版本原生多核 OpenVSP 3.55.0 + VSPAERO Sidecar Worker**（基于本仓库 `src/`，`NCPU > 1`，10–30× 加速、不因标签页关闭中断）；<br>② 浏览器 WASM Worker 保持默认并确保 [Pages 工作流](../../.github/workflows/pages.yml) 独立可用；<br>③ 开展真实改型与双拓扑权衡的「纯人工 vs 人机协同」对照试点。 | 试点未证明净收益前，不引入黑盒全局大优化器或机型模板库。 | 同一冻结 `.vsp3` 在 Browser WASM 与 Docker Native 多核 Worker 上的几何复开与分析收据在规定容差内一致；试点证实有效降耗时与返工。 |

## 五、精简验证体系（4 条 E2E + 5 项硬守卫）

- **4 条核心 E2E**：
  1. **E2E-1 传统界面深度协同**：复杂 `.vsp3` 点选/手改 → 只读问答零副作用 → `vsp_edit` 改型 → 中途手改冲突 → Rebase 预览与应用 → 脏撤回拦截 → 传统 FLTK 跑 VSPAERO 纳管证据 vs Agent 改型 `vsp_compare` → ADB 3D 查看器 → Docker 重启恢复；
  2. **E2E-2 通用建模与控制台同源**：`vsp_python` + `vspkit` 构建含 `AdvLink`/`VarPreset`/`Mode`/`ParasiteDrag`/`MassProp`/`VSPAERO` 的非传统构型 → 一键打开传统 Python 控制台实跑 → 独立引擎复开 1:1 一致 + 解析基准核对；
  3. **E2E-3 Project 工程账本与耦合失效**：4 类耦合约束锁定 → 改载荷/几何自动 `stale`、无关证据复用、过期阻止推荐 → 新会话接续闭环 + 反事实破坏（篡改 `Xcg`、超 `CL`、不收敛残差、篡改结论）全拒；
  4. **E2E-4 真实 LLM 现场回归 + Docker 冒烟**：真实 Provider 在留出 `.vsp3` 上无脚本完成设计/改型交付；隔离 Compose 跑 [smoke.sh](../../deploy/docker/smoke.sh) 与 [browser-smoke.mjs](../../deploy/docker/browser-smoke.mjs) 及 Provider 离线传统建模验证。
- **5 项静态与构建硬守卫**：`web/wasm/tests/production_guard/run.cmake`（改 WASM 边界时触发）、`web/frontend/scripts/build/check-native-modules.mjs`、`scripts/check-python-cycles.py`、`scripts/check-doc-links.py`、`agent/evals/measure_tool_schemas.py`（加 `ruff` 与前端 `typecheck / check:cycles / build`）。
