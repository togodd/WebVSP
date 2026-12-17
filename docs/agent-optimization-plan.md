# WebVSP 飞行器概念设计 Agent 迭代优化计划（v2 — 工程师观察驱动版）

本文档综合了对线上实例 `http://localhost:8090/` 真实运行轨迹的四层源码调研与独立 Plan Review 意见，确立以**真实总体工程师实操循环**为核心的 4 阶段优化路线。

---

## 1. 目标、硬性不变量与追踪指标

### 1.1 第一性原理目标

把 WebVSP 的飞行器概念设计 Agent（在 `http://localhost:8090/` 上使用 `opencode / deepseek-v4.1-flash`）打磨为真正**可用、好用、快准稳**的通用飞行器概念设计助手，覆盖五大核心工程场景：

- **现有模型专业 Review（B2）**：快速读懂模型几何、装配、重心与气动状态，准确指出缺陷且零低级报错、不擅自修改原模型。
- **常规固定翼无人机从零闭环（B1）**：从需求到合理 3D 参数化模型、三视图与装配审计、质量/重心/零升阻力/极曲线/静稳校核、自主迭代修正，交付可重新打开并继续编辑的 `.vsp3`。
- **飞翼（Flying Wing / BWB，B3）**：多段翼、反弯翼型、翼梢小翼/端板、升降副翼（elevon）与无尾构型质量/气动配平闭环。
- **尾座 VTOL（B4）**：涵道风扇尾座（V-BAT 类）与双桨飞翼尾座类，兼顾轴对称舵面/推力面建模、悬停—过渡概念估算与巡航原生求解的诚实分层。
- **复杂构型增量改型与人机视口协作（B5）**：多段翼/短舱挂架改型、STEP AP203 导出、运行期间视口交互无冲突、审批 3D 预览与就地应用（带 Undo）、气动面板实时对齐。

### 1.2 不可违背的 4 条硬性不变量与架构红线

严格遵守 [AGENTS.md](../AGENTS.md) 与 [agent-baseline.md](architecture/agent-baseline.md)：

1. **不破坏用户已有模型和编辑**：所有实测严格隔离在一次性项目（如 `[ITER-BENCH]`）内并在结束后清理，绝不修改用户项目与网关密钥；已有用户编辑时严格保留人工审批。
2. **不伪造工程结论**：严格区分探索性估算（`exploratory`，如悬停/过渡估算、粗收敛求解）与原生达标验证（`verified`）；**求解收敛、静稳定性（SM）与配平能力（trim）必须分开报告**，不混为一谈。
3. **声称交付的文件必须能够独立重开**：交付的 `.vsp3` / `.stp` 必须经独立干净的 WASM（复用 [reopenInFreshWasm](../web/frontend/scripts/e2e/_helpers.mjs)）或原生 OpenVSP 重开核验关键尺寸与完整性。
4. **能力改进必须经真实模型验证**：每次优化必须用 `opencode / deepseek-v4.1-flash` 跑真实任务复测对比，不以 mock 或单测替代真实模型行为。

架构红线：禁止自然语言正则监控、禁止面向具体测试机型过拟合、保持 Prompt 与 Schema 精简、兼容 Win7 Chrome 109 与公开 HTTP / `.vsp3` 契约、仅本地小步提交（不 `git push`）。

### 1.3 每轮实测追踪的 5 项核心指标

取消机械的一刀切硬门禁，改为每轮实测持续追踪 5 项指标（并记录于 `.audit/agent-opt-trail.tsv`）：

| 指标 | 优化方向（参考目标） |
| --- | --- |
| **任务完成质量** | 真实解决用户问题、几何/物理自洽、零假阳性/假阴性误导 |
| **首个有效结果耗时** | 尽快让用户看到准确体检结论或可浏览的 3D 飞机 |
| **总耗时** | 持续压降（如 B2 参考目标 `< 90s`、B1 参考目标 `< 180s`） |
| **无效工具调用与报错次数** | 消除重复冻结、API 踩坑、假阳性排查（趋近 0） |
| **实际 Token 消耗** | 压降冗余回包与无效推理轮次（同步关注缓存命中率） |

---

## 2. 工程师观察驱动的核心循环

**从第一天、第一次改动开始就用真实模型实测驱动，不先搭完庞大基础设施再上机：**

> 给 Agent 一个真实任务（`http://localhost:8090/` + `opencode / deepseek-v4.1-flash` + 一次性项目）→ 观察真实 Trace、3D 渲染与重开结果 → 找到最浪费时间或最易出错的一步 → 做最小全栈根因修复 + 回归测试 → 小步本地提交并重部署 `8090` → 重跑同一任务验证是否真变好。

