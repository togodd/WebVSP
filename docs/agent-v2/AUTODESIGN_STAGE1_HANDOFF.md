# 自主设计 Stage 1 交接（1A–1E）

2026-12-04 · 基线提交 `3ff5e618` 加 Gate 0 未提交工作树 · **Stage 1E 最终状态**：S1-A/S1-B 真实 Provider 通过；E2/E9 真实 Provider 失败（超时/超轮，未保存候选或未完成 VLM，见 §8）。E2/E9 不记为通过。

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

## 7. Stage 1D · 9 Trait / 8 Blueprint 与原生双复开

2026-12-04。9 个 Trait 和 8 个 Blueprint 均升级为 `1.1.0`。保留每个 Trait 六文件、Blueprint 六顶层键合同；没有新增顶层工具字段、第三方依赖或 Pack 脚本。完整机器证据见 [Stage 1D 原生与组合记录](evidence/autodesign-stage1d-native.json) 和 [Schema 实测](evidence/autodesign-stage1d-schema.json)。本节追加于既有 1A/1B/1C 记录之后。

### 7.1 工程规则、条件决策、消费者与反例

所有问题先检查任务触发条件；已有用户答复、可核量测或有来源假设可直接消解。纯外形、不相关方法和零放电航段不会引出无关必问项。`checks.yaml` 只指向 `trait_checks.HANDLERS` 中九个有限处理器；未知处理器拒载，Pack 不含表达式求值或可执行代码。`ValidityEngine.assess → ProjectEvidence.evidence_bundle` 是报告/Inspector 的实际消费者，物理工具也在真实求解回执中执行检查。`trait_parameters` 的每份运行时数据先使用锁定包原样 `schema.json` 校验；未锁 Trait、非法单位字段、非有限 JSON 和越界参数均拒绝。

| Trait | 规则 / 条件决策 | 参数与单位；证据字段 / 消费者 | 正例 → 反例 |
| --- | --- | --- | --- |
| `wing_body_blending` | 同一 WING 含融合段只能属于一个气动表示；策略有歧义时才问 | 原生 ID、blend_entity_ids、命名 memberships；`wing_sets` / 原生集合 | 单一 thin 集合通过 → WING_A/blend_1 分属 thin_lifting、thick_body，错误列实体与双方集合 |
| `image_reference_alignment` | 逐图尺度、投影和确认；≤3 轮为产品预算；缺尺度可出比例外形 | m/px、公共参考长度 m、scale_source、透视标定引用；`image_scales` / 视觉门控 | 两张已确认正交图一致 → 同一参考物长度冲突/未确认保留 absolute_dimensions、engineering_conclusions 待核 |
| `vtol_rotor_duct` | 几何与静态估算分开；静态方法选中才问 Adisk/安装修正 | A0/Amin/Ae/Adisk m² 及各自 source；`duct_areas` / `physics.ducted_fan` | 只报 Ae/Amin；有盘面积另报 Ae/Adisk → 缺 Adisk 或仅有开放桨曲线不补涵道性能 |
| `tilt_kinematics` | 固定升力桨无关节问题；真倾转件必须声明轴、随动链和离散净距 | x/y/z、deg、绝对位置 m、方向与间隙 m；`joint_following` / 原生 pose readback | HINGE→BOR→PROP 两姿态通过 → 接错父件的声明子件方向/位置不变，报 did not follow |
| `hybrid_energy_closure` | 单源/多源、峰值/持续、可用/储备、每段分配；实际放电才问倍率 | 复用完整 NetworkMissionInput Schema；W/s/kg/Wh·kg⁻¹/C；`mission_energy` → prior_adoption → close_network_mission | P45B cell_to_pack 进入实际求解 → Cell 直接当 Pack 拒用；0 W 无 C-rate 正常闭合 |
| `relaxed_static_stability` | 几何或局部线性配平不等于闭环安全；仅外观不问控制 | purpose、证据等级、pose、evidence_ref；量纲控制数据仍属既有 physics 合同；`stability_scope` | 外观跳过 → local_linear_trim 的闭环安全声明失败；摘要绕过也拒绝 |
| `vortex_lift_delta` | 显式选择 Polhamus 才问有出处系数与标定域 | 无量纲 k_p/k_v、sweep/alpha deg、Mach、速度 m/s 和 calibration source；`vortex_calibration` 复用 physics.vortex_lift | 有来源的合成标定正例 → 越域/缺标定保持待证；high_alpha_stall_separation 未验证 |
| `supersonic_area_rule` | 面积分布为外形；波阻方法需 Mach≥1.2 与原生引用 | method、Mach、面积分布/波阻引用；`wave_scope` 与 native mission WaveDrag coupling | 特定超声速条件估算 → 外观/跨声速不得记作全机性能测量 |
| `low_observable_shaping` | 公开外形来源、可见特征；检查终点为元数据 | public_sources、observable_features、electromagnetic_RCS=unknown；`appearance_metadata` | 来源与外形特征登记 → rcs_m2 推断失败，输出不生成数值 RCS；摘要绕过也拒绝 |

空 `{}` 只表示程序性发现/外形审阅阶段，不表示工程验证完成。RSS、面积律、公开外形整形政策可在没有额外数值参数时运行；外形任务跳过控制/Mach 等问题。其余 Trait 空输入只返回缺失证据或未选方法，不能伪装成工程正例。需要求解时，energy 的 `mission_input` 和 vortex 的 `physics_input` 含实际严格合同；零放电段不索要 C-rate。

数值分类：正面积/质量等是物理量边界；Polhamus `±25° / Mach 0..0.7` 是保留的实现筛选包络，以 `domain_basis=implementation_screening_envelope` 命名，仍须服从更窄的有出处标定域；Mach≥1.2 是与现有全机消费点一致的方法准入政策；3 轮是产品预算；姿态 `1e-7`、间隙 `1e-8 m` 是测试容差；民用涵道 `0.02..0.04 m` 是夹具显式几何要求，并非文献典型区间。删除原涵道“通用间隙范围”和无出处的面积律 `1.01..5` 全局硬限制。

先验继续引用 1B 的 `prior.molicel.p45b.cell-energy`、`prior.uiuc.apce-10x5.2508.ct`、`prior.uiuc.apce-10x5.2508.cp`；`rules.method_assumptions` 同时记录既有 `card_id/version/card_sha256/source_id`，没有复制或捏造新文献区间。实际采用仍经可信 prior_bindings 校验；Cell→Pack 保留数量、实测装配质量和完整原件/卡片/清单锁。开放桨静态卡不能转为涵道修正。

### 7.2 全部 36 对组合与锁保护

