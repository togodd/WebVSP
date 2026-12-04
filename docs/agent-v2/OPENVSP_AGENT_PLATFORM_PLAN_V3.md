# WebVSP × OpenVSP Agent 平台架构审查与实施计划（v3 · 第一性原理版）

**平台目标**：打造一个通用、专业、且与 WebVSP 传统 OpenVSP 概念建模系统深度融合的工程平台。工程师在浏览器里使用真实的 OpenVSP 3.55.0（FLTK 镜像界面、3D 视口、VSPAERO 结果查看器、Pyodide Python 控制台）开展日常设计时，Agent 能读懂当前模型、选区、集合与分析结果，在隔离环境中提出可审阅、可复算、可安全合并的改型或新构型，并让所有模型、脚本与证据在传统界面与跨会话项目中完全互通。

本文件为 `docs/agent-v2/` 下**唯一权威实施路线**。Phase 0 先做**最大化减法**，彻底清除历史代码债、双轨实现、过拟合中间件、硬编码蓝图与过时文档，不留任何尾巴，再在干净骨架上从第一性原理推进 Phase 1–4。[WebVSP 模块边界](../../AGENTS.md) · [架构地图](../architecture/map.md) · [架构决策](../architecture/decisions.md)

## 一、第一性原理：平台公理与边界

1. **OpenVSP 是唯一几何与物理权威。** 实时模型归主引擎（`PROXY_TO_PTHREAD`），所有分析与候选比较绑定不可变 `.vsp3` 字节哈希；模型修改与求解输入必须经原生读回校验。
2. **两层建模收敛，绝不造第三套 DSL。** OpenVSP 原生涵盖 ~500 个 API、~30 类几何体、任意截面/子表面/参数链接/变体预设/FEA 与分析容器。任何 JSON 构型 DSL 都不可能通用，且对传统工程师是黑盒：
   - **局部修改层（`vsp_inspect` + 原子 `vsp_edit`）**：面向已有 `.vsp3` 的精确读写、参数级 Diff、可 Rebase 应用与回退；
   - **通用建模层（一等 `vsp_python` + 强读回 `vspkit`）**：面向从零构建任意拓扑、多截面放样、非传统组合与自定义参数化脚本，并与 WebVSP 传统 Python 控制台完全同源，生成即成为工程师可编辑、可复跑的 `/work/*.py` 资产。
3. **单一证据契约。** 彻底废除旧 `run_a/run_b`（`aero_result`）双轨，所有分析统一产出带 `snapshot_sha256`、有效输入、收敛残差与适用域声明的 `native_analysis_json` 不可变证据。
4. **安全协同，绝不静默覆盖手改。** 候选在数据契约上显式区分 `patch_edit`（可基于最新实时模型重演与冲突检测）和 `full_model`（另存/新开/明确整机替换）；撤回同样校验应用后是否被再次手工编辑。
5. **硬合同取代过拟合软护栏。** 后端只强执领域不变量（哈希绑定、基线一致、单位/参考量显式、不收敛不输出伪结论、资源硬上限、写前确认与持久化保护），彻底清除面向历史题库（E1–E9）的启发式流程催促代码、文本刮取 hack 与硬编码机型蓝图目录。

## 二、现有代码债与接缝审计（最大化减法依据）

审计当前代码树：`agent/backend/app/agent3/` 已膨胀至 **91 个文件 / 22,701 行**，`agent/packs/` 达 **70 个文件 / 4,929 行**，`docs/agent-v2/` 堆积了 **30 份历史计划、交接与旧证据转储**。真正阻塞产品演进的不是缺功能，而是多套并存的遗留债：

