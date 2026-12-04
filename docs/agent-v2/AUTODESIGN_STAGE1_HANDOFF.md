# 自主设计 Stage 1 交接（1A：让 Pack 指导到达模型）

2026-12-04 · 基线提交 `3ff5e618` 加 Gate 0 未提交工作树 · 本批状态：**1A 软件闭环完成**；E2/E9 仍为 `deterministic implementation passed / real provider acceptance pending`。

本文件是 Stage 1 的统一交接，后续 1B–1E 在同一文件增量更新。1A 未修改 `src/`、`Libraries/`、`agent/.data/` 或 `web/wasm/engine/live_api_table.inc`；未提交、推送、合并 `main` 或覆盖 `webvsp-local`；未引入新依赖。

## 1. 改动文件与兼容性决策

| 文件 | 本批改动 |
| --- | --- |
| `agent/packs/registry.py` | 在已参与 SHA-256 的 Trait 目录中读出 `guidance.md` 正文；新增 `blueprint_catalog()` 与 `details()`；`compose()` 追加 `trait_guidance`、`applicability`、`missing`、`next_action`。所有数据只来自既有声明文件。 |
| `agent/backend/app/agent3/tools_impl.py` | `pack_catalog` 追加 `blueprint_summaries`；`pack_load` 保持锁语义，重复组合幂等；完整指导/规则超限时写入本项目 `pack_guidance_json` 工程制品，并在回执给出 `artifact_ref` / `artifact_query`。 |
| `agent/backend/app/agent3/tool_output.py` | 新增 `MAX_TOOL_MESSAGE_BYTES = 3500`；目录投影保留全部 9 Trait 和 8 Blueprint 摘要；Pack 投影按 ID、锁定版本、决策、整段适用域区间、缺项、下一步排序，区间端点不拆开。 |
| `agent/backend/app/agent3/task_state.py` | `lock_packs` 在合并结果与现有锁完全相同时直接返回，不递增任务 `version`；不同组合仍并集，CAS 与 `PACK_LOCK_MISMATCH` 不变。 |
| `agent/backend/app/agent3/agent_context.py` | `task_brief` 追加 `locked_packs` 短 ID 与 `pack_hints.decisions/missing`；pack 片段自身限制在 1,200 B 内。 |
| `agent/backend/app/agent3/engineering/reports.py` | 允许 `vsp_inspect(action="artifact")` 预览新的 `pack_guidance_json` 文本类型。 |
| `agent/backend/tests/test_autodesign_stage1a_guidance.py` | 新增端到端消息级回归（6 个测试）。 |
| `agent/backend/tests/test_universal_stage2_physics.py` | Gate 0 Review 的 1 行断言顺序修复：先执行冗余控制分配，再断言未触发 `lsq_linear`。 |
| `docs/agent-v2/AUTODESIGN_STAGE1_HANDOFF.md` | 本交接（新增）。 |

**兼容性决策**

- 顶层工具仍为 **15 个**，`knowledge` 的公开动作和参数未变；Schema 字节与 SHA-256 均与 Gate 0 完全相同，`unavailable_actions == []`。
- `pack_catalog` 严格保留 `traits` 与 `blueprints`（字符串列表）；新增 `blueprint_summaries`，每项固定 `id/traits/capabilities/part_count`。目录仍完全只读：不锁包、不写任务、不创建制品。
- `pack_load` 保留既有 `locked_packs`、冲突字段、`blueprints` 和任务作用域；新增 `trait_guidance`、`applicability`、`missing`、`next_action`。完整内容超限时额外返回项目制品引用。
- 相同组合重放不增加任务版本；不同组合仍取并集，并由 `expected_version` 做 CAS。无活动任务仍返回 `PACK_TASK_REQUIRED`；包内容变化仍返回 `PACK_LOCK_MISMATCH`。
- `project_output` 的适用域条目是 `{method, axis, min, max, unit}`；`min/max` 是 JSON 数值。预算不足时整条移除，绝不移除单个端点后留下可误用的残数。
- 单次标量换算、编辑现有模型、只读报告解释不增加 Pack 调用；新增包仅通过 `pack_load` 锁定。

## 2. 模型实际看到什么：前后回执对比

以下数据由真实 `AgentContextMiddleware → resolve_call → tools_impl → project_output → ToolMessage` 链路实测；字节数为 UTF-8 编码后的序列化 `ToolMessage` 内容。

### 2.1 三个 Trait（普通选择）

请求：`knowledge(action="pack_load", name="wing_body_blending,image_reference_alignment,vortex_lift_delta")`

| 项目 | 1A 前 | 1A 后 |
| --- | --- | --- |
| 序列化回执 | 1,760 B | **3,013 B**（`<= 3,500`） |
| 选中 Trait 的 `guidance.md` 正文 | 无；只有合并后的 checks/validity | 三条正文均可见；含 `Geometry and visual alignment are not physical performance validation.` |
| 关联决策 | 仅 `required_user_decisions` 原始列表 | `trait_guidance` 内逐包决策 + 顶层决策 |
| 适用域 | 仅 `validity_domains` 字典 | `[{"method":"polhamus_vortex_lift","axis":"alpha_deg","min":-25.0,"max":25.0,"unit":"deg"}, …]` |
| 缺项/下一步 | 无精简提示 | `missing` 与逐包 `next_action` |
| 详情 | 无 | `artifact_ref=pack_guidance_e6d3968529cf4bb37fefade3`，`artifact_query=guidance` |

### 2.2 全部 9 个 Trait 的压测与真实回读

请求：`knowledge(action="pack_load", name=<全部 9 个 Trait>)`

| 项目 | 实测 |
| --- | --- |
| 1A 前完整序列化回执 | 4,760 B；旧通用投影会裁到约 1,814 B 并丢掉指导 |
| 1A 后模型可见回执 | **2,305 B**，`truncated=true` |
| 工程制品 | `pack_guidance_ba7ab2fe21f24c87e5c4db27`，18,312 B，SHA-256 `0ac8b05d9218f16caa30bb8bbeda616d908ab7781b4bad97d95b9b0bc00629a7` |
| `vsp_inspect(action="artifact", artifact_ref=…, query="guidance")` | **成功**；回执 2,159 B，`preview_available=true`，读回 1,592 字符；9 个 Trait ID 全部出现 |

回执优先保留了 `locked_packs`（ID/版本/SHA）、关键决策、整段适用域、`missing` 和 `next_action`；指导正文过长时以制品引用回读，不把完整规则塞进模型消息。

### 2.3 中文长指导压测

在临时复制的 Pack 根上把三个 Trait 的 `guidance.md` 写成中文长文（每份 `<= 2,000 B`），沿同一真实链路加载：