36/36 对接受；这表示声明不矛盾，不表示同一航段内所有方法都适用。每对的实际 compose/锁验证与原因如下（均 `@1.1.0`）。与基线相比组合接受结果没有变化；变更的是删除无出处的通用数值限制及增加方法/证据边界。

| Trait A | Trait B | 结果 / 理由 |
| --- | --- | --- |
| `hybrid_energy_closure@1.1.0` | `image_reference_alignment@1.1.0` | 接受：逐图尺度/投影确认独立于另一方法；比例外形不提升工程证据等级。 |
| `hybrid_energy_closure@1.1.0` | `low_observable_shaping@1.1.0` | 接受：公开外形元数据终点不改变另一方法，电磁性能仍未知。 |
| `hybrid_energy_closure@1.1.0` | `relaxed_static_stability@1.1.0` | 接受：每段守恒能量/先验层级独立于另一方法；不自动补推力或操稳数据。 |
| `hybrid_energy_closure@1.1.0` | `supersonic_area_rule@1.1.0` | 接受：每段守恒能量/先验层级独立于另一方法；不自动补推力或操稳数据。 |
| `hybrid_energy_closure@1.1.0` | `tilt_kinematics@1.1.0` | 接受：离散关节姿态/随动检查独立；能量、气动及控制需各自证据。 |
| `hybrid_energy_closure@1.1.0` | `vortex_lift_delta@1.1.0` | 接受：每段守恒能量/先验层级独立于另一方法；不自动补推力或操稳数据。 |
| `hybrid_energy_closure@1.1.0` | `vtol_rotor_duct@1.1.0` | 接受：每段守恒能量/先验层级独立于另一方法；不自动补推力或操稳数据。 |
| `hybrid_energy_closure@1.1.0` | `wing_body_blending@1.1.0` | 接受：保留单 WING 互斥气动集合策略；另一 Trait 不重新分配实体。 |
| `image_reference_alignment@1.1.0` | `low_observable_shaping@1.1.0` | 接受：逐图尺度/投影确认独立于另一方法；比例外形不提升工程证据等级。 |
| `image_reference_alignment@1.1.0` | `relaxed_static_stability@1.1.0` | 接受：逐图尺度/投影确认独立于另一方法；比例外形不提升工程证据等级。 |
| `image_reference_alignment@1.1.0` | `supersonic_area_rule@1.1.0` | 接受：逐图尺度/投影确认独立于另一方法；比例外形不提升工程证据等级。 |
| `image_reference_alignment@1.1.0` | `tilt_kinematics@1.1.0` | 接受：逐图尺度/投影确认独立于另一方法；比例外形不提升工程证据等级。 |
| `image_reference_alignment@1.1.0` | `vortex_lift_delta@1.1.0` | 接受：逐图尺度/投影确认独立于另一方法；比例外形不提升工程证据等级。 |
| `image_reference_alignment@1.1.0` | `vtol_rotor_duct@1.1.0` | 接受：逐图尺度/投影确认独立于另一方法；比例外形不提升工程证据等级。 |
| `image_reference_alignment@1.1.0` | `wing_body_blending@1.1.0` | 接受：保留单 WING 互斥气动集合策略；另一 Trait 不重新分配实体。 |
| `low_observable_shaping@1.1.0` | `relaxed_static_stability@1.1.0` | 接受：公开外形元数据终点不改变另一方法，电磁性能仍未知。 |
| `low_observable_shaping@1.1.0` | `supersonic_area_rule@1.1.0` | 接受：公开外形元数据终点不改变另一方法，电磁性能仍未知。 |
| `low_observable_shaping@1.1.0` | `tilt_kinematics@1.1.0` | 接受：公开外形元数据终点不改变另一方法，电磁性能仍未知。 |
| `low_observable_shaping@1.1.0` | `vortex_lift_delta@1.1.0` | 接受：公开外形元数据终点不改变另一方法，电磁性能仍未知。 |
| `low_observable_shaping@1.1.0` | `vtol_rotor_duct@1.1.0` | 接受：公开外形元数据终点不改变另一方法，电磁性能仍未知。 |
| `low_observable_shaping@1.1.0` | `wing_body_blending@1.1.0` | 接受：保留单 WING 互斥气动集合策略；另一 Trait 不重新分配实体。 |
| `relaxed_static_stability@1.1.0` | `supersonic_area_rule@1.1.0` | 接受：独立方法假设键及证据等级；无共享矛盾赋值、无同 method 空交集。 |
| `relaxed_static_stability@1.1.0` | `tilt_kinematics@1.1.0` | 接受：离散关节姿态/随动检查独立；能量、气动及控制需各自证据。 |
| `relaxed_static_stability@1.1.0` | `vortex_lift_delta@1.1.0` | 接受：独立方法假设键及证据等级；无共享矛盾赋值、无同 method 空交集。 |
| `relaxed_static_stability@1.1.0` | `vtol_rotor_duct@1.1.0` | 接受：独立方法假设键及证据等级；无共享矛盾赋值、无同 method 空交集。 |
| `relaxed_static_stability@1.1.0` | `wing_body_blending@1.1.0` | 接受：保留单 WING 互斥气动集合策略；另一 Trait 不重新分配实体。 |
| `supersonic_area_rule@1.1.0` | `tilt_kinematics@1.1.0` | 接受：离散关节姿态/随动检查独立；能量、气动及控制需各自证据。 |
| `supersonic_area_rule@1.1.0` | `vortex_lift_delta@1.1.0` | 接受：不同 method 的适用域分别保留；不能将低速涡升力用于超声速面积律工况。 |
| `supersonic_area_rule@1.1.0` | `vtol_rotor_duct@1.1.0` | 接受：独立方法假设键及证据等级；无共享矛盾赋值、无同 method 空交集。 |
| `supersonic_area_rule@1.1.0` | `wing_body_blending@1.1.0` | 接受：保留单 WING 互斥气动集合策略；另一 Trait 不重新分配实体。 |
| `tilt_kinematics@1.1.0` | `vortex_lift_delta@1.1.0` | 接受：离散关节姿态/随动检查独立；能量、气动及控制需各自证据。 |
| `tilt_kinematics@1.1.0` | `vtol_rotor_duct@1.1.0` | 接受：离散关节姿态/随动检查独立；能量、气动及控制需各自证据。 |
| `tilt_kinematics@1.1.0` | `wing_body_blending@1.1.0` | 接受：保留单 WING 互斥气动集合策略；另一 Trait 不重新分配实体。 |
| `vortex_lift_delta@1.1.0` | `vtol_rotor_duct@1.1.0` | 接受：独立方法假设键及证据等级；无共享矛盾赋值、无同 method 空交集。 |
| `vortex_lift_delta@1.1.0` | `wing_body_blending@1.1.0` | 接受：保留单 WING 互斥气动集合策略；另一 Trait 不重新分配实体。 |
| `vtol_rotor_duct@1.1.0` | `wing_body_blending@1.1.0` | 接受：保留单 WING 互斥气动集合策略；另一 Trait 不重新分配实体。 |

