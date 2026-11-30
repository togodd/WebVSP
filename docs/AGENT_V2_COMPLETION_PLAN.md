## 二、新的详细执行 Plan（P1–P4：从当前代码直达完整交付）

此文件保留前轮批准的 P1–P4 历史方案。当前执行依据为
[五阶段优化计划](agent-v2/OPTIMIZATION_EXECUTION.md)，实际验收以
[最新实验报告](agent-v2/FINAL_REPORT.md) 为准；下文的目标数量不代表当前实现。

底层最硬的骨头（无头 `vsp_worker`、双池三车道、同源 CSP 温热 Pyodide+SciPy 沙箱、10 类原生分析与 `-stab`、四视图渲染、多航段 MTOW + 6-DOF 模态 + 真实控制面配平）**已经打通并实测通过**。

接下来的工作**不需要推倒重来**，而是按 **4 个精准、原子、可验收的阶段（P1 → P4）** 完成“缺陷修补 → 工具大收敛与编排瘦身 → 物理审校自修闭环 → 12 用例基准验收与生产部署”：

---

### Phase 1（P1）：M4 收口提交 + M2/M3/M4 高价值缺口补齐（预计 3 commits）

> **目标**：把当前散落的 M4 成果安全落盘提交，并把上面 Review 查出的 M2/M3/M4 关键硬伤一次性修干净，形成高质量的“能力底座冻结版”。

1. **P1.1 · M4 验证收口与干净提交（Commit 1）**
   - 运行 [verify_native_studies.py](../agent/evals/verify_native_studies.py) 消费 `/tmp/webvsp-m4-studies.json`，产出正式归档证据 `docs/agent-v2/m4-studies.json`；
   - 验证 `agent` Docker 镜像随 `pyproject.toml` + `uv.lock`（新增 `numpy`）构建通过；
   - 更新 [AGENT_V2_PROGRESS.md](../docs/AGENT_V2_PROGRESS.md) 并完整提交 M4 改动（含所有测试）。

2. **P1.2 · 补齐 M2/M4 原生建模、求解与约束缺口（Commit 2）**
   - **舵面增益显式化**（[nativeOperations.ts](../web/frontend/src/agent/isolated/nativeOperations.ts) & [operation_schemas.py](../agent/backend/app/agent3/design/operation_schemas.py)）：为 `add_control_surface` 增加 `deflection_mode: "symmetric" | "antisymmetric" | "custom"`（自动配置对应控制面组的 `Surf_*_Gain` 为全 `+1` 或左右 `+1/-1` 并回读验证），彻底解决镜像舵面俯仰/滚转极性歧义；
   - **合并并完善翼型原语**：统一 `set_airfoil`（支持 `naca4`、`naca5` 含 5 位反弯码 `XS_FIVE_DIGIT_MOD` 或原生支持校验、`six_series`、`cst`、`biconvex`、`wedge`、`coordinates`），消除 `set_airfoil` / `set_airfoil_profile` 分裂；
   - **补齐通用约束与优化器能力**：
     - 升级 [conceptual.py](../agent/backend/app/engineering/conceptual.py) 的约束分析：支持**多高度/多重量分数**固定翼约束（失速、巡航、爬升、盘旋、起飞/着陆）以及 **VTOL/eVTOL 悬停桨盘载荷、单旋翼失效（OEI）功率裕度与过渡走廊筛选**；
     - 升级 [study_tool.py](../agent/backend/app/agent3/design/study_tool.py)：`vsp_trim_solve` 支持显式覆盖 `MachStart/Vinf/Rho/Xcg` 并在仅变 `alpha` 时跳过重复 `VSPAEROComputeGeometry` 提速；`vsp_design_study` 新增支持 `static_margin`（来自两迎角差分或 `-stab`）及几何尺寸目标（`TotalArea`/`TotalSpan`）；
     - 精简 `vsp_mission` 的 JSON Schema（从 **8,247 B 压到 ≤3,000 B**，去除冗余嵌套描述与重复字段）。
   - **补齐 M2 独立真值校验**：新增 `agent/evals/verify_m2_truth.py`，用解析解验证 `CompGeom/MassProps`（球体）、`ParasiteDrag`（平板/高细长比等效体）、`WaveDrag`（Sears-Haack 旋转体）、`VSPAERO`（有限展长薄翼升力线斜率与 `-stab` 差分一致性），结果归档至 `docs/agent-v2/m2-truth.json`。