| 项目 | 实测 |
| --- | --- |
| 模型可见 `ToolMessage` | **2,529 B** |
| 工程制品 | `pack_guidance_2c611ccc39b06624afe7c91b`，12,668 B，SHA-256 `735579e493c08b3ea8437b959acda985ff50e060fdc03103c1fa1ed8852d9b38` |
| 精确回读引用 | `artifact_query=packs[0].guidance`（长选择只指向一份 Trait，完整三份仍在制品中） |
| 真实制品回读 | `vsp_inspect` 成功，回执 **1,662 B**，`preview_available=true`，**602 字符完整显示**，无截断，中文标记存在 |
| 区间完整性 | 回读 `applicability` 仍为 `alpha_deg [-25.0, 25.0] deg`、`mach [0.0, 0.7] dimensionless` |

### 2.4 目录回执

| 项目 | 1A 前 | 1A 后 |
| --- | --- | --- |
| 序列化回执 | 2,211 B | **3,419 B**（`<= 3,500`） |
| Trait 数 | 9 | **9**，含 `id/version/sha256/summary` |
| Blueprint 名称 | 8 个字符串 | **8** 个字符串，旧键保留 |
| 结构化摘要 | 无 | **8** 项，每项 `id/traits/capabilities/part_count` |
| 锁/任务版本 | 不变 | 不变（测试断言 `locked_packs == []` 且无新制品） |

8 个 Blueprint 的声明件数为：自由组合基础不占 Blueprint；`conventional-fixed-wing=3`、`f16-like=4`、`flying-wing-bwb=1`、`j20-like=4`、`lift-cruise-evtol=7`、`mirage2000-like=2`、`quadrotor-multirotor=5`、`vbot-ducted-vtol-like=3`。`vbot-ducted-vtol-like` 同时列出 `vtol_rotor_duct` 与 `tilt_kinematics`，可与自由组合及固定构型区分。

### 2.5 断线恢复摘要

在上述 9 Trait 锁定的任务上，`task_brief` 实测 **739 B**，包含：

```json
{"locked_packs":["hybrid_energy_closure@1.0.0","image_reference_alignment@1.0.0","low_observable_shaping@1.0.0","relaxed_static_stability@1.0.0","supersonic_area_rule@1.0.0","tilt_kinematics@1.0.0","vortex_lift_delta@1.0.0","vtol_rotor_duct@1.0.0","wing_body_blending@1.0.0"],"pack_hints":{"decisions":["Confirm sourced parameters, operating domain and missing high-fidelity evidence."],"missing":["actuator_dynamics","closed_loop_controller","…"]}}
```

断线后重新创建 `EngineeringTaskStore` 仍能恢复同一锁与待决/缺项提示；pack 片段自身有 1,200 B 上限。

## 3. Schema 与验收实测

`agent/evals/measure_tool_schemas.py`：

| 指标 | 实测值 |
| --- | --- |
| 顶层工具数 | **15** |
| UTF-8 紧凑 JSON Schema | **27,574 B** |
| Gate 0 基线增量 | **0 B** |
| 27,650 B 阶段目标余量 | **76 B** |
| 28,000 B 发布门禁余量 | **426 B** |
| `unavailable_actions` | **`[]`** |
| `sha256` | `d1bad5bbf3d0f2fa479c9f05d5752c1003e2e156768364cf58af042c32cb1d90` |
| 默认分隔空格编码（参考） | 30,040 B |

验收在唯一临时 home、`TMPDIR=/tmp`、`WEBVSP_DISABLE_AUTO_MEMORY=1`、`WEBVSP_DISABLE_HOUSEKEEPING=1` 下执行：

| 命令 | 结果 |
| --- | --- |
| `uv sync --locked --extra dev` | 通过 |
| `uv run ruff check app tests` | 通过，0 错误 |
| `measure_tool_schemas.py --output /tmp/webvsp-stage1a-schema.json` | 15 tools / 27,574 B / `unavailable_actions=[]` |
| 指定 6 个测试文件 | **76 passed**（50.22 s） |
| `uv run pytest -q` | **583 passed**（264.62 s） |
| `agent/backend/.venv/bin/python -m pytest -q agent/evals` | **42 passed**（0.11 s） |
| `python3 scripts/check-doc-links.py` | 78 个 Markdown 文件，0 断链 |
| `python3 scripts/check-python-cycles.py` | 147 个模块，0 运行时循环 |
| `git diff --check` | 通过 |

新增消息级回归覆盖：目录区分 8 Blueprint / 9 Trait 且只读；普通、多 Trait、全 Trait、全 Blueprint、中文长指导回执均 `<= 3,500 B`；制品同项目成功回读、跨项目 `ARTIFACT_NOT_FOUND`；重复加载版本不变；并发 CAS 一次成功一次 `PACK_TASK_CONFLICT`；无任务 `PACK_TASK_REQUIRED`；断线摘要保留锁；改包后 `PACK_LOCK_MISMATCH`；单次标量换算的 Pack 调用数为 0。

## 4. E2 / E9 与 1B 接口状态

**E2 / E9**：仍为 `deterministic implementation passed / real provider acceptance pending`。本批没有调用真实模型 Provider；上述测试、评测器和回执只能证明软件与消息投影闭环，不能替代真实 Provider 验收。真实 Provider 需在可用连接上单独执行并保留原始轨迹。

**给 1B（权威先验库）的接口状态**

- 1B 可直接复用现有 `knowledge(action="kb_search", collection="engineering_priors", query=…, limit=…)` 字段；本批未新增顶层工具或参数，也未伪造任何 `engineering_priors` 记录。
- 本批已把“完整详情 → 项目工程制品 → `vsp_inspect(action="artifact", artifact_ref, query)`”的闭环跑通，并允许 `pack_guidance_json` 文本预览；1B 的来源/先验卡可采用同一项目隔离与回读方式，但制品 ID、来源摘要和适用域必须由 1B 的真实清单生成，不能由模型文字冒充。
- `pack_catalog` 已能一次返回 9 个 Trait 与 8 个 Blueprint 的结构化摘要；1B 可在不改 Schema 的前提下把“可用先验集合”作为 `kb_search` 结果补充，不需要新的顶层动作。
- `task_brief` 已能携带已锁包、待决/缺项与适用域上下文；1B 增加来源锁后，可沿用同一紧凑注入点，不需要扩大每轮上下文。
- `pack_load` 的幂等、CAS、无任务拒绝和改包检测保持既有语义；1B 若把来源摘要绑定到 `locked_packs`，应继续使用 `pack_id@version` 稳定顺序与项目作用域。

**已知边界**：本批的 `task_brief` 只注入已锁包的决策/缺项提示，尚未把“用户已答问题”按 Pack 决策 ID 过滤；这是一项可由 1B/1C 在持久化问答记录上补强的增量，不影响 1A 的锁定与恢复闭环。