显式注入 `tilt_kinematics.set_policy.same_wing=split` 与 `wing_body_blending` 组合，返回 `PACK_RULE_CONFLICT`，消息含双方 `tilt_kinematics@1.1.0` / `wing_body_blending@1.1.0`。合成同方法 Mach 域与 Polhamus 包络不相交时，保留双方归因，`unavailable_methods` 显式记录空域；实际 physics 调用在进入计算前返回 `PACK_METHOD_UNAVAILABLE`。旧任务仍按 `id/version/sha256` 验锁；测试把新版本升至 1.2.0，旧 1.1.0 锁返回 `PACK_LOCK_MISMATCH`，新锁可用。1.0.0 老锁同样不会被静默改写；按 1A 的精确旧版重放/新任务恢复规则处理。

### 7.3 八蓝图与独立自由组合：声明 → 两次原生读回

通用夹具在任何创建前完整拓扑排序；未知父件或成环立即失败。行为只按部件类型、角色、朝向和 parent_id 分派。8+1 使用 Chromium + WASM，构建 Worker 与两次复开分别为独立引擎；每个模型两次读取同一冻结字节并重算 SHA-256，外网请求为 0。断言从声明父件、集合、数量、翼面/旋翼朝向和尺寸分别比对每次复开；姿态方向另外用声明轴的 Rodrigues 旋转预测。随机原生 ID 通过逻辑部件名映射，跨构建不要求 ID 相同。

`free-combination` 有自己的民用 survey 部件与 3 个 Trait，**未读任何 Blueprint**。测试在建立新 trait-only registry、自由组合及整个原生运行期间，使 Python 读取任意 `blueprints/*.yaml`（文本或字节）都会抛异常；并主动读取一次证明护栏生效。八蓝图的声明先行读取，自由组合没有借用它们的骨架。

下表 SHA 为完整 64 个十六进制字符（SHA-256）。两次复开实测父件/集合/参数/姿态及原生 ID 映射均保存在机器记录；原始 `.vsp3` 在本次导出的本地临时路径中可按 SHA 复核，临时验收 home 已独立清理。

| 冻结模型 | SHA-256 | 声明→第一次→第二次 | 证据级别 |
| --- | --- | --- | --- |
| `conventional-fixed-wing` | `fa7c64478651fbc6a2de6f62e05aae05181c72bc4dcba26993adcde4d2f98bf3` | 父件/集合/朝向/关键量一致；固定构型，无关节 | `geometry_only` |
| `flying-wing-bwb` | `ffcc3d3d1c0c3ea5c8d1ec3bfd7091ae9b4b6a5404e93ad9955131e920c288fa` | 父件/集合/朝向/关键量一致；固定构型，无关节 | `geometry_only` |
| `quadrotor-multirotor` | `4c1a11ee7b5306f9c3d179835efce5d2b19b6758a8831df2da8aa976842097e9` | 父件/集合/朝向/关键量一致；固定构型，无关节 | `geometry_only` |
| `lift-cruise-evtol` | `863e4b8a3d0d381c1d0a3f28e62367e271c057453ecea60e36a355b1bcca3f29` | 父件/集合/朝向/关键量一致；固定构型，无关节 | `geometry_only` |
| `vbot-ducted-vtol-like` | `eeb89d4ee03002d72e7871d2a9a00efba9bb74218621b50186b84d911386075b` | 父件/集合/朝向/关键量一致；两姿态随动与净距一致 | `geometry_only` |
| `f16-like` | `33faea574a1cd29c4d95625536d06868f596eb71745b82620a85f519d3be2614` | 父件/集合/朝向/关键量一致；固定构型，无关节 | `geometry_only` |
| `mirage2000-like` | `941c77d03b91b2040733cc1e8d524a2f3545d493d924491fe358a6d61fecdf57` | 父件/集合/朝向/关键量一致；固定构型，无关节 | `geometry_only` |
| `j20-like` | `7dc8e666fb2f8443463e0a46df9abe84a16a22ca0912e7dda48bef70d8e56b65` | 父件/集合/朝向/关键量一致；固定构型，无关节 | `geometry_only` |
| `free-combination` | `d785d00a7bfbc7c5304b6a3bf46b0a11909948ba7988fedb884595e10182a365` | 父件/集合/朝向/关键量一致；固定构型，无关节 | `geometry_only` |

集合缩写：T=`stage2_thin_lifting`，B=`stage2_thick_body`，P=`stage2_propulsor`，I=`stage2_internal_non_aero`。父件用 `child→parent`，未列出的根件为无父件。下表“读回1/2”分别由各次原生结果生成。

| 模型 | 声明父件 | 读回1 / 读回2 父件 | 声明集合 = 读回1 = 读回2 |
| --- | --- | --- | --- |
| conventional-fixed-wing | wing→body; tail→body; fin→body; cruise_prop→body | wing→body; tail→body; fin→body; cruise_prop→body / wing→body; tail→body; fin→body; cruise_prop→body | T:wing,tail,fin; B:body; P:cruise_prop |
| flying-wing-bwb | 根翼，无独立尾件 | 根翼，无独立尾件 / 根翼，无独立尾件 | T:wing |
| quadrotor-multirotor | rotor_0→body; rotor_1→body; rotor_2→body; rotor_3→body | rotor_0→body; rotor_1→body; rotor_2→body; rotor_3→body / rotor_0→body; rotor_1→body; rotor_2→body; rotor_3→body | B:body; P:rotor_0,rotor_1,rotor_2,rotor_3 |
| lift-cruise-evtol | wing→body; rotor_0→body; rotor_1→body; rotor_2→body; rotor_3→body; cruise_prop→body | wing→body; rotor_0→body; rotor_1→body; rotor_2→body; rotor_3→body; cruise_prop→body / wing→body; rotor_0→body; rotor_1→body; rotor_2→body; rotor_3→body; cruise_prop→body | T:wing; B:body; P:cruise_prop,rotor_3,rotor_0,rotor_2,rotor_1 |
| vbot-ducted-vtol-like | tilt→body; duct→tilt; rotor_0→duct; duct_2→tilt; rotor_1→duct_2 | tilt→body; duct_2→tilt; rotor_1→duct_2; duct→tilt; rotor_0→duct / tilt→body; duct_2→tilt; rotor_1→duct_2; duct→tilt; rotor_0→duct | B:duct_2,duct,body; P:rotor_0,rotor_1; I:tilt |
| f16-like | wing→body; tail→body; fin→body; inlet→body | wing→body; tail→body; fin→body; inlet→body / wing→body; tail→body; fin→body; inlet→body | T:tail,fin,wing; B:body,inlet |
| mirage2000-like | wing→body; fin→body | wing→body; fin→body / wing→body; fin→body | T:fin,wing; B:body |
| j20-like | wing→body; canard→body; fin→body; bay→body | wing→body; canard→body; fin→body; bay→body / wing→body; canard→body; fin→body; bay→body | T:fin,canard,wing; B:body; I:bay |
| free-combination | survey_wing→civil_body; survey_fin→civil_body; survey_prop→civil_body | survey_wing→civil_body; survey_fin→civil_body; survey_prop→civil_body / survey_wing→civil_body; survey_fin→civil_body; survey_prop→civil_body | T:survey_wing,survey_fin; B:civil_body; P:survey_prop |