| 类别 | 已核实的历史债与缺陷 | 涉及范围 | 处置策略 |
| --- | --- | --- | --- |
| 减法 1 · 未提交的第三套建模 DSL | `assembly` JSON 构型编译器重复造轮且有损（丢失 `rpm/ct/cp`、阻断 `hinge`、硬编码覆盖 Set 3–6、schema 膨大），而 [vspkit.py](../../web/frontend/src/python/python/vspkit.py) 已原生支持上述能力与非侵入集合保留。 | 未提交的 `assembly_compiler.py`、`Assembly*` schema、`agent-assembly-native.mjs` 及对应引导。 | **Phase 0 彻底移除**；Phase 2 将已验证的物理规则沉淀回共享 `vspkit.py`。 |
| 减法 2 · 遗留 pre-`vsp_analyze` 求解与双轨比较 | `run_a/run_b`、`aero_result`、`analysis_list`/`analysis_get_run` 在前端零调用，却保留了上千行代码并在 [comparison.py](../../agent/backend/app/agent3/design/comparison.py) 产生误导 `aero_note`。 | `engineering/analysis.py`、`isolated_jobs.py`、`run_index.py`、`pitch_metrics.py`、`comparison.py` 的 `run_a/run_b` 分支、`bootstrap.py` 旧 sweep collector。 | **Phase 0 彻底删除**（仅保留公开 `/api/projects/{id}/artifacts` 与 [evidence.py](../../agent/backend/app/agent3/evidence.py) 对历史库记录的只读兼容）。 |
| 减法 3 · 1,300+ 行过拟合启发式中间件 | [langchain_engine.py](../../agent/backend/app/agent3/langchain_engine.py) 挂载了 17 层中间件，其中大量代码靠 AST 读代码检查、中英文正则扫描散文或固定流程催促来应付历史题库，开放式真实任务中易误杀。 | `progress_guard.py`、`final_verify.py`、`final_review.py`、`text_tool_calls.py`；臃肿的 `task_middleware.py` 与 `malformed_calls.py`。 | **Phase 0 彻底删除前 4 个文件**，把 `task_middleware` 缩为极简硬预算守卫、`malformed_calls` 缩为最小参数解析报错；保留真正保护持久化的 `workspace_save_guard.py`。 |
| 减法 4 · 重复概念工具与硬编码机型蓝图/Trait 体系 | `flight_mechanics` 并存新旧多套重复动作；`agent/packs/blueprints/`（`f16-like`/`j20-like` 等 8 份）与 `agent/packs/traits/`（9 套 YAML 规则）前端零调用，背离“原生通用建模、不穷举机型目录”的第一性原理。 | `concept_tools.py`、`tail_sizing.py` 重复动作、`evidence_verify`；`agent/packs/blueprints/`、`agent/packs/traits/`、`agent/packs/registry.py`、`trait_checks.py`、`pack.catalog`/`pack.load`。 | **Phase 0 彻底删除**；保留有真实工程溯源价值的 `agent/packs/priors/`（物性先验数据卡）与 `app/engineering/` 纯物理库，由统一的 `flight_mechanics(action="physics")` 与 `knowledge(action="kb_search")` 服务。 |
| 减法 5 · 过时历史文档与失效旧单测 | `docs/agent-v2/` 堆积 29 份过时计划、阶段交接与旧 JSON 转储；大量旧单测仅验证上述待删内部实现。 | `docs/agent-v2/` 除本文外全部历史文件；对应已删模块的内部单测。 | **Phase 0 彻底删除**，同步清理 `AGENTS.md`、`docs/architecture/` 与 `agent/skills/` 中失效链接与旧工具引用，绝不留兼容垫片。 |
| 关键产品缺陷（P0） | ① [candidateApply.ts](../../web/frontend/src/agent/candidateApply.ts) 点击时刻捕获实时字节，会静默覆盖中途手改；② [sweep_comparison.py](../../agent/backend/app/agent3/sweep_comparison.py) 未在 `RefFlag=0` 下排除候选随机 `WingID`，且 [evidence_comparison.py](../../agent/backend/app/agent3/design/evidence_comparison.py) 漏映射 `residual`；③ 传统界面与 Agent 在上下文（[browserContext.ts](../../web/frontend/src/agent/workbench/browserContext.ts)）、ADB 查看器（[aeroViewer.ts](../../web/frontend/src/agent/workbench/aeroViewer.ts)）与 Python 控制台（[python_tool.py](../../agent/backend/app/agent3/design/python_tool.py)）上三条接缝割裂。 | 比较引擎与 NACA 校验在 Phase 0 立即修清；UI/传统界面三条接缝在 Phase 1–2 一次性打通。 | 零历史包袱上阵，每个模块职责单一、边界清晰。 |

## 三、目标架构