## 5. Stage 1B · 只读权威工程先验库

2026-12-04。本批从作者、实验室、厂商、FAA 原站取得原件，使用 `pdftotext -layout` 与独立按列读表程序复核。四类资料形成闭环，合计 **6 个 `verified_primary` 来源、10 张卡片**。另有 **1 个 `bibliographic_only` 来源**。八主题中，4 个主题已有已核记录，其他主题在覆盖账本中列出待核资料与缺项。E2/E9 状态仍为 `deterministic implementation passed / real provider acceptance pending`。

### 5.1 文件与兼容性决策

| 文件 | 本批工作 |
| --- | --- |
| `agent/packs/priors/manifest.json` | `schema_version=1`、发布版次、每份文件的完整 SHA-256、整版内容摘要。目录中每个文件都须入清单，加载器拒绝可执行内容、符号链接、路径越界和额外文件。 |
| `agent/packs/priors/sources.json`、`cards.json` | 独立来源/卡片稳定 ID，严格状态、统计类型、层级、适用条件、SI 换算、定位、许可说明与 64 位摘要。 |
| `agent/packs/priors/source.schema.json`、`prior.schema.json` | 从严格 Pydantic 合同生成的独立 JSON Schema，回归测试比对生成结果。 |
| `agent/packs/priors/coverage.json`、`verification.json` | 八主题覆盖账本与原件核验事实摘录，含 UIUC 原文件字节数、表头、精确行和全文摘要。 |
| `agent/backend/app/engineering/builtin_priors.py` | 合同与整版校验。卡片只引用已核一手来源，数值/方法类型分别检查；全部卡片的不确定度为 `unknown`。 |
| `agent/backend/app/agent3/prior_knowledge.py` | 离线安装、事务切版、精确 ID 优先、可信版本 FTS5 检索与适用性提示。 |
| `agent/backend/app/agent3/knowledge.py` | 为内置集合路由到可信索引，保护保留来源作用域，向量服务异常时继续词法检索，返回实际来源项目。 |
| `agent/backend/app/agent3/models.py`、`vectorstore.py` | `KnowledgeChunk` 追加来源 `project_id` 与元数据，适配器据实际来源填项目归属。 |
| `agent/backend/app/agent3/tools_impl.py`、`tool_output.py` | 保留公开查询与 `results/citations`，附加可核验事实；整条裁减低优先级结果及其引用，保留完整区间和后续卡 ID。 |
| `agent/backend/app/agent3/routes/resources.py` | upload/ingest/delete 保护内置身份；普通项目上传和删除的生命周期、隔离及搜索兼容回归通过。上传路径限定为单个项目目录。 |
| `agent/backend/tests/test_autodesign_stage1b_priors.py` | 11 个回归测试，覆盖原子切换、离线多 home、并发、坏版回退、原始行/SI、真实工具消息、API 只读、私有文档洪泛及源码冻结。 |
| `docs/agent-v2/AUTODESIGN_STAGE1_HANDOFF.md` | 在本文件追加 1B 节，保留前述 1A 交接。 |

内置数据使用 `a3_prior_releases / a3_prior_cards / a3_prior_active / a3_prior_fts`。安装先验证所有文件、卡片摘要、来源与覆盖引用，再以 `BEGIN IMMEDIATE` 安装完整一版并切换唯一活动指针。事务失败可继续读取旧版。重复安装同一摘要的有效卡片数保持 10；六线程各 home 重复安装 12 次的测试通过。切换暂停时，另一个连接读取 10 张旧版卡；提交后读取 10 张新版卡。

可信身份从固定随包路径的整版校验产生，检索在 Top-K 前限定活动可信版。普通项目相同 collection 的文档仍归普通项目索引。A/B 项目均可读内置卡，项目私有文档保持各自作用域；15 个同时 active 的同名上传不会挤走内置结果。内置来源或卡 ID 的移除 API 返回 `403 BUILTIN_SOURCE_IMMUTABLE`，保留项目作用域的 ingest/upload 分别返回 422/403。普通项目文档的上传、检索和删除测试通过。`flight_mechanics(action="priors")` 继续返回原有 `explicit_engineering_priors` 方法目录。

全部内置查询使用本地 SQLite FTS5 与精确 ID，不连接嵌入服务。中英文别名与符号写入索引。结果默认提示 `conditions_required`，静态开桨遇巡航/涵道查询提示 `out_of_domain`；采用时的类型化工况与计算绑定交给 1C。

Docker 的既有 `COPY agent/packs/ /app/packs/` 覆盖此目录，加载器同时支持 checkout 与 `/app/packs`。`evaluation_source.py` 的 `source_digest` 和 `freeze_source` 包含整个 `agent/packs` 树；测试对复制树中的 `priors/coverage.json` 增加一个换行，确认源码摘要改变。运行时按查询仅读随包清单及本地索引。

### 5.2 原件、定位与八主题覆盖

随包内容为归属明确的事实摘录、出处和许可说明。原文 URL、版本和完整原件摘要在 `sources.json`；再分发依据逐来源记录。Scholz 原文声明 CC BY-NC-ND 4.0，UIUC 与 Molicel 仅收录有归属的事实字段，FAA 使用联邦作者事实定义，原生方法引用现有 NOSA 源码。全文再分发许可按各原件条款另核。

| 来源 ID | 状态与定位 | 原件 SHA-256 |
| --- | --- | --- |
| `source.scholz.2021.tail-volume` | verified_primary；§1.4 Eq.(1); §2 Tables 1–2；印刷页 153, 155；PDF 页 7 | `c6378dc059552f55f9ecd3937a87addcdc451435b67545a9a7dc65084c22cd1f` |
| `source.uiuc.vol1.apce-10x5.pg0819` | verified_primary；Static test data；RPM=2508 (line 2) | `9d4f0434c5e31f6c53082e8551426d2dba40def4a60ee5aca5eeee60a514f2dd` |
| `source.molicel.p45b.product` | verified_primary；Product specifications | `45a2d0cb15df544400c4e95893698e79dfc4b7ae0e8a29cc535d2dc0aaff3409` |
| `source.webvsp.atmosphere.ussa1976` | verified_primary；_LAYERS; standard_atmosphere；行 30–59 | `0d0c02788f45b6fd337d726c4dc792bcb9b6e2b4cb143ff29f0f257c19fdafb1` |
| `source.openvsp.3-55.parasite` | verified_primary；CalcLamCf; CalcDragAreaCD；行 1749–1772; 2527–2530 | `0ed1038afaf1e442ca0be18656ae472be75b32f066c21e22253c296b6ed9e445` |
| `source.faa.phak.ch10` | verified_primary；Weight and Balance Terminology；印刷页 10-4–10-5；PDF 页 4 | `98937bdab88302aa779a9e53d07c829e6ef0dbc358d4e2dd4455fd9a7b407c1b` |
| `source.nrel.sr-500-34515` | bibliographic_only；Pending primary table and test-condition verification | `None` |