| 模型 | 声明翼面/旋翼与关键量（m / m²） | 读回1 | 读回2 |
| --- | --- | --- | --- |
| conventional-fixed-wing | 水平翼2/垂直翼1/独立旋翼1；L=6, b=10, S=12 | 水平翼2/垂直翼1/独立旋翼1；L=6, b=10, S=12 | 水平翼2/垂直翼1/独立旋翼1；L=6, b=10, S=12 |
| flying-wing-bwb | 水平翼1/垂直翼0/独立旋翼0；无机身长度目标, b=14, S=32 | 水平翼1/垂直翼0/独立旋翼0；b=14, S=32 | 水平翼1/垂直翼0/独立旋翼0；b=14, S=32 |
| quadrotor-multirotor | 水平翼0/垂直翼0/独立旋翼4；L=2（无翼展/翼面积目标） | 水平翼0/垂直翼0/独立旋翼4；L=2 | 水平翼0/垂直翼0/独立旋翼4；L=2 |
| lift-cruise-evtol | 水平翼1/垂直翼0/独立旋翼5；L=6, b=10, S=12 | 水平翼1/垂直翼0/独立旋翼5；L=6, b=10, S=12 | 水平翼1/垂直翼0/独立旋翼5；L=6, b=10, S=12 |
| vbot-ducted-vtol-like | 水平翼0/垂直翼0/独立旋翼2；L=3（无翼展/翼面积目标） | 水平翼0/垂直翼0/独立旋翼2；L=3 | 水平翼0/垂直翼0/独立旋翼2；L=3 |
| f16-like | 水平翼2/垂直翼1/独立旋翼0；L=15.06, b=9.96, S=27.87 | 水平翼2/垂直翼1/独立旋翼0；L=15.06, b=9.96, S=27.87 | 水平翼2/垂直翼1/独立旋翼0；L=15.06, b=9.96, S=27.87 |
| mirage2000-like | 水平翼1/垂直翼1/独立旋翼0；L=14.36, b=9.13, S=41 | 水平翼1/垂直翼1/独立旋翼0；L=14.36, b=9.13, S=41 | 水平翼1/垂直翼1/独立旋翼0；L=14.36, b=9.13, S=41 |
| j20-like | 水平翼2/垂直翼1/独立旋翼0；L=20.4, b=13.5, S=65 | 水平翼2/垂直翼1/独立旋翼0；L=20.4, b=13.5, S=65 | 水平翼2/垂直翼1/独立旋翼0；L=20.4, b=13.5, S=65 |
| free-combination | 水平翼1/垂直翼1/独立旋翼1；L=4, b=7, S=10 | 水平翼1/垂直翼1/独立旋翼1；L=4, b=7, S=10 | 水平翼1/垂直翼1/独立旋翼1；L=4, b=7, S=10 |

主翼/平尾为水平面；垂尾为 `X_Rel_Rotation=90°` 且关闭对称。普通固定升力旋翼为 `Y_Rel_Rotation=-90°`，独立巡航推进为 0°；四旋翼有 4 个不同原生实体，位置来自显式部件声明。lift-cruise 为 4 固定升力桨 + 1 独立巡航桨，不引入关节。BWB 的一个主承力 WING 带 elevon 子面及 pitch/roll 控制组，无独立尾件；控制组存在仍不证明操稳。

民用双涵道案例严格为 `body→HINGE(tilt)→BOR(duct/duct_2)→PROP(rotor_0/rotor_1)`；两个旋翼均保留各自 BOR 父件。下表以两次复开的实际绝对位置/方向展示非零随动，方向变化范数约 √2，两个模型半径净距均保持 0.03 m（显式夹具几何要求）。

| 组件 / 姿态 | 声明关系 | 读回1：位置 m；方向；净距 m | 读回2 |
| --- | --- | --- | --- |
| duct / cruise | y 轴 0°；所属父件不变 | (1,-2,0); (1,0,0); — | (1,-2,0); (1,0,0); — |
| rotor_0 / cruise | y 轴 0°；所属父件不变 | (1.23980526,-2,0); (1,0,0); 0.030000000000000027 | (1.23980526,-2,0); (1,0,0); 0.030000000000000027 |
| duct_2 / cruise | y 轴 0°；所属父件不变 | (1,2,0); (1,0,0); — | (1,2,0); (1,0,0); — |
| rotor_1 / cruise | y 轴 0°；所属父件不变 | (1.23980526,2,0); (1,0,0); 0.030000000000000027 | (1.23980526,2,0); (1,0,0); 0.030000000000000027 |
| duct / hover | y 轴 90°；所属父件不变 | (1,-2,0); (6.123234e-17,0,-1); — | (1,-2,0); (6.123234e-17,0,-1); — |
| rotor_0 / hover | y 轴 90°；所属父件不变 | (1,-2,-0.239805265); (6.123234e-17,0,-1); 0.030000000000000027 | (1,-2,-0.239805265); (6.123234e-17,0,-1); 0.030000000000000027 |
| duct_2 / hover | y 轴 90°；所属父件不变 | (1,2,0); (6.123234e-17,0,-1); — | (1,2,0); (6.123234e-17,0,-1); — |
| rotor_1 / hover | y 轴 90°；所属父件不变 | (1,2,-0.239805265); (6.123234e-17,0,-1); 0.030000000000000027 | (1,2,-0.239805265); (6.123234e-17,0,-1); 0.030000000000000027 |