每轮日常改动先跑相关单测与 `check-contracts.py` 快速闭环；每个 Phase 收口前跑全量后端/前端门禁、Chrome 109 产物审计与 `deploy/docker/smoke.sh`。

---

## 3. 四阶段实施路线

### 准备阶段（Phase 0）：基线提交与最小实测脚本

1. **锁定全功能单镜像基线**：提交工作区已验证的单镜像打包改动（`Dockerfile`、`deploy/docker/*`、`compose.yaml`、`test_docker_supervisor.py` 等）到本地 `main`。
2. **最小实测驱动脚本**：在对话 `scratch/` 中编写轻量端到端实测脚本（连接 `http://127.0.0.1:8090` + Playwright 无头 Chromium 绑定 `/ws/host` + 复用 [reopenInFreshWasm](../web/frontend/scripts/e2e/_helpers.mjs)，自动创建并清理 `[ITER-BENCH]`），记录每轮 5 项指标与关键缺陷。
3. **对比 `deepseek-v4.1-flash` 档位**：在真实 B2 任务上先对比 `default` 与 `low` 推理档位（结合质量、耗时、Token），按实测确定后续默认档位。

---

### Phase 1：先让 Agent 看懂飞机（主攻 B2：现有模型专业 Review）

固定输入一架含典型缺陷的基准模型（悬空尾翼、载荷舱侧突、静不稳定、质量集遗漏），用最小轮次让 Agent 做到像资深工程师一样准确、快速 Review。

**优先根因修复**：
1. **统一翼面截面与翼段语义 + 增强 `vsp_inspect`**：
   - 在 [ops_inspect.py](../agent/native_worker/ops_inspect.py) 与浏览器端 [engineeringBridge.ts](../web/frontend/src/agent/engineeringBridge.ts) 中严格区分 `sections`（含真实翼根截面 `XSec_0` 的翼型与扭转）与 `panels`（从 `XSec_1` 开始的真实翼段：展长、根/梢弦、后掠、上反），杜绝把 `XSec_0` 误判为翼面畸变；
   - `_bbox(gid)` 合并全部对称镜像曲面（`GetTotalNumSurfs`）；机身 `sections` 补齐 `XLocPercent/YLocPercent/ZLocPercent` 位置；
   - 在 [vspkit_inspect.py](../web/frontend/src/python/python/vspkit_inspect.py) 补齐 `vk.inspect_model()` 一跳体检原语，减少模型手写底层 SWIG 遍历。
2. **修复装配与渲染审计的假阳性与假阴性**：
   - 修改 [render_audit.py](../agent/native_worker/render_audit.py) 与 [render_tool.py](../agent/backend/app/agent3/design/render_tool.py)：统一 `contact_tol` 与间隙判定（不再出现 2cm 合并成 1 组或 5cm 同时报 2 组又报 `contact` 的矛盾）；将 `len(assembly_groups) > 1` 明确标为顶层断脱告警；排除 `PROP`/`DISK` 桨叶离散根部导致的假阳性 `floating_seam`；取消 `len(parts) > 16` 静默跳过 `seam_audit`。
3. **修复质量集与 CG 传递断层（提前至 Phase 1）**：
   - 修复 [python_tool.py](../agent/backend/app/agent3/design/python_tool.py) `compact_python_data()` 丢弃 `sets` 的问题（`vk.finalize_aircraft()` 与 `vk.model_summary()` 已返回 `sets`），并在 `snapshot_unchanged=True` 的只读 Python 执行中剥离冗余样板回包（瘦身 ~6.5 KB/次）；
   - 修复 [analysis_tool.py](../agent/backend/app/agent3/design/analysis_tool.py)：在 Phase-1 `comp_mass` 检出遗漏外部/内部 `PointMass`（`excluded_point_mass_geoms`）时，在 Phase-2 注入 CG **之前**就自动或显式阻断错误 CG 流入 `vspaero_sweep`/`vspaero_stability`；
   - 修复 [measurements.py](../agent/backend/app/agent3/analysis/measurements.py) 与 [buildup.py](../agent/backend/app/agent3/analysis/buildup.py)：分离求解收敛性（`GRADE_STANDARD` 才标 `verified`，`GRADE_COARSE` 标 `exploratory`）与静稳定性判定（不再把 `SM < 0` 或粗收敛笼统标成 `pass`）。