```mermaid
flowchart TB
  subgraph UI["WebVSP 传统界面（FLTK Mirror + 3D Viewport + ADB Viewer + Python Console）"]
    Live["OpenVSP WASM 主引擎（实时权威）"]
    Ctx["统一实时上下文（选区 / 路径 / 脏状态 / 命名集合 / 活跃结果）"]
    Apply["统一应用桥：patch_edit（Rebase与冲突检测）或 full_model（新开/另存/显式替换）"]
    PyCon["Python Console（共享 /work 与 vspkit）"]
  end

  subgraph Exec["统一隔离执行层（默认 Browser WASM Worker，可扩展 Headless Native Worker）"]
    Inspect["原生发现：树 / 参数 / 截面 / 集合 / 舵面 / 容器 / API自省"]
    Edit["原子编辑层：vsp_edit（确定性操作序列 + 参数Diff）"]
    Py["通用建模层：vsp_python + 强读回 vspkit"]
    Solve["原生分析层：GUI配置捕获 / 显式覆写 → 不可变证据"]
  end

  subgraph Core["极简 Agent 后端（薄编排 + 硬不变量）"]
    Compare["单一 evidence 对比引擎"]
    Ledger["Project 级工程账本（约束 / 基线 / 失效DAG，跨会话持久）"]
    Agent["薄 Agent 编排（意图 / 方案 / 解释，无过拟合中间件）"]
  end

  UI <--> Exec
  Exec <--> Core
  PyCon -. "同源脚本互通" .- Py
```

## 四、五阶段实施顺序（先彻底清零债务，再自底向上构建）

每阶段默认新增单元测试数为 0（仅在端到端无法稳定覆盖的纯函数/安全边界保留最小定向自检），优先用真实工程工作流与反事实破坏验证。

| 阶段 | 核心目标 | 做什么 | 可观察准出条件 |
| --- | --- | --- | --- |
| **Phase 0 · 彻底清债与轻盈基线** | **最大化做减法，不留任何历史尾巴**，同时修清比较引擎 P0 Bug | ① 彻底执行第二节「减法 1–5」：清除未提交 `assembly` DSL、遗留 `run_a/aero_result` 求解与比较栈、4 个过拟合中间件并大幅瘦身 `task_middleware`/`malformed_calls`、重复概念工具、8 份硬编码蓝图与 9 套 Trait Pack、29 份过时 `docs/agent-v2` 文档与对应失效单测；<br>② 同步清理 `agent/skills/`、`agent_context.py`、`toolTrail.ts`、`AGENTS.md` 中的过时引用；<br>③ 修清 `sweep_comparison.py`（`RefFlag=0` 下忽略 `WingID` 并列差异键）、`evidence_comparison.py`（映射 `residual` 及稳定性 `WingID`）、`_naca_code`（兼容 `naca4:`）与 `platform_metrics.py`（拒绝伪通过比较）；<br>④ 保留已验证底座（CI 分流、`liveUpdate`、`already_at_value`、`WakeNumIter <= 64`、S1 防篡改、`packs/priors/`）。 | 仓库中零 `assembly` / `run_a` / `pack.load` / `progress_guard` / `final_verify` / 硬编码蓝图残留；工具数与 Schema 字节显著下降且 `unavailable_actions=[]`；用真实冻结扫角离线验证 `α=3°` 可比较且残差非空、改 `Xcg` 或超 `CL` 覆盖准确拒绝；`ruff`、前后端构建、保留测试、`check-doc-links.py` 全绿并形成干净提交。 |
| **Phase 1 · 传统界面 × Agent 双向深度融合** | 打通最高频日常闭环：**已有 `.vsp3` ⇄ 传统手改/点选 ⇄ Agent 问答与局部改型 ⇄ 安全应用/撤回 ⇄ 原生 3D 结果查看** | ① 扩展 [browserContext.ts](../../web/frontend/src/agent/workbench/browserContext.ts)：传入工作区路径、未保存脏标记、命名集合与活跃 ADB 查看器摘要；<br>② 统一 [candidateApply.ts](../../web/frontend/src/agent/candidateApply.ts) 与 [designBridge.ts](../../web/frontend/src/agent/designBridge.ts)：显式区分 `patch_edit`（中途手改时报错冲突并支持在最新模型上 Rebase 预览再应用）与 `full_model`（新开/另存/显式替换），撤回校验应用后是否被再次手改；<br>③ 接通传统 VSPAERO 配置捕获/显式覆写、启动前读回成员与参考量、以及交付卡一键打开原生 3D ADB 查看器（[aeroViewer.ts](../../web/frontend/src/agent/workbench/aeroViewer.ts)）；<br>④ 明确浏览器断连/刷新时的隔离作业恢复状态。 | 在真实浏览器打开含多截面、同名件与既有集合的 `.vsp3`：① 传统界面点选并手改后问 Agent，只读零副作用；② Agent 提 `patch_edit` 后用户手改另一处，点击应用拒绝静默覆盖、经 Rebase 预览成功应用，撤回识别后续手改；③ 改前/改后在统一试验配置下完成原生分析并可在原生 3D 查看器打开；④ Docker 同源部署下刷新/重启可回读项目与证据。 |
| **Phase 2 · 通用建模双层收敛（原子 Patch + 一等 `vspkit`）** | 实现不限拓扑的通用建模，且 Agent 产出与传统 Python 控制台 100% 同源互通 | ① 增强 [vspkit.py](../../web/frontend/src/python/python/vspkit.py)：补齐可选 `parent`、`projected_span` 精确缩尺、垂尾自动关对称、`add_hinge`/`add_duct`/`add_conformal` 原语与严格读回，确保不侵占已有项目集合；<br>② 在 `vsp_inspect` 暴露轻量 `vspkit`/原生 API 与参数元信息自省，根治模型猜名；<br>③ [TurnDeliverableCard.tsx](../../web/frontend/src/agent/workbench/TurnDeliverableCard.tsx) 增加「在传统 Python 控制台打开 / 保存为 `/work/*.py`」联动；<br>④ 补齐高频原子编辑（`ParmLink`、截面编辑、非侵入集合管理）。 | ① 留出非传统自由组合构型（机身+主翼+倾转铰链+升力/巡航桨）由 `vsp_python`/`vspkit` 从零建成，脚本可直接送入传统 Python 控制台 100% 复现同一冻结 `.vsp3`；② 在已有模型上追加部件不破坏原集合、原参数与原链接；③ 独立引擎复开 + 解析/物理基准验收通过。 |
| **Phase 3 · Project 级工程账本与失效复算** | 把单次分析升级为跨会话、可审计的工程决策系统 | ① 新建 **Project 级 Design Ledger**（跨会话持久）：记录真实需求/约束（量纲、工况、上下限、实算值、余量、`pass/fail/stale/unverified`）与证据依赖 DAG（绑定快照哈希、载荷/工况与方法版本）；<br>② 改载荷、几何或工况后，自动将受影响约束标为 `stale`，未受影响证据继续复用；未验证/过期硬约束阻止“无条件推荐”；<br>③ 工作台提供轻量约束面板，新开线程直接继承项目账本，并彻底瘦身旧线程级 `task_state.py`。 | 在真实项目中锁定 3–4 条真实硬约束：修改载荷或翼面参数后，受影响项自动变 `stale`、无关证据保持有效；新开对话线程读取项目账本完成复算；第二位工程师独立复开项目并复算余量。 |
| **Phase 4 · 有边界探索与执行端演进** | 仅在真实试点证明净收益后，扩展多候选探索与可选离线算力 | ① 复用 Phase 1–3 的 `vsp_edit`/`vspkit` 参数化脚本、单一对比引擎与工程账本，支持有限设计变量、物理上下界、批量缓存与断点续跑的小规模多候选权衡；<br>② 抽离 `EngineExecutor` 协议：若试点证实多点 DOE 超出单标签页 WASM 内存/保活边界，再接入同版本无头原生 OpenVSP Worker（共享同一证据契约）。 | 对比「人工基线」与「人机协同」在同等改型/双方案权衡任务下的总耗时、返工、独立复开通过率与结论正确率；所有推荐候选均可单点复开与独立复算。 |