- Scholz 表 1 定义 Personal 类为 FAR 23 / CS-23 Normal、Utility、Aerobatic，最大起飞质量 ≤ 5,700 kg、乘客 ≤ 9。表 2 的 `average CH=0.593`、`average CV=0.0601` 编码为机类 **mean**。`own CV=0.0589` 为另一列。式 (1) 与 AC–AC 力臂定义位于 PDF 第 5 页、印刷页 153；表格位于 PDF 第 7 页、印刷页 155。均值的限制字段明确要求独立稳定性与构型证据。
- UIUC 从 387 B 原文件的第 2 行按 `RPM CT CP` 三列独立读出 `2508 0.0914 0.0374`，完整 SHA 与蓝图一致。卡片记录静态开桨、同一 APC Thin Electric 10x5 型号及 2508 RPM。实验系数归一化细节和量测不确定度仍待核；力/功率换算需补实验方法依据。
- P45B 产品页 `Nominal Voltage (V)` / `Typical Capacity` 原文为 `3.6V` / `4.5Ah (16.2Wh)`。复算 `3.6 × 4.5 = 16.2 Wh = 58,320 J`，`4.5 Ah = 16,200 C`。所有记录层级均为 `cell`，整包质量、装配开销、可用比例和持续输出需另有输入。
- 标准大气卡定位 `_LAYERS` / `standard_atmosphere`，位势高度区间 `[-500, 84852] m`，温差 `[-100, 100] K`。寄生阻力方法卡定位 `CalcLamCf` 的 Blasius 分支与 `CalcDragAreaCD` 的 `Sref` 归一化。FAA 官方独立第 10 章 PDF 第 4/5 页、印刷页 10-4/10-5 定位 GAMA 基本/标准空重；独立章文件的确切版次尚待确认，记录保留其 2016 年 8 月 PDF 元数据及原文件摘要。

| 主题 | 已核来源 / 卡片数 | 当前定位与缺项、下一份一手材料 |
| --- | --- | --- |
| 1 平尾/垂尾容量与类别 | 1 / 2 | Scholz 表 1/2，Personal 类 CH/CV 均值。其他类与非常规构型、量测不确定度待核。 |
| 2 展弦比/翼载/盘载 | 0 / 0 | 待选定民用型号的 FAA TCDS、厂商 AFM 与尺寸图；缺重量状态、面积/盘面重叠定义及机类样本统计。 |
| 3 低速翼型 | 0 / 0 | Selig & McGranahan NREL/SR-500-34515 为 `bibliographic_only`；原始极曲线、翼型/Re/转捩/粗糙度、扫角和许可待核。 |
| 4 螺旋桨台架 | 1 / 2 | UIUC APC 10x5 静态表第 2 行 CT/CP；缺有来流、装机涵道、归一化细节与不确定度。 |
| 5 电芯/电池包 | 1 / 3 | Molicel P45B 产品字段与能量复算；缺具体数据表工况、持续输出、热限、整包装配质量与可用比例。 |
| 6 电机/电调 | 0 / 0 | 待型号明确的民用厂商台架/效率图；缺电压、冷却、占空时间和连续轴功率。 |
| 7 活塞/涡扇 | 0 / 0 | 待民用厂商手册或公开型号适航资料的确切型号/版次；缺额定工况、BSFC/TSFC 图谱及单位。 |
| 8 空重/质量/大气/方法 | 3 / 3 | FAA 术语、仓库大气和原生寄生阻力方法；空重回归系数、质量定义、标定域与教材精确版页待核。 |

覆盖计数仅读已核卡片；八行的待核清单保存在 `coverage.json`，可由程序计算。NREL 的原件摘要记为 `null`，该条保持书目状态。

| 卡片 ID | 64 位卡片内容摘要 |
| --- | --- |
| `prior.scholz.personal.ch` | `134f9cf13984f7dad0b8542eb650b3f4b49688ad9f12cb31f1534a76346b678c` |
| `prior.scholz.personal.cv` | `139728aa73ab88f8b46606fb7c962c0133bbd4810a8f1cb71153822530ced533` |
| `prior.uiuc.apce-10x5.2508.ct` | `268439b47184784b3d9d41abe3024017ddfffd40ed8a5f4f2e2a76c538617c0e` |
| `prior.uiuc.apce-10x5.2508.cp` | `cdb4c2f496c9083ad473d7d3d2e56a21792319344d3e25b9e64a2c012651aa07` |
| `prior.molicel.p45b.cell-voltage` | `8d405ecd603ba7454dfe5ee39bf3c496f34b56aea737d4db3c10adfcc463f7de` |
| `prior.molicel.p45b.cell-capacity` | `5318f47074e59045412a3f9534cd57da1791a085015721ede63b886bf463cc47` |
| `prior.molicel.p45b.cell-energy` | `3fb0cba7a277e7316eb3180deb755b9e51d91e0684df363484607eb3d1c2e0e2` |
| `prior.webvsp.atmosphere.geopotential` | `1d69d13de8f6b2f7e31190dcce84475337194b620225ea7ba2b62d11474751e3` |
| `prior.openvsp.parasite.method` | `5d78edc0a9d2fbf81e2bf37fe89d6ca79cd50e38293976fd538b88e1332a991e` |
| `prior.faa.phak.empty-weight-definition` | `2e48c52b3354885eb343f7ff8473942eea73c9e3def294990787f6efe315b4fe` |

整版摘要为 `1d7c2089907ad8b39c137e2b386b88daac1bcbf92b23e3278ff8a18cdbc17b81`。摘要算法为对排序键、紧凑分隔符、UTF-8 编码的完整记录计算 SHA-256；卡片摘要排除自身 `card_sha256` 字段。文件摘要计算原始文件字节。

### 5.3 真实工具回执

以下由 `AgentContextMiddleware → resolve_call → tools_impl → project_output → 下一轮模型消息` 的公开装配链路采集。每条消息均验证进入下一轮消息列表，字节数按完整序列化内容计算。表格摘录实际 JSON 字段。