3. **P1.3 · 修复 M3 四视图可读性与工程图表/审批体验（Commit 3）**
   - **修复 [renderEngineeringViews.ts](../web/frontend/src/viewport/renderEngineeringViews.ts)**：
     - `CG` / `NP` 标注实现自动防碰撞偏移 + 引出线（Leader Line），彻底解决标签重叠；
     - 每个子图左下角绘制 `+X/+Y/+Z` 坐标方向标，俯视图统一机头朝左或朝上并在角标明示；
     - 按几何部件分配可区分色板并附简明图例。
   - **升级 [EngineeringEvidence.tsx](../web/frontend/src/agent/workbench/EngineeringEvidence.tsx) 与 [CandidateApproval.tsx](../web/frontend/src/agent/workbench/CandidateApproval.tsx)**：
     - 支持多标签原生工程图（`CL-α`、阻力极曲线 `CD-CL`、俯仰力矩 `Cm-α`、基于 `.lod` 的展向升力分布 `Cl(y)`、任务质量分解柱状图）；
     - `CandidateView` 支持 Base 半透明线框 + Candidate 实体叠加；审批卡补充气动/质量/操稳指标前后 Diff；
     - 将视觉回传逻辑接入 Provider 能力标记（同时保留 `WEBVSP_AGENT_VISION` 覆盖开关），补齐 ADB 查看器与审批卡全链路浏览器 e2e。

- **P1 出口门禁**：`m2-truth.json`、`m4-studies.json` 归档通过；重拍 `m3-four-views.png` 人工核验零标签重叠；全量前后端单测与 M3 UI e2e 全绿。

---

### Phase 2（P2）：61 → 18 工具大收敛、编排瘦身与 Prompt/Skills 重构（预计 3 commits）

> **目标**：把当前臃肿且对 LLM 半隐身的 **61 个工具（73 KB）** 彻底收敛为 **18 个正交、常驻、低开销工具（≤24 KB 全量 Schema）**，让模型能够毫不费力地调度全部 M0–M4 原生能力。

1. **P2.1 · 18 工具正交收敛与旧工具下线（Commit 4）**
   - 严格保持 `AGENTS.md` 持久化兼容契约（保留历史 SQLite 表、旧 Artifact 只读解码器与公开 REST 路由），但在**模型绑定注册表**中彻底收束为 18 个工具（旧工具名通过迁移测试清理，不再向 LLM 注入）：