## 五、科学验收、Docker 持续验证与停止条件

- **三类独立真值**：几何/质量用解析基准 + 独立原生引擎复开；气动/物理用独立复算 + 收敛残差与适用域显式声明；协同/安全用反事实破坏测试（中途手改冲突、篡改参考量/`Xcg`、超升力覆盖、篡改错误结论），必须准确拒绝或掉分。
- **区分准出与诊断**：发布准出只看工程有效性（可继续编辑、数值可复算、拒绝正确、不丢手改、重启可恢复）；轮次/耗时/Token/工具错误率作诊断信号，用于优化工具契约而非堆叠 prompt 补丁。
- **Docker 全程随行**：从 Phase 1 起，在隔离 Compose 项目与临时数据目录运行 [smoke.sh](../../deploy/docker/smoke.sh) / [browser-smoke.mjs](../../deploy/docker/browser-smoke.mjs) 及该阶段核心工作流，验证同源入口、重启恢复与 Provider 离线时传统建模独立可用，同时保持 [Pages 工作流](../../.github/workflows/pages.yml) 独立建模不受影响。
- **停止条件**：Phase 0 必须做到零残留债务再进 Phase 1；Phase 1 若仍存在静默覆盖手改或无法复开的问题，不得提前进入 Phase 2/3。