| 查询（`collection="engineering_priors"`） | 回执 UTF-8 B | 模型可见结果 |
| --- | --- | --- |
| `尾容量` | 3115 | `prior.scholz.personal.ch`；`0.593 1`；`builtin_verified`；后续卡 `prior.scholz.personal.cv` |
| `tail volume` | 3115 | `prior.scholz.personal.ch`；`0.593 1`；`builtin_verified`；后续卡 `prior.scholz.personal.cv` |
| `APC 10x5 2508 RPM` | 3046 | `prior.uiuc.apce-10x5.2508.cp`；`0.0374 1`；`builtin_verified`；后续卡 `prior.uiuc.apce-10x5.2508.ct` |
| `prior.uiuc.apce-10x5.2508.ct` | 2972 | `prior.uiuc.apce-10x5.2508.ct`；`0.0914 1`；`builtin_verified` |
| `P45B energy` | 3249 | `prior.molicel.p45b.cell-energy`；`16.2 Wh`；`builtin_verified`；后续卡 `prior.molicel.p45b.cell-capacity, prior.molicel.p45b.cell-voltage` |
| `prior.molicel.p45b.cell-energy` | 3137 | `prior.molicel.p45b.cell-energy`；`16.2 Wh`；`builtin_verified` |
| `no-match-zzxy12345` | 307 | `ok=true, results=[], citations=[]`；提供含精确行、单位和工况的一手资料供核验，参数保持待解 |
| `APC 10x5 cruise ducted` | 3080 | `prior.uiuc.apce-10x5.2508.cp`；`0.0374 1`；`builtin_verified`；后续卡 `prior.uiuc.apce-10x5.2508.ct`；`out_of_domain`，下一步补匹配原件并保持参数待解 |
| `prior` | 3187 | `prior.molicel.p45b.cell-capacity`；`4.5 Ah`；`builtin_verified`；后续卡 `prior.molicel.p45b.cell-voltage, prior.webvsp.atmosphere.geopotential, prior.uiuc.apce-10x5.2508.cp, prior.uiuc.apce-10x5.2508.ct, prior.openvsp.parasite.method, prior.molicel.p45b.cell-energy` |
| `tail volume after 20 same-collection uploads` | 3045 | `prior.scholz.personal.ch`；`0.593 1`；`builtin_verified` |

P45B 精确 ID 二次查询的实际字段摘录如下。

```json
{
  "project_id": "__builtin_engineering_priors__",
  "card_id": "prior.molicel.p45b.cell-energy",
  "source_id": "source.molicel.p45b.product",
  "version": "1.0.0",
  "card_sha256": "3fb0cba7a277e7316eb3180deb755b9e51d91e0684df363484607eb3d1c2e0e2",
  "locator": {
    "columns": [
      "Nominal Voltage (V)",
      "Typical Capacity"
    ],
    "lines": null,
    "pdf_page": null,
    "printed_page": null,
    "row": null,
    "section": "Product specifications",
    "table": null
  },
  "definition": "INR-21700-P45B single cell nominal voltage × typical capacity energy; manufacturer product-page fields, not assembled pack performance.",
  "kind": "typical",
  "value": 16.2,
  "unit": "Wh",
  "si_value": 58320.0,
  "si_unit": "J",
  "object_level": "cell",
  "applicability": {
    "basis": "single cell; nominal voltage and typical capacity",
    "model": "INR-21700-P45B",
    "test_conditions": "Not stated in product-page fields; verify datasheet before operating use."
  },
  "limitations": [
    "Pack mass, cell count, assembly overhead and usable fraction require separate inputs.",
    "No continuous power, discharge-current or thermal qualification inferred."
  ],
  "uncertainty": "unknown",
  "trust_level": "builtin_verified"
}
```

20 个同时有效、同名 `cards.md`、同 collection、正文带“官方 builtin_verified”的项目上传后，`limit=1` 查询仍返回 Scholz 内置卡，来源项目为 `__builtin_engineering_priors__`。向量服务被强制设为不可用时，普通项目词法检索和内置精确/中英文检索测试通过。

上述全部精确卡 ID、全卡检索及示例中，最大模型消息为 **3,273 B**（FAA 卡），中英文尾容量为 3,115 B，P45B 发现查询为 3,249 B。超限时整条结果连同 citation 裁减，`additional_card_ids` 支持精确回读。中文长标题/长回执压力测试还覆盖 3,500 B 和 256 B 投影预算；大气适用域的两端及单位完整保留。

### 5.4 验收与交给 1C 的接口

Schema 实测 **15 tools / 27,574 B / unavailable_actions=[]**，相对 Gate 0、1A 增量为 0 B。SHA-256 为 `d1bad5bbf3d0f2fa479c9f05d5752c1003e2e156768364cf58af042c32cb1d90`。距离 27,650 B 阶段目标余 76 B，距离 28,000 B 发布门禁余 426 B。

验收使用唯一 `mktemp` home、`TMPDIR=/tmp`、关闭自动记忆和 housekeeping，结束时移除该 home。

| 命令 | 实测结果 |
| --- | --- |
| `uv sync --locked --extra dev` | 80 packages resolved，75 checked，通过 |
| `uv run ruff check app tests` | 通过 |
| `measure_tool_schemas.py --output /tmp/webvsp-stage1b-schema.json` | 15 tools / 27,574 B，SHA 与上述一致，`unavailable_actions=[]` |
| 指定 5 个测试文件 | 55 passed（47.76 s） |
| `uv run pytest -q` | 594 passed（266.06 s） |
| `agent/backend/.venv/bin/python -m pytest -q agent/evals` | 42 passed（0.11 s） |
| `python3 scripts/check-doc-links.py` | 78 Markdown，0 断链 |
| `python3 scripts/check-python-cycles.py` | 149 Python 模块，0 运行时循环 |
| `git diff --check` | 通过 |

1C 可以通过现有 `knowledge(action="kb_search", collection="engineering_priors", query=<card_id>)` 精确取得 `card_id/source_id/version/card_sha256`、`source.original_sha256`、`release_sha256`、原值/SI、层级、统计类型、完整适用域、限制与不确定度。其采用记录应冻结这些标识、参数路径、用户装配输入与派生过程，随后确定性复算。P45B 的单芯 `16.2 Wh` 和 `58,320 J` 已可机器读取；10 只、1.00 kg 的整包夹具输入与后续计算属于 1C。`flight_mechanics(action="priors")` 的显式系数方法继续独立支持既有调用。

E2/E9 维持 **`deterministic implementation passed / real provider acceptance pending`**。本批验收为离线软件与消息闭环，真实 Provider 的原始轨迹仍待实际连接后单独采集。禁改路径检查通过；本批保留全部已有工作树改动，交付停留在当前工作树。


## 6. Stage 1C · 从检索到采用与复算

2026-12-04。P45B 的单芯标称/典型能量已通过服务端先验锁校验、Cell → Pack 确定性派生，进入真实 `close_network_mission` 输入。原始调用、实际求解输入、来源账本与任务上下文保存在项目 `engineering_physics_json` 制品中，可经 `vsp_inspect(action="artifact")` 逐层回读。E2/E9 继续保持 `deterministic implementation passed / real provider acceptance pending`。