原生失败反例实际把 duct 接到 HINGE 外的父件，仍声明其为随动子件；角度 0°→90° 时原生位置 `(0,-2,0)`、方向 `(1,0,0)` 不变，受控处理器报告 `declared child duct did not follow native hinge`。恢复正确父件/相对变换后才冻结正例。没有把转子直接挂到 HINGE。需要说明：直接 HINGE 子件的原生实现强制采用关节矩阵，简单关闭 Attach 标志不足以制造未随动反例；因此最终反例使用真实的错误接线。

3 个公开轮廓样例 `f16-like / mirage2000-like / j20-like` 全部停留在 `geometry_only`。来源沿用公开 USAF / Dassault / 公开 J-20 页面，矩阵保留名义整体尺寸、示意截面/后掠假设及 J-20 公共估计不确定度；不声称照片轮廓拟合或任何机密/实测气动、安装推进、电磁、闭环控制性能。

### 7.4 模型消息、Schema 与最终验收

完整 Pack Schema、规则、指导和 Blueprint 骨架进入本项目 `pack_guidance_json`，可经实际 `vsp_inspect(action="artifact", artifact_ref=…, query="packs[0].schema.type")` 等路径回读。紧凑模型消息保留包 ID/版次、条件决策、下一步、完整适用域端点和详情制品引用。测试通过真实 `pack_catalog / pack_load → AgentContextMiddleware` 检查下一次 provider 消息，而不是只测内部字典。

| 消息样本 | 最大 UTF-8 B |
| --- | --- |
| pack_catalog | 3419 |
| pack_load（逐步锁入 9 Trait 及全部 8 Blueprint） | 3492 |
| 全部捕获消息 | 3492（≤3500） |

顶层 Schema：**15 tools / 27,574 B / unavailable_actions=[]**；增长 **0 B**。SHA-256 `d1bad5bbf3d0f2fa479c9f05d5752c1003e2e156768364cf58af042c32cb1d90`。1B 的 10 张已核卡及清单未修改。

验收使用唯一 `mktemp` 创建的 `WEBVSP_AGENT_HOME`、`TMPDIR=/tmp`、`WEBVSP_DISABLE_AUTO_MEMORY=1`、`WEBVSP_DISABLE_HOUSEKEEPING=1`；最终脚本用 EXIT trap 清理该 home。Chromium Socket 路径没有使用较长临时 home。

初次全量为 636 passed / 1 failed，定位为旧 Stage 1 夹具的 `metrics.poses` 边界摘要被误当新关节重放请求。驱动已按显式 `geom_id / poses_deg / children` 请求合同筛选；修复后单独重跑旧 5 组原生夹具，并重新执行下列完整验收。

| 命令 | 最终实测 |
| --- | --- |
| `uv sync --locked --extra dev` | Checked 75 packages in 0.37ms |
| `uv run ruff check app tests` | All checks passed! |
| `measure_tool_schemas.py --output /tmp/webvsp-stage1d-schema.json` | 15 tools / 27,574 B / unavailable_actions=[] |
| `旧 5 组原生夹具（test_universal_stage1_geometry.py）` | 1 passed in 48.09s |
| `指定 6 个测试文件` | 75 passed in 194.31s (0:03:14) |
| `uv run pytest -q（全量后端）` | 637 passed in 347.87s (0:05:47) |
| `agent/backend/.venv/bin/python -m pytest -q agent/evals` | 42 passed in 0.12s |
| `python3 scripts/check-doc-links.py` | 78 Markdown files; 0 missing local targets (heading fragments excluded) |
| `python3 scripts/check-python-cycles.py` | 151 Python modules; 0 runtime import cycles |
| `git diff --check` | 通过 |
| 禁改路径检查 | `src/`、`Libraries/`、`agent/.data/`、`live_api_table.inc` 均无改动 |

E2/E9 保持 **`deterministic implementation passed / real provider acceptance pending`**。本批完成声明、受控消费、先验边界、独立原生冻结/复开及模型消息闭环；没有开展真实 Provider 验收。工作仅留在当前工作树；未提交、未推送、未覆盖外部容器。

## 8. Stage 1E · 四套 Skill、对话与真实 Provider 验收

2026-12-04。基线为提交 `5639c2e0` 加 Stage 1A–1D 未提交工作树。本批未提交、未推送、未覆盖外部容器；未修改 `src/`、`Libraries/`、`agent/.data/`、`web/wasm/engine/live_api_table.inc`；未引入第三方依赖。

**结论先行**：四套 Skill 与 6 类对话矩阵的软件闭环通过；真实 Provider 的 S1-A、S1-B 通过；E2、E9 **没有通过**（超时、超轮，未保存候选或未完成 VLM），因此 E2/E9 记为 **`deterministic implementation passed / real provider acceptance failed`**，不写成通过。失败原始轨迹和每次尝试均保留在独立证据目录。

### 8.1 改动文件与接口决策

| 文件 | 本批工作 |
| --- | --- |
| `agent/skills/*/SKILL.md`、`references/*` | 四套 Skill 升级；常驻正文只保留使用时机、关键决策流和红线，配方/原语签名移入按需参考。新增 P45B 采用、P45B 任务配方、越域边界三份可独立加载的小参考，避免一次 ToolMessage 截断完整配方。 |
| `agent/backend/app/agent3/model_tools.py` | 新增按发布 Schema 进行的 wire 标量修复：只把声明为 number/integer/boolean 的字符串解码，只把声明为 object/array 的 JSON 文本解码；`"1.00 kg"` 仍由严格动作模型拒绝。`task_update` 的 `stages/constraints/evidence_refs/expected_version` 在 JSON Schema 前修复。 |
| `agent/backend/app/agent3/design/physics_tool.py` | `PhysicsInput.parameters` 接受 provider 的 JSON 对象字符串；mission 参数在进入 `NetworkMissionInput` 前按该方法 Schema 做同样的 wire 标量修复。发布 Schema 不变。 |
| `agent/backend/tests/test_autodesign_stage1e_conversation.py` | 6 类普通对话场景加 1 个真实 provider 传输回归；验证采用链、自由组合、越域拒绝、重新称重、短路径和故障边界。 |
| `agent/backend/tests/test_agent3_tool_contracts.py` | 把 `task_update` 的 JSON-string 回归推进到真实 `resolve_call`，防止 Schema 在动作模型之前拒绝 provider 传输形式。 |
| `agent/evals/platform_metrics.py`、`test_platform_metrics.py` | 新增 `require_question` 与 `require_prior_adoption` 检查：S1-A 必须真的提问，且 receipt 必须有 adopted 卡、解析后的 162 Wh/kg、1.00 kg 和工程制品；不再套用 E9 的原生建模断言。 |
| `agent/evals/stage1-cases.json` | 新增 S1-A/S1-B 的可复现评测清单；题干不含工具名、Pack ID 或答案，答案只提供任务/电池输入。 |
| `web/frontend/scripts/e2e/agent-platform-run.mjs` | 支持 `text_attachments` 上传并随 turn 发送；证据收集加入 `engineering_physics_json` 与 `pack_guidance_json` 制品。仅评测驱动，不改变产品路径。 |
| `agent/skills/openvsp-native-modeling/SKILL.md` | 保留既有 7 个核心 `vk.*` 签名，补回“Readback must match”回归语义；正文 2,222 B。 |
| `docs/agent-v2/evidence/autodesign-stage1e-provider.json` | 本批真实 Provider 的紧凑证据摘要；原始轨迹保留在独立证据目录。 |