4. **显式冻结复用 + 修复 SWIG/API 报错陷阱**：
   - 在工具返回与描述中引导「一次冻结 `vsp_inspect(snapshot_ref='live')`，后续 `vsp_render`/`vsp_analyze`/`run_python` 显式复用返回的 `candidate_ref`」（暂不做可能读到过期原生状态的透明 `live` 缓存）；
   - 修复 [ops_model.py](../agent/native_worker/ops_model.py)（SWIG `vsp.vec3d` 可迭代/索引、`GetUWTess01` 2/4 参兼容、内联代码不再谎报 `fs_write(action='edit')`、`solver_log_tail` 透出、`parameter_readback` 补齐）与 [vspkit_inspect.py](../web/frontend/src/python/python/vspkit_inspect.py)（`api_hint` 修复单字母误匹配并覆盖 `ValueError`/缺位置参数）。
5. **实测复跑 B2**（`default` vs `low`），观察剩余困惑点并迭代收口。

---

### Phase 2：让 Agent 独立完成一架合理的飞机（主攻 B1：固定翼无人机从零设计）

目标：用户给出需求（例如翼展 14m、展弦比 10 的电动固定翼无人机）后，Agent 能一次建成装配完好、气动与静稳合理、上屏后独立重开一致的 `.vsp3`。

**优先根因修复**：
1. **修复建模与 Sizing 闭环摩擦**：
   - [vspkit_assemblies.py](../web/frontend/src/python/python/vspkit_assemblies.py)：`add_tail_assembly` 兼容 `name` 首参与 `kind` 首参以及常用分立参数别名，理顺 `h_tail` 展长语义；`finalize_aircraft` 补充 `cg_mac_fraction` 与 `Vh`/`Vv` 确定性几何自检（无尾构型不报假告警）。
   - 为 `run_python(runtime="vsp")` 增加可选只读 `params_path`（将 `/work/*.json` 注入 `PARAMS`），打通 `aerolib → vspkit` 参数传递。
2. **修复 `vsp_analyze` 常见失败与误用**：
   - [ops_vspaero.py](../agent/native_worker/ops_vspaero.py) / [analysis_options.py](../agent/backend/app/agent3/design/analysis_options.py)：支持多舵面模型的俯仰单组配平（解决 `vspaero -trim` >1 控制组必败）；`parasite_drag` 默认排除 `Packaging`/`Negative_Volume`；`comp_mass` 仅检测到默认 `Density=1.0` 且无 `PointMass` 时给出显式提醒；改进 `_bound_digest` 防止大结果被整块抹空。
3. **精简关键 Schema / Prompt / Skills 矛盾**：
   - 清理 `agent/skills/*/references/*.md` 中与后端实际行为矛盾的旧配方；给 `vsp_inspect.include` 和 `LiveRead.version` 补清晰说明；在 `SYSTEM_PROMPT` 内联最核心的极简 `vspkit`/`vsp_analyze` 规范速查，减少冷启动盲目 `fs_read`；修复 `probe_streaming_tool_call` `max_tokens=256` 误伤思考模型。
4. **打通交付上屏与独立重开核验**：
   - 空画布首次交付顺畅上屏，使用 [reopenInFreshWasm](../web/frontend/scripts/e2e/_helpers.mjs) 独立重开保存的 `.vsp3`，核验翼展、展弦比、装配无悬空、质量/重心与气动证据一致性。
5. **实测复跑 B1**，观察 Agent 是否能根据分析结果主动调优构型（例如修补静稳/重心），迭代至满意。

---

### Phase 3：扩展飞翼、尾座与复杂构型（主攻 B3、B4 与复杂构型）

**原则：不为每种机型造专用僵化套路，而是先让真实 `deepseek-v4.1-flash` 动手建构，观察真实失败并抽象通用几何/物理原语。**

已知必修的通用缺陷（并按实测继续补齐）：
1. **飞翼 / BWB / 多段翼通用原语（B3）**：
   - 修复 [vspkit_catalog.py](../web/frontend/src/python/python/vspkit_catalog.py) 中 `_wing_tip`（支持多段翼累加/曲面求值而非仅读 `XSec_1`）、`add_winglet`（修复 `relative_dihedral` 116° 折翼与 `toe_out_deg`）及 [vspkit.py](../web/frontend/src/python/python/vspkit.py) 导出缺失的 6 个公开构造器；
   - 实测带反弯翼型、扭转、融合小翼/端板与升降副翼（elevon）的无尾飞翼从零建模与 VSPAERO 配平/静稳校核。