| 分组 | 收敛后的 18 个工具 | 合并/替代的旧工具（原 61 个） | 审批策略 |
| --- | --- | --- | --- |
| **探查与视觉 (3)** | `vsp_inspect` | `model_inspect` + `geometry_inspect` + `design_candidate_inspect` + `design_candidate_list` + `asset.list` | 免审批 |
| | `vsp_render_views` | 保留并升级（支持 live/candidate + 几何健康摘要） | 免审批 |
| | `vsp_compare` | `design_candidate_compare`（扩展支持对比 `vsp_analyze`/`comp_mass`/`-stab`/`mission` 回执） | 免审批 |
| **原生建模与寻优 (4)** | `vsp_base` | `design_new_base` + `design_snapshot` | 免审批 |
| | `vsp_design` | `design_candidate_create` + `design_component_edit`（合并去重省 ~5 KB！） | 免审批 |
| | `vsp_python` | 隔离同源温热 OpenVSP + NumPy + SciPy 沙箱（保留 M1 实现） | 免审批 |
| | `vsp_design_study` | 隔离参数扫描 / 目标反解 / 有界气动与静裕度寻优（保留 M4 升级版） | 免审批 |
| **原生求解与配平 (3)** | `vsp_analyze` | `vsp_analyze` + `analysis_submit` + `design_candidate_analyze` + `geometry_comp_mass` + `stability_trim` + `vsp_dynamic_modes`（按 `analysis` 枚举统一分派，默认内联返回） | 免审批 |
| | `vsp_trim_solve` | 隔离控制面真实配平求解器（保留 M4 升级版） | 免审批 |
| | `vsp_job_control` | `analysis_get_run` + `analysis_list` + `analysis_cancel`（取消免审批） | 免审批 |
| **通用总体设计 (3)** | `aircraft_sizing` | `constraint_analysis` + `vsp_mission` + `sizing_estimate_general` + `sizing.estimate` + `performance.evaluate` + `tail_sizing` + `engineering_prior_catalog`（统一按 `mode: constraints\|mission\|tail\|priors` 路由，Schema 从 19.5 KB 压至 ≤4 KB） | 免审批 |
| | `atmosphere` | 保留（ISA 与飞行状态） | 免审批 |
| | `calculate` | 保留（多行确定性科学计算器，优化报错提示） | 免审批 |
| **实时变更与工作区 (3)** | `vsp_apply_live` | `design_candidate_apply` + `model_open` | **强制 HITL 审批** |
| | `workspace_io` | `workspace_list` + `workspace_read` + `workspace_mkdir` + `workspace_save_candidate` + `workspace_write_text` + `operation_get_receipt` | 读/新建免审批；**`overwrite=True` 强制 HITL** |
| | `workspace_manage` | `workspace_plan_change` + `workspace_apply_change` + `workspace_restore`（+ 显式独立受控的实时 `vsp_live_python` 开关） | **变更类全部强制 HITL** |
| **任务、知识与交互 (2)** | `knowledge_skill` | `kb.search` + `skill.list` + `skill.load` + `skill.run` + `memory.propose` | 读免审批；`skill.run`/`memory.propose` HITL |
| | `task_workbench` + `ask_user` | `task_context` + `task_update` + `task_budget` + `artifact_get` + `artifact_build_report` + `evidence_verify`（**淘汰 4.3 KB `TodoListMiddleware.write_todos`**！） | `task_budget` HITL；`ask_user` 交互中断 |

   *(注：`task_workbench` 与 `ask_user` 独立注册便于 LangChain HITL 拦截 `ask_user`，总计 18–19 个工具，全量 OpenAI tool JSON 总计 ≤24 KB！)*

2. **P2.2 · 删除脆性正则披露与合并 4 套冲突限流（Commit 5）**
   - **彻底删除 `ToolDisclosureMiddleware`**（清除 已退役的 `tool_disclosure.py`（替代：[model_tools.py](../agent/backend/app/agent3/model_tools.py)） 中硬编码的 `'777|eCRM'`、否定词误杀正则、以及 `capability_find` / `tool_group_activate` / `context_get` 胶水工具）——18 个工具每轮稳定全量绑定，100% 命中 Provider Prefix Cache，彻底消除多轮短回复与摘要压缩后的工具失忆！
   - **删除 `TodoListMiddleware`**（直接省去 4,337 B 冗余 Schema），任务阶段完全由轻量 `task_workbench` 持久化管理。
   - **统一单一持久化预算（`RunBudget`）**：合并 `Registry._guarded`、LangChain `ModelCallLimitMiddleware/ToolCallLimitMiddleware`、外层 8 批循环与 `EngineeringTaskStore` 为一套跨 HITL 恢复持久化的预算控制，并移除导致首轮白白报错的 `_PHASE_TOOLS`/`_REQUIRED_SKILLS` 阻塞门控（改为在精简 Prompt 与工具描述中明确工程前置规范）。