**兼容性决策**

- 顶层工具仍为 **15 个**；Schema **27,574 B**、SHA-256 `d1bad5bbf3d0f2fa479c9f05d5752c1003e2e156768364cf58af042c32cb1d90`、`unavailable_actions=[]`，本批 **0 B 增长**。
- wire 修复不改变任何发布 Schema；只接受 provider 已实际发送的 JSON-string 形式。带单位的字符串、越界值、额外字段和错误枚举仍由原严格合同拒绝。
- 四份 `SKILL.md` 均 `< 2,800 B`；`knowledge(action="skill_load")` + `project_output` 后 `truncated=False`。最大的按需参考正文 2,601 B，投影后 3,370 B，仍 `< 3,500 B`。
- 评测用例 S1-A/S1-B 是新增题号，不改变 E1–E9 的既有上限和判定；E2 仍为 18 轮，E9 仍为 30 轮。

### 8.2 四套 Skill 与按需参考

| Skill | `SKILL.md` UTF-8 B | 参考文件数 | 参考总字节 | 关键内容 |
| --- | ---: | ---: | ---: | --- |
| `aircraft-concept-design` | 2,135 | 13 | 15,465 | Trait/Blueprint → 先验卡 → `flight_mechanics` 采用链；P45B 任务配方；无命中/越域分支；自由组合与短路径。 |
| `openvsp-native-modeling` | 2,222 | 4 | 10,502 | 7 个核心 `vk.*` 签名；7 个通用原语签名；`HINGE → BOR → PROP` 可动链与原生读回；CSP 拒绝时降级到 `vsp_design`。 |
| `aero-stability-analysis` | 1,473 | 6 | 8,911 | 先读 `physics(method="contract")`；区分 screening 与 native；同快照参考量、单位、残差与收敛；真实可执行方法名。 |
| `verification-and-delivery` | 1,311 | 3 | 3,084 | 逐项来源分类、工况、快照、`validity`、`missing_evidence`、覆盖历史；制品回读与 `save_candidate` 交付。 |

全部 30 个 Skill 文档（4 个常驻 + 26 个参考）中的 **25 个 `Recipe:` JSON 块**都经过 `test_agent3_skills.py` 的真实 `resolve_call` 与动作验证器；`flight_mechanics` 配方真实执行返回 `ok=True`，且不破坏内置只读、自定义覆盖和运行期 digest 固定行为。

### 8.3 对话与反例矩阵

`test_autodesign_stage1e_conversation.py` 使用真实 `AgentContextMiddleware`、真实工具注册表和持久化任务状态；题干不含工具名、Pack ID 或答案。

| 场景 | 断言 |
| --- | --- |
| 民用观测任务 + P45B 附件 | 主动锁 `hybrid_energy_closure`；检索 `prior.molicel.p45b.cell-energy`；10 芯/1.00 kg 经 `cell_to_pack` 得到 162 Wh、162 Wh/kg；保存 `engineering_physics_json`；`vsp_inspect(action="artifact")` 读回 `original_sha256`；每条 ToolMessage `<= 3,500 B`。 |
| 固定升力桨 + 独立巡航桨 | 自由组合仅锁所需 Trait；不读 Blueprint；不强加倾转、混动或性能数值；冻结几何可独立复开。 |
| APC 10x5 静态数据用于涵道巡航 | 命中 `prior.uiuc.apce-10x5.2508.*`；说明开放桨静态与涵道巡航的对象/工况差异；拒绝采纳并保留缺项；不生成不适用数值。 |
| 包装后重新称重 | 恢复原任务与 Pack 锁；旧制品保留；1.15 kg 生成新制品并重算；已答问题不重复询问；`task_brief` 保留 `hybrid_energy_closure@1.1.0`。 |
| 200 km/h 换算与列出文件 | 直接答复；Pack、KB、solver 额外调用均为 0；任务不产生锁或工程制品。 |
| 损坏摘要、单位混淆、冲突来源、项目隔离 | 损坏清单在检索前拒绝；`"1.00 kg"` 仍被严格合同拒绝；跨项目制品返回 `ARTIFACT_NOT_FOUND`；无重复审批。 |

**本批真实 Provider 暴露并修复的传输问题**

1. `flight_mechanics(action="physics", method="mission")` 的 `parameters` 被模型序列化为 JSON 字符串，13 轮内反复 `INVALID_ARGUMENT`。修复为在发布 Schema 前解码对象字符串，并保留方法合同的严格校验。
2. `task_update` 的 `expected_version`、`stages` 被序列化为字符串，任务版本 CAS 无法通过。修复为在 wire 层解析，`TaskUpdate` 的动作模型仍做逐字段校验。
3. mission 内部的数值字段（如 `battery_specific_energy_wh_kg: "162.0"`、`battery_usable_fraction: "0.8"`）被字符串化。修复为按目标 Schema 只转换 number/integer/boolean，`"1.00 kg"` 等单位字符串不转换。
4. 4.9 KB 的 P45B 参考在一次 `knowledge(skill_load)` 中被投影截断，模型看不到完整 mission 形状。拆成 3 份参考后，最大正文 2,601 B、投影 3,370 B、`truncated=False`，S1-A 从 48 轮降到 12 轮。

### 8.4 真实 Provider 验收

**环境与 preflight。** S1-A/S1-B 使用 `agent/evals/stage1-cases.json`（`--manifest`），E2/E9 使用 `agent/evals/platform-cases.json`。配置模型 `deepseek-v4.1-flash`，reasoning effort `none`；cgroup `MemoryHigh=2.5G / MemoryMax=3G / MemorySwapMax=0`。配置的 HTTP 代理 `host.docker.internal:10808` 在重试时不可达（`PROVIDER_CONNECTION_FAILED`，0.024 s），因此对 `opencode.ai` 使用 `no_proxy` 直连；独立 preflight 直连成功，耗时 5.38 s，返回 `READY`。所有真实运行仍使用唯一临时 `WEBVSP_AGENT_HOME`、`TMPDIR=/tmp`、`WEBVSP_DISABLE_AUTO_MEMORY=1`、`WEBVSP_DISABLE_HOUSEKEEPING=1`。