2. **尾座 VTOL 通用原语（B4，涵道尾座 + 双桨飞翼尾座）**：
   - 修复 [vspkit_assemblies.py](../web/frontend/src/python/python/vspkit_assemblies.py) `_stored_mass_cg_readback` 正确计入 `Sym_Rot_N` 轴对称复制件（如十字滑流舵面）与父级旋转；
   - 完善 [taxonomy.py](../agent/backend/app/engineering/taxonomy.py) / [transition.py](../agent/backend/app/engineering/transition.py) 使涵道尾座（V-BAT 类）与明桨双桨飞翼尾座均能合理建模与估算，并**明确区分悬停/过渡概念估算（`exploratory`）与巡航原生 VSPAERO 求解（`verified`）**。
3. **复杂双发 / 短舱挂架通用原语**：
   - 修复 [vspkit_catalog.py](../web/frontend/src/python/python/vspkit_catalog.py) `add_turbofan_nacelle_pylon`（半径误传全径导致短舱直径 0.5×、挂架 `sym="xz"` 高度 0.5×）、`add_standard_payload` 挂架折半与被忽略的 `parent` 参数；
   - 实测 STEP AP203 导出与 `ISO-10303-21` 校验。

---

### Phase 4：人机协作体验与实测性能收口（主攻 B5 与真实瓶颈）

按实测中真实影响工程师体验的优先级集中收口（小阻断问题可在前面阶段顺手修复）：

1. **Copilot 交互与视口协作（B5）**：
   - 修复 `deepseek-v4.1-flash` 推理块实时渲染两遍（[streaming.ts](../web/frontend/src/agent/workbench/streaming.ts)）；
   - 修复关闭渲染大图/退出框选按 `Esc` 误杀正在运行的 Agent（[Composer.tsx](../web/frontend/src/features/copilot/Composer.tsx) / [RenderImageLightbox.tsx](../web/frontend/src/features/copilot/RenderImageLightbox.tsx)）；
   - 审批提交携带 `browser_session_id` 防刷新断联（[contractAdapter.ts](../web/frontend/src/kernel/transport/contractAdapter.ts) / [threads.py](../agent/backend/app/agent3/routes/threads.py)），审批卡支持先 3D 预览再就地应用（带 Undo），修复 `apply_live` / 打开后 [AeroPerformancePane.tsx](../web/frontend/src/features/engineering-deck/AeroPerformancePane.tsx) `Stale`；
   - 实测运行期间用户点选零件/切线框是否仍触发 `STALE_MODEL`：若复现，则按最小改动统一 `BridgeScheduler`/`runWithApplyTransaction` 锁、改用原子 `agentGeometryInspectV1`，必要时再在 Docker `emscripten/emsdk:6.0.12` 中拆分 C++ WASM `g_ModelRev` 与 `g_UiRev` 并验证（保留上一版 Docker 镜像标签作为回滚手段，不依赖 `.gitignore` 忽略的 `public/wasm/`）。
2. **长程可观测性与实测瓶颈**：
   - 将 `tool_progress` 改为临时 SSE 防止挤爆 600 条历史尾；原生求解接入实时进度；修复轮次折叠后渲染图与部分批量失败展示；
   - 依据 Phase 1–3 实测数据，仅对**实测仍构成瓶颈**的项（如多轮改型中的 `context_assembler.py` KV 缓存失效、渲染图体积、`copilot.css` 窄栏与 Chrome 109 细节）实施精准优化。

---

## 4. 风险与回滚策略

| 风险点 | 实际有效的缓解与回滚策略 |
| --- | --- |
| **WASM 重编或前端变更回归** | 重编前先为当前可用容器镜像打备份标签（如 `webvsp:baseline`）；任何前端修改均需通过 `vitest` + `vite build` + Chrome 109 产物静态阻断审计；WASM 修改需通过 `vsp_wasm_smoke` 与 `browser-smoke.mjs`。 |
| **公开 API 或旧库兼容性回归** | 保持所有公开路由签名与 `.vsp3` 兼容，每个 Phase 收口跑全量 `pytest`、`check-contracts.py`、`check-python-cycles.py` 与 `deploy/docker/smoke.sh`。 |
| **实测污染用户部署数据** | 严格在一次性 `[ITER-BENCH]` 项目内实验并在阶段收口与最终交付时清理，绝不修改或删除用户项目和 `opencode` 网关密钥。 |
| **外部网关波动或限流** | 评测脚本保留原始 Trace 与请求耗时，结论基于真实观察和对照复测。 |