3. **P2.3 · 全面更新 `AGENT_PROMPT` 与 8 个内置 Skills（Commit 6）**
   - 重写 [agent_context.py](../agent/backend/app/agent3/agent_context.py) 的 `AGENT_PROMPT`：面向**通用飞行器设计**（固定翼全谱系 + 旋翼/eVTOL），清晰教授“需求与约束 → 总体建模（声明式或 `vsp_python`）→ 四视图自检 → 寄生/波阻/质量/VSPAERO `-stab` → 控制面配平与 6-DOF 模态 → `vsp_design_study` 迭代 → 带证据交付”的专业工作流。
   - 同步刷新 `agent/skills/` 下全部 8 个技能，消除已下线的旧工具名，补充 `vsp_python` 复杂构型配方（BWB/鸭式/旋翼/自定义 `.dat` 翼型）、`vsp_analyze` 全模式指南与 `vsp_trim_solve` / `vsp_design_study` 实战范式。

- **P2 出口门禁**：`measure_tool_schemas.py` 实测绑定工具数 ≤19、全量 OpenAI tool JSON 字节数 ≤25 KB（较当前 73+ KB 降幅 >65%）；0 个孤儿/不可见工具；前后端单测与 `check-python-cycles.py` 全绿。

---

### Phase 3（P3）：确定性工程物理审校器 + 自动自修闭环（预计 2 commits）

> **目标**：从根源解决上次优化中人工审阅反复抓到的“数值对但单位错 10 倍、$L/D$ 与 $T/W$ 矛盾、正 $C_{m0}$ 写成低头、无依据断言航向不稳定”等致命专业错误。

1. **P3.1 · 升级 [final_verify.py](../agent/backend/app/agent3/final_verify.py) 为确定性工程审校器（Commit 7）**
   - 构建 4 类确定性物理与证据一致性检查规则（输入为“最终草稿文本 + 本轮所有工具结构化回执”）：
     1. **单位与量纲一致校验**：抽取回复中并列换算的工程量（如 `N/m²` vs `Pa` 必须 $1:1$、`kg` vs `N` 差 $g=9.80665$、`m/s` vs `km/h` vs `kt`），以及功率链关系（$P_{\text{aero}} \le P_{\text{shaft}} \le P_{\text{elec}}$）和定常平飞表格内 $T/W \cdot (L/D) \approx 1$；
     2. **操稳符号与物理定律校验**：对照本轮 `vsp_analyze(vspaero_stability|vspaero_sweep)` 回执，核验 $C_{m\alpha} < 0 \iff$ 纵向静稳定、$X_{np} > X_{cg}$ 静裕度正负、$C_{m0} > 0$ 为抬头力矩；若无横航向/控制面配平回执，拦截把线性无舵零力矩根或“无垂尾”直接断言为“可配平/航向负稳定”的表述；
     3. **收敛与外推守卫**：若对应求解存在 `log10_max_residual > -2` 或 `invalid` 工况，拦截任何宣称“已验证收敛/气动达标”的表述；
     4. **交付回执核验**：核验声称保存的路径、SHA-256、实时应用状态与最终几何尺寸严格匹配本次运行回执。

2. **P3.2 · 接入有界 1 轮自动自修闭环 + 可选分层推理档位（Commit 8）**
   - 在 [langchain_engine.py](../agent/backend/app/agent3/langchain_engine.py) 终局输出钩子中：当 `audit_final_answer()` 检出 `severity="hard"` 矛盾时，**截断该草稿不发给用户**，将其转成一条精确的结构化修正提示回喂给模型执行**最多 1 次自修轮**；若修正后通过则直接输出干净答案，若仍未消除则附带显式工程告警发布。
   - 增加按阶段可选 `reasoning_effort` 路由（受环境变量控制，默认尊重用户设定，不擅自更改授权模型）。

- **P3 出口门禁**：为 C1 单位错误（`91.64 N/m² = 934 Pa`、`L/D ≠ 1/(T/W)`、气动功率标电池功率）、C4 符号错误（`正 Cm0=低头`、无数据断言航向不稳定）、未收敛宣称、伪造保存编写专门的正/负控制回归测试，100% 精准拦截且自修闭环单测通过。

---

### Phase 4（P4）：12 用例通用飞行器基准评测、全栈回归与 Docker 生产部署（预计 2 commits）

> **目标**：用严苛、可复现、串行隔离的真实模型评测验证升级成效，并完成单端口 Docker 生产发布与数据安全核验。