源码冻结提交 `5639c2e039e881ea5ee4458ae5f589584a07d393`；冻结源码/技能摘要 `e3a9961783dfdef756e8b183f2ebd85c4d23a3ae9f30385d3d0bc6f6efbf52f2`；先验发布 `1d7c2089907ad8b39c137e2b386b88daac1bcbf92b23e3278ff8a18cdbc17b81`。

| 用例 | 结果 | 模型轮数 | 输入/输出 Token | 耗时 | Solver | 判定要点 |
| --- | --- | ---: | ---: | ---: | ---: | --- |
| S1-A | **通过** | 12 | 175,312 / 4,559 | 99.3 s | 0 | 提问题并收到回答；`prior.molicel.p45b.cell-energy` 为 adopted；`resolved_inputs` 为 162 Wh/kg、1.00 kg；制品 `6a724a29a9a54c298e1ded11024ca9b9`；ToolMessage 最大 3,486 B。 |
| S1-B | **通过** | 4 | 46,644 / 1,807 | 42.0 s | 0 | 先经 `knowledge(action="kb_search", collection="engineering_priors")` 命中 APC 10x5 静态卡；随后明确拒绝把开放桨静态数据用于涵道巡航；只读，无建模/求解；ToolMessage 最大 3,046 B。 |
| E2 | **失败** | 21 | 473,393 / 9,070 | 360.8 s | 0 | `timeout`；超过 18 轮和 180 s；未保存 `/work/e2-conventional.vsp3`；未完成 VLM；`vsp_python` 5 次、`vsp_analyze` 4 次失败重试；仅 `comp_mass` 原生证据成立。 |
| E9 | **失败** | 39 | 1,180,756 / 23,274 | 361.5 s | 0 | `timeout`；超过 30 轮和 360 s；任务确认已通过（question 31 < build 64）；但未生成两个候选、未保存 `.vsp3`、未跑 VLM/`vsp_compare`。 |

**Stage 1E-Fix 门禁校准（上表为原始 1E，不覆盖历史失败）**

| 项目 | 修改前 | 修改后 | 理由 |
| --- | --- | --- | --- |
| `SKILL.md` | `< 2,800 B` | `≤ 12,000 B`，整篇加载无截断 | 保留可复制的建模、保存和求解配方。 |
| 模型可见 ToolMessage | `≤ 3,500 B` | 常规 `≤ 12,000 B`；按需 Skill、Pack 和合同 `≤ 16,000 B` | 保留方法上下文；大数组、超大报文和显式小预算仍裁剪。标量运算保留紧凑投影。 |
| 顶层 Schema | 15 工具 / `≤ 28,000 B` | `≤ 18` 工具 / `≤ 40,000 B`；实测仍 **15 / 27,574 B**、相同 SHA、无不可用动作 | 不再因几十字节删掉防错说明，本次不加工具、不改 Schema。 |
| `AGENT_PROMPT` | `< 2,200 B` | `≤ 6,000 B` | 为稳定流程提示预留空间。 |
| E2 / E9 | 18 / 30 轮；`< 180 / 360 s` | **18 / 30 轮不变**；`< 360 / 540 s` | 吸收远端 API 延迟，不以额外轮数掩盖空转。 |

原始轨迹定位两类回归：E9 丢失 `vk` 可复制示例后改用底层 XSec 试探；E2 丢失薄面集合、Alpha 和句柄护栏后，触发配置错误及 `CLtot` 非有限。修复恢复两份 Skill 的直接指导；非有限传输错误与无效结果提示检查薄面集合、手工参考量，不接纳失败系数。标准收敛仍为 `log10(MaxResidual) ≤ -2`；既有探索性标注、独立复开与独立 sweep 规则不变。包与先验锁、来源层级、CSP、项目隔离均未放宽。

**原始 1E cgroup 峰值（无 OOM、无 Swap 增长）**

| 用例 | 可用内存最低值 | 进程树峰值 | Swap 增长 | OOM |
| --- | ---: | ---: | ---: | --- |
| S1-A | 9,736,613,888 B | 785,112,064 B | 0 | 未触发 |
| S1-B | 9,675,698,176 B | 789,190,656 B | 0 | 未触发 |
| E2 | 9,256,255,488 B | 1,213,782,016 B | 0 | 未触发 |
| E9 | 9,459,544,064 B | 1,067,079,680 B | 0 | 未触发 |

**失败尝试分类（全部保留）**

| 证据目录 | 失败类别 | 说明 |
| --- | --- | --- |
| `provider-S1/S1-A-r1` | provider 传输 + 预算 | `parameters` 为 JSON 字符串，13 轮重复 `INVALID_ARGUMENT`；任务 blocked/cancelled。 |
| `provider-S1-r2/S1-A-r1` | preflight | 配置代理不可达，`/api/agent3/provider/test` HTTP 502；未发起模型调用。 |
| `provider-S1-direct/S1-A-r1` | wire 类型 | `task_update.expected_version/stages` 为字符串，6 次失败后 cancelled；同批 S1-B 的 `source_citation` 因未读取上传资料失败。 |
| `provider-S1-r4-direct/S1-A-r1` | 用例判定 | 模型已完成提问和筛选，但旧 S1-A 继承了 E9 的原生 build/`vsp_compare` 断言；已改为专用 `require_prior_adoption`。 |
| `provider-S1-r5-direct/S1-A-r1` | 模型轮数 | 内部数值/对象字符串导致 7 次 `physics_compute` 失败；48 轮、330 s、waiting_question。 |
| `provider-S1-final/S1-B-r1` | 瞬时 preflight | 串行组合运行的第二题 `/api/agent3/provider/test` 返回 502；单独重跑 S1-B 在 `provider-S1-B-final` 通过。 |
| `provider-S1-B-r2-direct` | 检索集合 + 轮数 | `kb.search` 未指定 `engineering_priors`，46 轮后 timeout；同时触发 `pack.catalog` 非只读判定。 |
| `provider-S1-B-r4-direct` | 工具选择 | 模型选择 `flight_mechanics(action="priors")` 方法目录，误判“没有卡”；已把题干改为“知识库检索，不要使用方法目录”。 |

### 8.5 全量验收