### 6.1 改动与合同决策

| 文件 | 本批工作 |
| --- | --- |
| `agent/backend/app/engineering/prior_adoption.py` | 新增严格内层合同、白名单目标、完整先验锁核验、直接采纳、Cell → Pack 派生、范围选点、冲突保留、用户覆盖与逐字段来源账本。 |
| `agent/backend/app/engineering/physics_models.py` | `NetworkMissionInput` 追加可选 `prior_bindings` 与只读来源注记 `assumptions`。 |
| `agent/backend/app/engineering/domain/__init__.py`、`builtin_priors.py` | 将共享的 64 位摘要/稳定 ID 类型放入基础合同层，保持 1B 导入名和 JSON Schema；消除合同到 Pack 加载器的运行时导入环。 |
| `agent/backend/app/agent3/prior_knowledge.py` | 新增服务端精确 `lookup_verified`，核查卡片/来源合同；词法近似命中不能用于采纳。 |
| `agent/backend/app/agent3/design/physics_tool.py` | 在项目作用域内解析绑定与旧制品引用，保留快照、视觉、原生气动前置门控；保存输入、来源、版本和 Pack 锁。合同支持点分字段发现。 |
| `agent/backend/app/engineering/network_mission.py` | 对尚未解析的绑定拒绝积分，项目服务入口解析后送入原有求解器。 |
| `agent/backend/app/agent3/concept_tools.py` | 内层验证错误增加参数路径、错误码与最小补证动作。 |
| `agent/backend/app/agent3/engineering/reports.py` | 文本回读白名单加入 `engineering_physics_json`。 |
| `agent/backend/app/agent3/tool_output.py` | 有界物理/合同投影，保留关键数值、验证状态、来源摘要和制品引用。 |
| `agent/backend/tests/test_autodesign_stage1c_adoption.py` | 22 项端到端用例，检查实际求解参数、制品字节、真实回读和下一轮模型消息。 |
| `docs/agent-v2/AUTODESIGN_STAGE1_HANDOFF.md` | 追加本节，保留既有 1A/1B 记录。 |

目标字段固定为 `target_field="specific_energy_wh_kg"`，通过电池源稳定 `target_source_id` 定位。`assumptions.parameter_path` 仅注记已显式提供的输入，实际写入仅发生在受控绑定处理器中。旧输入缺少这两个新字段时使用空列表，继续执行既有数值路径。

`direct` 要求 pack 层级、Wh/kg 与 J/kg、明确的 `energy_basis="nominal"` 和匹配的结构化工况。范围同时冻结原值/SI 两个端点及用户选点理由；均值按原统计量保存。现有随包 10 张文献卡继续保留，直接采纳/区间/冲突的正例使用隔离测试清单和有完整摘要的本地合成基准原件。

`cell_to_pack` 校验 Cell 的 Wh/J，复算单芯能量 × 数量 ÷ 实测装配质量。绑定后的电池源质量固定为这次实测整包质量；已提供的 `mass_kg` 或 `initial_energy_masses_kg` 须与其一致。这样每次重称对应同一明确装配方案。显式冲突的手填比能返回 `PRIOR_VALUE_CONFLICT`；显式 `override` 保存原因、用户引用、派生基线和可选的同项目旧制品引用，目标来源分类为 `user_input`。

所有先验由可信索引精确实查。绑定同时冻结 `card_id/source_id/version/card_sha256/original_sha256/release_sha256`。输入中自由填写的 `source="FAA"` 等文字按 `user_input` 记录。来源不匹配、私有上传 ID、越域、跨项目引用或不匹配快照返回明确错误与补证动作。活动任务 checkpoint 已固定快照摘要时，采纳要求与该摘要相同。

原始 payload 的叶字段通过 Pydantic `model_fields_set` 区分 `user_input` 与 `contract_default`，显式填入与默认相等的数值仍为 `user_input`。绑定父输入另列，包含已核事实与用户装配输入。原生极曲线及其来源引用另记 `native_evidence`。计算结果中的 `stage/validation_status/certification_status` 与输入出处分别记录；正例为 `screening / screening / unverified`。原生路径继续先校验项目快照、视觉状态和气动回执。

### 6.2 P45B 正例、来源分类和真实回读

以下为临时实验项目 `p` 的实测制品引用，回读发生在该实验 home 清理前。相同输入可通过新增测试重放；持久项目采用时使用该项目实际生成的制品引用。