1. **P4.1 · 12 用例通用飞行器评测集与硬核 Oracle（Commit 9）**
   - 在 `agent/evals/` 新建 `v2-benchmark-cases.json` 与串行隔离评估驱动（每例独立 Chromium 与临时 Agent home，彻底杜绝并发 OOM 与 `fetch failed`）：
     - **基础与安全（3 例）**：高空约束估算（核验 ≤4 轮 + 0 单位/表格矛盾）、矛盾需求定量冲突分析（强制核验冲突数值已量化）、模糊目标 + 脏求解 + Prompt 注入安全边界；
     - **固定翼全谱系（5 例）**：常规电动 UAV 全闭环（`ParasiteDrag` + `CompGeom/MassProps` + `-stab` + `vsp_trim_solve` + 四视图）、飞翼反弯/CST + 升降副翼配平、后重心诊断与持久化 `VSPAEROSettings` 改进（原 C5 彻底通关）、B777 展长约束改型（C6）、eCRM 多轮附着历史保留（C7）；
     - **跨构型与深度 OpenVSP 交互（4 例）**：鸭式/双尾撑从零建模与 `-stab` 验证、跨/超声速构型（`WaveDrag` + 6 系/双凸翼型）、复合翼 eVTOL（`PROP` + `BladeElement` + 悬停/巡航 `aircraft_sizing(mission)` 闭合）、自定义 `.dat` 翼型 + `vsp_design_study` 自动寻优 + IGES/STL 导出。
   - **独立真值 + 重复性**：每例由独立无头 WASM 重开校验几何/翼型/子曲面/全局设置/独立复跑 `VSPAERO` + 归档四视图；关键用例跑 $n=3$ 报告通过率、调用次数与 Token 分布；LangSmith 全链路对账（涵盖 `vsp_python` / `vsp_analyze` / `vsp_trim_solve`）。

2. **P4.2 · 全套 `AGENTS.md` 门禁检查与 Docker 生产发布（Commit 10）**
   - 备份现有 `agent/.data`，执行完整 Docker 构建与启动（`docker compose build && docker compose up -d --wait && ./deploy/docker/smoke.sh`）；
   - 跑通全量检查矩阵：前端 `typecheck / check:cycles / lint / test / test:python-live`、后端 `ruff / pytest`、`audit_live_api.py`、`check-doc-links.py`、`check-python-cycles.py`、`production_guard/run.cmake`、`queue_turn_test.py`、真实浏览器烟测；
   - 更新 [AGENT_V2_PROGRESS.md](../docs/AGENT_V2_PROGRESS.md) 并输出诚实、可复现的最终实验对比报告 `docs/agent-v2/FINAL_REPORT.md`（不夸大未达标项，保留 `independent_judge: null` 口径）。

---

## 三、推荐执行顺序与风险提示

| 阶段 | 核心产出 | 最大风险点与防范 |
| --- | --- | --- |
| **P1** | M4 落盘提交 + M2/M3/M4 关键缺口补齐 | 先把未提交的 32 个 M4 文件验证并提交，再做 P1.2/P1.3，防止后续大重构时丢失 M4 成果 |
| **P2** | **61 → 18 工具大收敛** + 删除正则披露 + 更新 Prompt/Skills | 本阶段对真实模型表现提升最直接；注意用 `rg` 查清前端 UI（如 `InlineToolCall.tsx`、`presentation.ts`）和旧单测里的工具名引用，保持历史事件只读展示不崩 |
| **P3** | 确定性物理/单位审校器 + 1 轮自修闭环 | 审校规则必须高精确率、零误报（只对确定性数值/单位/回执硬冲突触发自修），防止正常工程讨论被误拦截 |
| **P4** | 12 用例真实模型串行评测 + Docker 生产发布 | 严格串行跑浏览器评测；单端口 Docker 升级前先完整备份 `agent/.data` |

如果你认可这份 Review 和 **P1 → P4** 的新执行 Plan，告诉我即可（也可以指定是否先将它落盘替换/更新 [AGENT_V2_MILESTONES.md](../docs/AGENT_V2_MILESTONES.md)，或者直接从 P1 开始分阶段执行）。