在唯一 `mktemp` 临时 home、`TMPDIR=/tmp`、`WEBVSP_DISABLE_AUTO_MEMORY=1`、`WEBVSP_DISABLE_HOUSEKEEPING=1` 下执行。前端构建和六项门禁与后端分开记录；真实 Provider 证据不与脚本/原生证据混写。

| 命令 | 本批实测 |
| --- | --- |
| `uv sync --locked --extra dev` | `Resolved 80 packages in 1ms; Checked 75 packages in 9ms` |
| `measure_tool_schemas.py --output .../schema.json` | 15 tools / 27,574 B / SHA-256 `d1bad5bb…cb1d90` / `unavailable_actions=[]` |
| `uv run ruff check app tests` | `All checks passed!` |
| 定向回归（12 个文件） | `207 passed in 219.65 s (0:03:39)` |
| `uv run pytest -q`（全量后端） | `646 passed in 355.04 s (0:05:55)` |
| `agent/backend/.venv/bin/python -m pytest -q agent/evals` | `43 passed in 0.13 s` |
| `python3 web/wasm/engine/audit_live_api.py` | `780 bridged functions, 122 shapes, 0 problem(s)` |
| `npm --prefix web/frontend run typecheck` | 0（`tsc -b` 完成） |
| `npm --prefix web/frontend run check:cycles` | 0 |
| `npm --prefix web/frontend run lint` | 0（项目既有 warning 不计为失败） |
| `npm --prefix web/frontend test` | 0（92 files / 815 tests passed） |
| `npm --prefix web/frontend run test:python-live` | 0（1 passed） |
| `npm --prefix web/frontend run build` | 0（1,024 modules transformed, 467 ms） |
| `python3 scripts/check-doc-links.py` | `85 Markdown files; 0 missing local targets` |
| `python3 scripts/check-python-cycles.py` | `151 Python modules; 0 runtime import cycles` |
| `git diff --check` | 通过 |
| 禁改路径检查 | `src/`、`Libraries/`、`agent/.data/`、`live_api_table.inc` 均无改动 |

### 8.6 Stage 1 最终六行交接单

| 项目 | 实际值 |
| --- | --- |
| **源码和工具** | 基线 `5639c2e0` 加 1A–1E-Fix 未提交工作树；15 tools；紧凑 Schema **27,574 B**、SHA-256 `d1bad5bbf3d0f2fa479c9f05d5752c1003e2e156768364cf58af042c32cb1d90`、`unavailable_actions=[]`；实测门禁为 ≤18 tools / ≤40,000 B，当前仍未新增工具或 Schema 字节。 |
| **模型看见了什么** | 门禁校准后 `SKILL.md` 上限 12,000 B；当前 `openvsp-native-modeling` 5,542 B、`aero-stability-analysis` 3,327 B，按需文档/Pack/合同上限 16,000 B，常规 ToolMessage 上限 12,000 B，计算短回执仍 3,500 B；所有摘要保留截断标记和制品回读入口。 |
| **哪些资料可用** | 6 个 `verified_primary` 来源、10 张已核卡、1 个 `bibliographic_only` 来源；八主题中 4 个已有已核记录（平尾/垂尾、螺旋桨台架、电芯/电池包、空重/大气/方法），4 个仍待一手材料（展弦比/翼载、低速翼型、电机/电调、活塞/涡扇）；先验发布 `1d7c2089…17b81`。 |
| **哪些数真正进入计算** | 用户附件 10 芯、装配后 1.00 kg → `prior.molicel.p45b.cell-energy`（16.2 Wh/芯，SHA `3fb0cba7…2e0e2`）→ `cell_to_pack` 得到 162 Wh、162 Wh/kg → S1-A mission 制品 `6a724a29a9a54c298e1ded11024ca9b9`，`resolved_inputs` 保留 162 Wh/kg、1.00 kg，`validation_status=screening`；重新称重 1.15 kg 时生成新制品并保留旧制品。 |
| **哪些模型复开过** | 1D 的 8 个 Blueprint + 1 个独立自由组合冻结 `.vsp3` 在本批定向回归中再次通过 Chromium/WASM 双复开；自由组合在禁止读取全部 `blueprints/*.yaml` 时仍可构建；带关节民用案例读回非零姿态和间隙；`f16-like`、`mirage2000-like`、`j20-like` 仍为 `geometry_only`。 |
| **哪些结论仍待验** | 软件/原生：Stage 1E-Fix 离线门禁通过；真实 Provider：首轮 S1-A/S1-B 通过。按校准后的零 Swap cgroup 复验，E2 在 15 轮内完成几何、保存和 VLM，但仍有两次猜测式 readback 及错误 receipt 调用；E9 两候选均复开/保存且共用参考量，但 wake 设置不一致、残差未达标准、独立复跑超时；guarded-v2 的 S1-A/S1-B 受文件路径/错误工具调用影响而失败。所有失败轨迹已保留；**E2/E9 仍不能写成通过，Stage 1 尚未彻底收口**。 |

### 8.7 证据目录、回滚入口与未决项

- 历史独立证据目录：`/tmp/webvsp-stage1e-evidence.NWr1gv4L`。Stage 1E-Fix 独立证据目录：`/tmp/webvsp-stage1e-fix-evidence.FP3dLt`，其中 `guarded-v2/` 保存校准预算后的 E2/E9/S1-A/S1-B 原始轨迹、summary、cgroup（MemoryHigh=2.5G、MemoryMax=3G、MemorySwapMax=0）与零 OOM/Swap 记录；`attempts-final.json` 为不改变原始 JSON 的摘要索引。
- 紧凑证据：`docs/agent-v2/evidence/autodesign-stage1e-provider.json`，记录门禁校准、模型、源码摘要、先验发布、首轮与 guarded-v2 四例结果、失败分类与证据路径；E2/E9 的真实 Provider 硬缺口仍显式保留。
- 回滚：本批全部是工作树改动；回滚时恢复 `agent/skills/`、`agent/backend/app/agent3/model_tools.py`、`agent/backend/app/agent3/design/physics_tool.py`、`agent/backend/tests/`、`agent/evals/`、`web/frontend/scripts/e2e/agent-platform-run.mjs` 与本节文档即可。未修改 `agent/.data/`、`src/`、`Libraries/`、`live_api_table.inc`，未触碰外部容器或持久项目数据。
- 未决项：E2/E9 的真实 Provider 通过仍是 Stage 1 的硬缺口；guarded-v2 的 S1-A/S1-B 也暴露了路径和工具调用边界，需下一轮只修具体轨迹根因；直连是在配置代理不可达时的可复核降级，不代表代理链路已修复。四份 Skill 可在 12,000 B 内保持完整加载，按需参考由 16,000 B 文档预算和显式分页/截断标记保护。