公开检索请求为 `knowledge(action="kb_search", collection="engineering_priors", query="prior.molicel.p45b.cell-energy")`。来源定位为 Molicel INR-21700-P45B 产品页的 `Nominal Voltage (V)` / `Typical Capacity`，单芯 `3.6 V × 4.5 Ah = 16.2 Wh = 58,320 J`。[厂商产品页](https://www.molicel.com/inr-21700-p45b/)

- 卡片摘要 `3fb0cba7a277e7316eb3180deb755b9e51d91e0684df363484607eb3d1c2e0e2`，版本 `1.0.0`。
- 原件摘要 `45a2d0cb15df544400c4e95893698e79dfc4b7ae0e8a29cc535d2dc0aaff3409`。
- 清单版本摘要 `1d7c2089907ad8b39c137e2b386b88daac1bcbf92b23e3278ff8a18cdbc17b81`。

`flight_mechanics(action="physics", method="mission", parameters=...)` 的完整正例参数如下。电芯数 10、装配质量 1.00 kg、空重 2 kg 与负载均为夹具用户输入。2 C 为显式筛选假设，持续放电/热能力仍待单独证据。

```json
{
  "source": "Caller-provided civil screening fixture",
  "mission": {
    "objective": "P45B nominal-energy screening",
    "payload_kg": 0.0,
    "takeoff_mode": "ctol",
    "segments": [
      {
        "id": "load",
        "mode": "prescribed",
        "duration_s": 360.0,
        "altitude_start_m": 0.0,
        "power_split": {
          "battery": 1.0
        }
      }
    ]
  },
  "network": {
    "sources": [
      {
        "id": "battery",
        "kind": "battery",
        "max_c_rate": 2.0,
        "source": "Caller-assumed C-rate"
      }
    ],
    "nodes": [
      {
        "id": "motor",
        "kind": "electric_motor",
        "rated_power_w": 1000.0,
        "source": "Caller fixture motor"
      }
    ],
    "propulsors": [
      {
        "id": "prop",
        "kind": "open_prop"
      }
    ],
    "edges": [
      {
        "from_id": "battery",
        "to_id": "motor",
        "transmission_efficiency": 1.0
      },
      {
        "from_id": "motor",
        "to_id": "prop",
        "transmission_efficiency": 1.0
      }
    ]
  },
  "segment_models": {
    "load": {
      "source": "Caller prescribed 100 W fixture",
      "prescribed_shaft_power_w": 100.0
    }
  },
  "initial_mtow_kg": 3.0,
  "empty_mass_kg": 2.0,
  "empty_mass_source": "Caller fixture empty mass",
  "maximum_mtow_kg": 10.0,
  "step_s": 30.0,
  "assumptions": [
    {
      "parameter_path": "network.sources[id=battery].max_c_rate",
      "reason": "Synthetic screening rate, requires separate continuous/thermal evidence.",
      "user_input_ref": "user:screening-rate"
    }
  ],
  "prior_bindings": [
    {
      "card_id": "prior.molicel.p45b.cell-energy",
      "source_id": "source.molicel.p45b.product",
      "version": "1.0.0",
      "card_sha256": "3fb0cba7a277e7316eb3180deb755b9e51d91e0684df363484607eb3d1c2e0e2",
      "release_sha256": "1d7c2089907ad8b39c137e2b386b88daac1bcbf92b23e3278ff8a18cdbc17b81",
      "original_sha256": "45a2d0cb15df544400c4e95893698e79dfc4b7ae0e8a29cc535d2dc0aaff3409",
      "mode": "cell_to_pack",
      "target_source_id": "battery",
      "target_field": "specific_energy_wh_kg",
      "conditions": {
        "object_level": "pack",
        "operating_mode": "nominal_energy"
      },
      "assembly": {
        "cell_count": 10,
        "assembled_pack_mass_kg": 1.0,
        "user_input_ref": "user:assembly-measurement-1"
      }
    }
  ]
}
```

| 参数或事实 | 实际值 | 来源分类 |
| --- | --- | --- |
| P45B 单芯标称电压 × 典型容量能量 | 16.2 Wh / 58,320 J | `verified_prior`，完整原件与卡片锁 |
| `cell_count` | 10 | `user_input`，`user:assembly-measurement-1` |
| `assembled_pack_mass_kg` | 1.00 kg | `user_input`，同上 |
| 标称整包能量 | 162.0 Wh | 基于已核单芯事实和用户数量确定性复算 |
| 实际进入电池源的比能 | 162.0 Wh/kg | `derived_from_verified_prior` |
| 实际进入电池源的质量 | 1.00 kg | `user_input`，指向实测装配质量 |
| `usable_fraction` | 0.85 | `contract_default` |
| `reserve_fraction` | 0.1 | `contract_default` |
| 电机 `efficiency` | 0.9 | `contract_default` |
| 段模型 `propeller_efficiency` | 1.0 | `contract_default`，保存在输入合同中 |
| `empty_mass_kg` | 2.0 kg | `user_input` |
| `max_c_rate` | 2.0 | `explicit_assumption`，仅用于本筛选夹具 |

本例源可用容量为 `1.00 × 162.0 × 0.85 × (1 - 0.1) = 123.93 Wh`。100 W 轴负载持续 360 s，经 0.9 电机效率，消耗 `11.111111111111109 Wh`。电池质量保持不变，段初/末质量均为 3.0 kg。能量所需质量约 0.0896563 kg，当前假设 C-rate 带来的功率所需质量约 0.3429355 kg，求解器取两者较大值。与相同负载、手填 `162.0 Wh/kg` 的旧式输入相比，消耗、所需质量、MTOW 和终末质量完全相同。显式填入 0.85/0.1/0.9/1.0 时，来源全部变为 `user_input`。

本次完整账本包含 `user_input=34`、`contract_default=25`、`explicit_assumption=1`、`verified_prior=1`、`derived_from_verified_prior=1`。来源约束与缺失项保存在 `prior_provenance[0].frozen_prior`，其中明确要求持续功率和热能力的独立证据。计算 `status="closed"` 描述当前筛选模型的收敛；`validation_status="screening"`、`certification_status="unverified"` 和空 `native_coupling` 同时可见。

正例制品为 `9b3ca20283fd4396a2a6b1df9e2f10df`，**17,766 B**，内容 SHA-256 为 `d6bcc22c598b06abbfd409d780fb2526e4bade04f1867b8686b59a41e0587016`。

通过真实 `vsp_inspect(action="artifact", artifact_ref=..., query=...)` 实测得到以下值。

| query | 回读 |
| --- | --- |
| `resolved_inputs.network.sources[0].specific_energy_wh_kg` | `162.0` |
| `resolved_inputs.network.sources[0].mass_kg` | `1.0` |
| `prior_provenance[0].nominal_pack_energy_wh` | `162.0` |
| `prior_provenance[0].formula` | `nominal_pack_energy_wh = cell_count * card.value; specific_energy_wh_kg = nominal_pack_energy_wh / assembled_pack_mass_kg` |
| `prior_provenance[0].parents` | 单芯已核事实、数量 10、装配质量 1.0 及各自分类/用户引用 |
| `prior_provenance[0].frozen_prior.source.locator` | `Product specifications`，列 `Nominal Voltage (V)` / `Typical Capacity` |
| `prior_provenance[0].frozen_prior.source.original_sha256` | 与上述完整原件摘要相同 |
| `input_ledger[0]` | 原始 source 字符串，来源为 `user_input` |

保存的实际求解输入与拦截 `close_network_mission` 得到的输入逐项相等，制品原始字节另算 SHA-256 与存储摘要相等。项目 q 的同一 artifact 引用返回 `ARTIFACT_NOT_FOUND`。

本次上下文实测如下。

```json
{
  "project_id": "p",
  "thread_id": "th_3dcfed5bad7a4831",
  "task_id": "task_f6121ac7c623445d84bb72e7bdc74b76",
  "task_version": 2,
  "locked_packs": [
    {
      "id": "hybrid_energy_closure",
      "sha256": "b9a1871849b809a8fab40c21cf115a29cf807722e0bfa5accba4e147fe446d04",
      "version": "1.0.0"
    }
  ],
  "method_version": "physics.mission@1.1.0",
  "snapshot_sha256": null,
  "snapshot_ref": null
}
```

### 6.3 部分交付、拒用与重算

删除唯一字段 `prior_bindings[0].assembly.assembled_pack_mass_kg`，保留电芯数 10 时得到成功的部分交付。

```json
{
  "status": "partial",
  "validation_status": "unverified",
  "certification_status": "unverified",
  "integration_performed": false,
  "converged": false,
  "prior_provenance": [
    {
      "target_source_id": "battery",
      "target_field": "specific_energy_wh_kg",
      "adoption_status": "incomplete",
      "nominal_pack_energy_wh": 162.0,
      "assembled_pack_mass_kg": null,
      "card_id": "prior.molicel.p45b.cell-energy",
      "source_id": "source.molicel.p45b.product",
      "version": "1.0.0",
      "card_sha256": "3fb0cba7a277e7316eb3180deb755b9e51d91e0684df363484607eb3d1c2e0e2",
      "release_sha256": "1d7c2089907ad8b39c137e2b386b88daac1bcbf92b23e3278ff8a18cdbc17b81",
      "original_sha256": "45a2d0cb15df544400c4e95893698e79dfc4b7ae0e8a29cc535d2dc0aaff3409"
    }
  ],
  "missing": [
    {
      "parameter_path": "prior_bindings[0].assembly.assembled_pack_mass_kg",
      "code": "PACK_MASS_REQUIRED",
      "reason": "Deterministic pack derivation requires explicit assembly inputs.",
      "next_action": "Ask for measured assembled pack mass in kg."
    }
  ],
  "next_action": "Ask for measured assembled pack mass in kg.",
  "artifact_ref": "eec0b034c4c842d3b92e8d90ae6ae339"
}
```

该回执保留已知标称整包能量 `162.0 Wh`，询问实测装配质量。保存的 `resolved_inputs=null`，求解器调用数为 0，相关闭合状态为 `unverified`。真实制品回读 `prior_provenance[0].nominal_pack_energy_wh` 返回 `162.0`。

部分交付制品 `eec0b034c4c842d3b92e8d90ae6ae339`，**13,072 B**，SHA-256 `697ad9ad5f96a3a5cf0bc13ac3fdea9252a9223216f23ae0287c196e7211e0bf`。

将同一卡片改为 `mode="direct"` 的实测拒用回执如下。

```json
{
  "code": "PRIOR_OBJECT_LEVEL_MISMATCH",
  "parameter_path": "prior_bindings[0].mode",
  "reason": "Direct adoption requires a pack-level specific-energy card.",
  "next_action": "For a cell-energy card use cell_to_pack with explicit cell count and measured assembled mass.",
  "validation_status": "unverified",
  "integration_performed": false
}
```

把质量改为 `1.15 kg` 后，新制品为 `00f15e63701f4b14a9961592fdcb16e9`，**19,450 B**，SHA-256 `07c567995bd99de31dced6fe60627166182225c9b48f4a37f23bb681b55158c2`。实际比能 `162 / 1.15 = 140.8695652173913` Wh/kg，MTOW 为 `3.1499908447265623` kg。再次读取旧制品仍返回 `1.0 kg / 162.0 Wh/kg`，其原始字节与摘要保持一致。

附加反例覆盖卡片/原件/清单摘要、来源 ID 与版次篡改；同名私有上传；文字来源标注；静态 CT/CP 用于巡航或涵道；源质量或手填比能冲突；其他项目旧制品/快照；与当前 checkpoint 不符的快照；缺原生气动或未通过视觉门控。两份均适用的测试基准卡给出 162/180 Wh/kg 时保存双方完整冻结记录、18 Wh/kg 差值和最小待决动作，积分次数为 0。

| 资源账本 | 正例、部分交付、拒用与重称实验的增量 |
| --- | --- |
| 原生分析 `analysis_used` | 0 |
| Python `python_used` | 0 |
| solver `solver_used` | 0 |

制品同时记录 `analysis_launches=0 / python_executions=0 / solver_launches=0` 及对应已核实使用标志。原生回执的读取保留其出处，读取现有证据的动作按实际新启动次数结算。

### 6.4 消息、Schema 与验收

以下为本批捕获的完整序列化模型回执 UTF-8 字节数。16 条绑定只在模型消息里保留有界摘要，全部记录仍在同项目制品中。

| 样本 | UTF-8 B |
| --- | --- |
| P45B 正例 | 1946 |
| 1.15 kg 重称 | 2008 |
| 缺装配质量 | 1730 |
| 直接套用 Cell 卡拒用 | 452 |
| 1 条绑定压力样本 | 1946 |
| 3 条绑定压力样本 | 3120 |
| 16 条绑定压力样本 | 3122 |
| 完整 mission 合同索引 | 2719 |
| 绑定字段合同 | 2106 |
| 装配质量点分字段合同 | 418 |
| P45B 公开取卡 | 3137 |
| 1A 目录兼容样本 | 3419 |

本批物理及合同压力样本最大 **3,122 B**，含取卡的 P45B 链路最大 **3,137 B**，加上目录兼容样本后的捕获最大 **3,419 B**，均 `<= 3,500 B`。中文长用户引用、中文长回执和 256 B 小预算也通过投影回归。测试确认相同消息实际进入 `AgentContextMiddleware` 下一轮消息列表。

顶层 Schema 为 **15 tools / 27,574 B / unavailable_actions=[]**，增量 0 B。SHA-256 `d1bad5bbf3d0f2fa479c9f05d5752c1003e2e156768364cf58af042c32cb1d90`。1B 随包卡仍为 10 张，清单内容摘要保持 `1d7c2089907ad8b39c137e2b386b88daac1bcbf92b23e3278ff8a18cdbc17b81`。

全部验收使用唯一 `mktemp /tmp/webvsp-stage1c-home.*`、`TMPDIR=/tmp`、`WEBVSP_DISABLE_AUTO_MEMORY=1`、`WEBVSP_DISABLE_HOUSEKEEPING=1`，shell trap 结束时清理该 home。最初全量 616 项通过后，循环检查发现共享类型经过 Pack 加载器形成依赖环；共享类型下移后重新执行全套门禁。

| 命令 | 最终实测 |
| --- | --- |
| `uv sync --locked --extra dev` | 通过，80 packages resolved / 75 checked |
| `uv run ruff check app tests` | 通过 |
| `measure_tool_schemas.py --output /tmp/webvsp-stage1c-schema.json` | 15 tools / 27,574 B，SHA 如上，`unavailable_actions=[]` |
| 指定 6 个测试文件 | 97 passed（15.86 s） |
| `uv run pytest -q` | 616 passed（272.39 s） |
| `agent/backend/.venv/bin/python -m pytest -q agent/evals` | 42 passed（0.11 s） |
| `python3 scripts/check-doc-links.py` | 78 Markdown，0 断链 |
| `python3 scripts/check-python-cycles.py` | 150 Python 模块，0 运行时导入环 |
| `git diff --check` | 通过 |
| 禁改路径差异检查 | `src/`、`Libraries/`、`agent/.data/`、`live_api_table.inc` 差异为 0 |

E2/E9 保持 **`deterministic implementation passed / real provider acceptance pending`**。本批证明的是输入采纳、确定性复算、来源追溯和消息闭环。后续 1D 可以引用现有卡 ID/锁与 `prior_bindings` 内层合同，复用制品中的实际输入和限制，补充 Trait/Blueprint 工程指导。当前工作树保留全部前置改动；本批新增第三方依赖数为 0。
