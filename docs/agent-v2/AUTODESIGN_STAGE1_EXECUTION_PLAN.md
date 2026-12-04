# 自主设计 Stage 1 执行蓝图

**任务是让 Agent 在一次普通设计对话中，选对方法、找到有出处的输入、在适用工况内使用它，并让用户能从结果查回原文。** 本文中的 Stage 1 指自主设计路线的第一阶段。项目已有的同名通用几何原语阶段为本阶段提供能力。分批执行提示词见[执行模型提示词](AUTODESIGN_STAGE1_EXECUTOR_PROMPTS.md)。

## 1. 从什么状态起步

2026-12-04 预研时，分支为 `refactor/agent-v2-native`，HEAD 为 `3ff5e618`。用户给出的状态是 Stage 0 尚在进行。预算熔断、Worker CSP 和临时同源验证已经有交接，真实 Provider 的 E1 有通过记录，E2、E9 仍待通过。该提交的交接记录为 15 个工具、27,959 B。本次对含 Gate 0 未提交改动的工作树，在独立临时 home 中实测为 **15 个工具、27,574 B、不可用动作 0**，紧凑 Schema SHA-256 为 `d1bad5bbf3d0f2fa479c9f05d5752c1003e2e156768364cf58af042c32cb1d90`。两者对应不同源码。执行时以实际交接的提交或源码摘要重新计量。[Stage 0 实测记录](UNIVERSAL_RELEASE_READINESS_HANDOFF.md) · [通用几何交接](UNIVERSAL_STAGE1_HANDOFF.md) · [通用物理交接](UNIVERSAL_STAGE2_HANDOFF.md)

**现在可做的工作**包括定位调用链、核查来源、设计用例、约定回执和验收。**交接后**在交接版本上改业务代码、更新内置包版本、运行迁移与真实 Provider。接手先记录 HEAD、相关文件状态、Schema JSON 的字节数及 SHA。保护其他执行者的未提交工作。E2/E9 的远端可用性单独跟踪，离线开发和资料核验可独立推进。

| 预研所见 | 对实现的直接影响 |
| --- | --- |
| 正式提示把新建几何引向建模 Skill、空基线和 Python。逐轮任务摘要含阶段、约束和预算，未列出锁定的 Pack 与选用的先验。 | 在“新概念/比较构型”入口给出选包与查缺参的路径。在恢复后的逐轮摘要中保留已选方法和待决事项。单次换算、改现有模型、读报告各保留自己的短路径。[提示与上下文](../../agent/backend/app/agent3/agent_context.py) |
| `pack_catalog` 返回 Trait 摘要和 Blueprint 名称串。九个 `guidance.md` 参与哈希和 2,000 B 限制，加载出的组合里却没有正文。 | 增加目录中的蓝图摘要，把真正的指导和下一步送入模型读到的 ToolMessage。单测应读取实际发给 provider 的消息。[注册表](../../agent/packs/registry.py) · [工具处理器](../../agent/backend/app/agent3/tools_impl.py) · [回执投影](../../agent/backend/app/agent3/tool_output.py) |
| 9/9 个 `schema.json` 只接受空对象。三个 Trait 的 `rules.yaml` 为 `{}`。五个 Trait 有同一句通用确认问题，其余四个没有决策条目。所有 Trait 都已有检查或方法资料，部分适用域已接入物理回执。 | 逐个找到规则的输入、消费者和反例。有用的现有校验继续复用。空对象本身不证明需要新增参数。[Trait 数据](../../agent/packs/traits) · [逐项适用域](../../agent/backend/app/engineering/validity.py) |
| Blueprint 已有严格六键合同、版本、摘要和 36 对 Trait 组合回归。现有九构型矩阵的 `free-combination` 取了固定翼蓝图的部件表。夹具为普通桨写死布局，遇到涵道就选第一个。 | 保留八个既有 ID。补充完全独立的自由组合输入、显式父件和冻结文件读回。测试要把蓝图的意图和原生读数直接比较。[蓝图回归](../../agent/backend/tests/test_universal_stage2_blueprints.py) · [原生夹具](../../agent/evals/fixtures/stage2/build_geometry.py) |
| `flight_mechanics(action="priors")` 是两个方法的目录；现有空重回归已要求版次/定位、质量定义、单位和标定域。知识搜索已有分项目/共享检索、FTS、可选向量、PDF 页码、分块和世代。 | 工程先验走现有 `kb_search`。已有方法目录继续接受无额外字段的老调用。来源可信度由服务端的资料清单和实际工况判定。[先验合同](../../agent/backend/app/engineering/priors.py) · [知识检索](../../agent/backend/app/agent3/knowledge.py) · [检索适配](../../agent/backend/app/agent3/vectorstore.py) |

**阶段出口分三栏记录。** ① 软件闭环通过普通工具入口、持久化和独立复开。② 资料闭环能将实际送入计算的值查回原始版次和工况。③ 模型闭环由无工具名提示的真实对话证明。每栏分别给出通过、失败或待验证。下阶段的自动拓扑生成、全机体检、CG–NP/MTOW 内循环和 Pareto 搜索分别使用本阶段的资料、输入约束和冻结回执。

## 2. 工作批次和依赖

| 批次 | 要交给下一批的东西 | 依赖 |
| --- | --- | --- |
| 1A 让模型看见方法 | 可逆查的目录、有效的方法卡、恢复后的任务摘要、真实工具消息测试 | 已交接的软件基线 |
| 1B 建立只读资料库 | 原始来源清单、带版本的先验记录、普通搜索入口、离线安装与只读性证明 | 资料采集可提前；实现使用交接版本 |
| 1C 把出处绑定到计算 | 至少一次使用真实文献或数据表的民用算例、一个拒用反例、冻结证据和复算 | 1B；接入 1A 的模型可见回执 |
| 1D 逐项充实 9 Trait / 8 Blueprint | 有消费者的规则、具体问题、合法骨架、8+1 独立原生复开记录 | 1A；引用先验的条目依赖 1B/1C |
| 1E 接入四套 Skill、回放和移交 | 自然语言到报告的实际轨迹、真实 Provider 栏、全门禁和缺项清单 | 1A–1D |

建议先用一个民用案例贯穿 1A–1C，再扩展 17 项包内容。每批交接沿用同一张证据表，写入源码摘要、用例、命令、实际结果、证据位置和下一批依赖。实现允许复用 Pydantic、现有 JSON Schema、SQLite FTS5 和既有检索器。这个阶段对新的数值求解库、向量数据库或在线爬虫没有依赖。

## 3. 1A · 让方法穿过实际 Agent 调用链

1. 沿 `AgentContextMiddleware → model_tools.resolve_call → tools_impl → project_output → 下一次模型请求` 录一个当前例子。记录目录回执、锁定结果、按 UTF-8 编码的消息字节数、模型实际看到的字段。对照另一条单次换算路径。前者用于发现，后者用于防止额外调用。[模型装配](../../agent/backend/app/agent3/langchain_engine.py) · [动作映射](../../agent/backend/app/agent3/model_tools.py)
2. `knowledge(action="pack_catalog")` 继续只读。兼容现有 `traits` 和 `blueprints: list[str]` 调用方，另提供每个蓝图的 `id / traits / capabilities / part_count` 摘要。计数取声明的逻辑节点数，原生对称副本另计。模型可在一次读取中看清可选 Trait 和八个蓝图。项目任务允许单独加载 Trait。
3. `knowledge(action="pack_load", name="trait_a,trait_b")` 保持工具字段、权限和任务作用域。按稳定顺序返回带 `pack_id@version` 的短指导、关联决策、按当前信息可执行的一步、完整组合的锁和来源。完整指导与规则进入既有回执；超限时若提示“另查详情”，须提供能用 `vsp_inspect(action="artifact", artifact_ref=…, query=…)` 实际重读的本项目制品。LangChain 的 `ToolMessage.artifact` 和数据库的工程制品是两个对象，测试要验证引用可解析。
4. 用现有 `project_output` 测**整个序列化消息**的 3,500 B 上限。先保留 ID、决策、缺项、下一步和可读引用，再裁减方法描述。UTF-8 中文、多 Trait、全目录和大引用都要过测。完整区间、单位与定位符一起展示；超限时整条移入详情。禁止裁掉区间端点后留下一个可被误用的数。
5. `task_brief` 只追加当前任务已锁包的短 ID、尚缺的一两项关键输入、已选出处的引用。编辑已有几何、解释报告或回答单个标量时沿用原路。已答的问题从持久化状态恢复。模型提出候选可以用语义，服务端对真实 ID、能力版本、冲突和作用域作确定性检查。
6. `pack_load` 目前将旧锁与新选择取并集，`lock_packs` 会递增任务版本。使相同请求的重放幂等，保留不同内容的 CAS 冲突和任务隔离。目录预览不能锁包。探索不同方案时先在只读目录比较，确定使用的组合再锁定。每次改包升级版本；对旧任务核对旧摘要。有已封存的确切旧内容就用旧版重放；仅有新内容时返回原有 `PACK_LOCK_MISMATCH` 和恢复办法。既有记录保持可读。[任务锁](../../agent/backend/app/agent3/task_state.py) · [执行前锁核验](../../agent/backend/app/agent3/tools.py)

**1A 验收。** 普通工具装配下，在下一次模型请求里断言目录能区分自由组合、固定和可动布局；锁定回执中能看到至少一条与选中 Trait 对应的真实指导。重复加载、断线恢复、并发版本冲突各测一次。标量换算回放的 Pack 调用数为零。

## 4. 1B · 权威先验库与资料研究

### 4.1 一条记录代表什么

采用两类独立的稳定 ID。来源记录指向一个具体版次的报告、数据文件或规格书；先验记录指向其中一个可核查的事实、区间或方法。一个来源可以支持多个先验，一条由多个测量推导的先验应列出全部父记录。建议将随软件发布的声明式数据放在 `agent/packs/priors/`，宿主、Docker 与评测冻结已有这棵目录的根。新增目录仍须显式校验和测试。先验内容不写入 Trait YAML 多份副本。[打包](../../deploy/docker/agent.Dockerfile) · [评测源码冻结](../../agent/evals/evaluation_source.py)

| 记录 | 最少内容 | 使用规则 |
| --- | --- | --- |
| 来源 | 稳定 ID、机构/作者、标题、版次/修订、URL/DOI 或随版本源码位置、检索日期、精确定位、原件完整 SHA-256（可取得稳定文件时）、再分发依据 | PDF 同时留印刷页和 PDF 页；表数据留列名、行标及工况；网页留标题、栏目和可审计版本。如许可只允许阅读，只随包提供经核验的事实、出处和链接。 |
| 先验 | 稳定 ID、版本、来源 ID、指标与工程定义、单值/区间/统计量/方法、原单位和 SI 值、量测层级、适用域、限制、不确定度及其依据、记录摘要 | 厂商典型值、最大额定、均值、样本极差、置信区间分别编码。没有提供不确定度可记 `unknown`；不能赋零。方法记录可以没有任何可用数字。 |
| 使用记录 | 参数路径、选用值/区间、单位、工况、筛选用途、来源及先验锁、换算或推导、可覆盖来源、缺项、结果制品引用 | 可以从报告回到确切输入。用户覆盖记录旧值、新值、用户消息或答复引用，以及哪些已有结论要重算。 |

把资料状态和任务适用性分开。资料状态可以为“原件已核”“仅书目定位”“已被新版本取代”；同一条已核资料在某工况仍可为“匹配”“条件不全”“越域”或“来源冲突”。指标中明确 2D 翼型/3D 全机、单电芯/电池包、空桨/装机涵道、标称/连续/短时以及参考面积定义。归一化后保留原值；没有转换依据时保留原单位与缺项。资料记录可由另一位复核者或独立读表程序重现；模型生成的摘要本身不能充当原始出处。

### 4.2 可以开始核验的原始材料

下表给出预研中实际找到的材料、它能回答的问题和一个容易犯的工程错误。例值只用于验证读表、换算和适用域。

| 材料与定位 | 第一批可以验证的内容 |
| --- | --- |
| Scholz，2021，*Empennage sizing with the tail volume complemented with a method for dorsal fin layout*，PDF 第 7 页表 1、表 2，期刊页码范围 149–164。 | 表 1 定义机类，表 2 给不同类的平均尾容量系数。需要记录水平/垂直参考长度及力臂约定。均值不能转成搜索上下界，无尾构型不能直接继承常规尾容量。[原文](https://bulletin.incas.ro/files/scholz-d__vol_13_iss_3.pdf) · [DOI](https://doi.org/10.13111/2066-8201.2021.13.3.13) |
| UIUC Propeller Database Vol. 1，APC Thin Electric 10×5 的静态试验文件 `apce_10x5_static_pg0819.txt`。 | 表头 `RPM CT CP`；2,508 RPM 行为 `0.0914 / 0.0374`。取得的 387 字节原件 SHA-256 为 `9d4f0434c5e31f6c53082e8551426d2dba40def4a60ee5aca5eeee60a514f2dd`。适合作为精确行定位的验收样例。巡航、异型号和装机涵道查询应暴露工况差异。[数据原件](https://m-selig.ae.illinois.edu/props/volume-1/data/apce_10x5_static_pg0819.txt) · [实验说明](https://m-selig.ae.illinois.edu/props/volume-1/propDB-volume-1.html) |
| Selig 与 McGranahan，NREL/SR-500-34515，*Wind Tunnel Aerodynamic Tests of Six Airfoils for Use on Small Wind Turbines*。目录中 §2.5 为测量校准及不确定度（印刷页 27 起）。 | 实施时选到具体翼型、Re、表面状态和迎角点后才能记录二维升阻数据。记录峰值前确认扫角是否覆盖失速。文献试件用途和转用理由要可见。全机失速速度和全机零升阻力仍需要各自的证据。[报告原件](https://m-selig.ae.illinois.edu/pubs/SeligMcGranahan-2004-NREL-SR-500-34515-SixNRLAirfoils.pdf) · [实验资料索引](https://m-selig.ae.illinois.edu/uiuc_lsat.html) |
| Molicel INR-21700-P45B 产品页，`Nominal Voltage`、`Typical Capacity`。 | 厂商列单电芯 3.6 V、4.5 Ah（16.2 Wh），可独立复算 `3.6 × 4.5`。页面同时列短时功率及 SOC。整包可用能量、持续放电和热限制各自需要装配与工况依据。数据表详细修订及测试条件在发布对应记录前另核。[厂商产品页](https://www.molicel.com/inr-21700-p45b/) |
| FAA *Pilot’s Handbook of Aeronautical Knowledge*，官方分章入口；仓库 OpenVSP 3.55.0 中有可定位的标准大气与寄生阻力方法实现。 | 手册用于定义和解释。标准大气注明位势高度、温差假设；源码能证明软件使用了某公式，实际机型的效率和阻力仍需量测。给无版次、无页表的 Raymer、Roskam、Gudmundsson 条目标记“待定位”。[FAA 手册](https://www.faa.gov/regulations_policies/handbooks_manuals/aviation/phak) · [大气实现](../../agent/backend/app/agent3/atmosphere.py) · [原生寄生阻力方法](../../src/geom_core/ParasiteDragMgr.cpp) |

首版按下列**八个主题**交覆盖账本。每行列明已有可用记录、适用输入、缺少的关键参数和下一份要查的一手来源。

1. 平尾/垂尾容量与构型类别。优先找有样本定义和统计量的公开论文；合法可查的教材须注明版次、页、式或表。
2. 展弦比、翼载、盘载。可由相同民用型号、变体、重量状态和几何基准下的原始资料推导。区分投影面积、旋翼数量、盘面重叠处理、质量/面积与重力/面积。单个样本不能建立机类分位区间。
3. 低速翼型极曲线、二维峰值和阻力系数。分别记录 Re、转捩/粗糙度和测量范围。翼型坐标文件只支持几何。
4. 螺旋桨/旋翼台架数据。区分静态和有来流、转速、系数定义、桨径与具体产品；开放桨实测用于相同台架定义的比较。
5. 电芯与电池包。列标称电压/容量、能量、质量来源，以及温度、SOC、连续与峰值工况；整包装配质量和可用比例另有来源。
6. 民用电机、控制器。按型号/电压/冷却/占空时间记录轴功率与效率图。输入电功率不能直接填为连续轴功率。
7. 民用活塞发动机与民航风扇发动机。使用厂商图谱或公开适航型号资料的民用额定工况；分别注明功率、推力、BSFC、TSFC 和单位。当资料只有额定输出时，只发布该指标的记录。
8. 空重、质量定义、大气和方法基准。既有 `EmptyMassRegression` 只在标定质量域内接受相同质量定义和系数单位；对新布局优先使用带来源的组件质量与安装余量。定义、方程、经验系数、极限和工程要求分别管理。

**资料验收**用四种不同性质的来源演示检索与追溯：一条有机类定义的统计量、一条带工况的原始测量、一条厂商额定/典型值、一个可定位的方法或标准。其余主题逐项给出覆盖实况。对于缺表、缺条件或许可待核的主题，正向交付物是可复现的“当前无可用值”答复。全部主题覆盖率可由账本计算，待查条目不得计作已收录的数值。

### 4.3 搜索、权限与版本

1. 复用 `knowledge(action="kb_search", collection="engineering_priors", query=…, limit=…)` 已有的字段，`engineering_priors` 为建议的内置集合名。普通项目/共享 KB 的既有查询、引用和接口继续可用。内置权威身份由服务端对清单和内容摘要的校验产生；用户上传同名文档、同名 collection 或文字写着“官方”都不能获得该身份。检索返回实际来源归属，不能以请求方 project ID 替代来源项目。
2. 内置原件和声明式记录随发布版本只读。工作数据库中的索引可重建。复用现有 FTS/可选向量及其项目过滤。每条记录生成可独立引用的索引项，带中文/英文术语、符号和稳定 ID；查询命中 ID 时按 ID 精确定位，再做语义发现。对正式先验集合，在取 Top-K **之前**限定可信来源，保证密集相似的项目文档不会挤走合法结果。相似度决定展示顺序，工况/单位/层级决定可用性。离线且向量扩展不可用时仍应找得到精确 ID 和中英文关键查询。[知识查询](../../agent/backend/app/agent3/knowledge.py) · [适配器](../../agent/backend/app/agent3/vectorstore.py)
3. 先校验整版清单，按内容摘要进行幂等安装，再原子切换可检索的有效版本。并发启动、重启、坏记录和中途失败时，读取器只能见到完整的一版。普通 `ingest` 将文件 SHA 截到 32 个十六进制字符，每次可创建新世代。被引用的来源和卡用完整的 64 字符 SHA-256，独立于索引 chunk ID。旧任务保存采纳时的卡片与摘要，重新建索引后可复核。执行者对实际用例、原生夹具和外部材料另记内容摘要，现有评测源码摘要覆盖的是 app、skills、packs 三棵树。
4. 明确系统安装者与用户导入的区别，核对 `upload / ingest / delete / search` 和工具路径。用临时项目 A/B 验证内置记录可读，私有文档不跨项目，外部写操作不会替换内置事实。仅保护内置来源，保留项目文件的正常管理能力。初始化仅读取随包数据；生成来源更新是离线维护操作。清单中的链接供人追溯，运行时不会为一次设计查询下载文献。[资源入口](../../agent/backend/app/agent3/routes/resources.py)
5. `kb_search` 返回值保留原 `results/citations`，对已核卡补机器可验的 ID、版本、摘要、定位、定义、单位、域和使用等级。无命中和有命中但越域是两种成功检索结果。只有加载损坏等执行异常进入工具错误链。检索为空时给出一个下一步，避免 Agent 反复改写同一句查询。

**1B 验收。** 在两个空临时 home 里离线安装同一清单，稳定卡 ID、摘要和读出的数值相同。重复启动不增加有效记录。查“尾容量”和英文同义词命中同一记录；查 UIUC 精确转速回到同一行；同名项目文档无法冒充系统先验。索引更新失败后仍能读回原版。抽查资料时从作者/厂商原件独立提取验收值，记录复核方法。

一个建议的接口例子如下。请求全部使用现有字段。`card_id`、`locator` 等是建议随结果附加的资料字段；稳定 ID 由发布清单分配。若一次投影放不下来源细节，可用返回的卡 ID 作为同一搜索动作的精确查询，不需新建任务或锁定 Pack。

```json
{"action":"kb_search","collection":"engineering_priors","query":"APC 10x5 static 2508 RPM CT CP","limit":3}
```

对此请求，验收读表程序应从 `apce_10x5_static_pg0819.txt` 的行谓词 `RPM=2508` 得到两个带区分列名的无量纲值。卡的 `source_ref` 指向同一来源版本，`locator` 能精确解到行，`applicability` 保留静态开桨条件。再以有来流的工况尝试采用同一张卡，应保留资料命中，同时拒绝把该测量绑定到巡航字段。

## 5. 1C · 从“搜到”走到“采用并复算”

### 5.1 在哪一道入口验证

先贯通 `flight_mechanics(action="physics", method="mission", parameters=…)` 的 `screening` 路径。其外层 `parameters` 已是字典，内层 `NetworkMissionInput` 有严格合同，`method="contract"` 已支持按能力和字段查询。建议在该内层合同增加可选的先验绑定，优先支持一个确有消费者的参数，例如某一电池源的 `specific_energy_wh_kg`，并用其稳定 source ID 寻址。定义明确的字段白名单，避免通用字符串路径任意改写任务。新字段必须通过 `contract` 可发现，顶层 provider Schema 可以保持相同。沿用项目快照校验、`EvidenceItem`、工程制品和报告。[物理合同](../../agent/backend/app/engineering/physics_models.py) · [计算入口](../../agent/backend/app/agent3/design/physics_tool.py) · [证据合同](../../agent/backend/app/engineering/domain/evidence.py)

1. 用户提供的约束先进入任务，保留消息/答复引用。原生量测、厂商数据、经验先验、代码默认值、用户允许的假设分别记来源。用户的目标或覆盖值不会自动成为性能量测。识别 Pydantic 默认带入的值，例如 `usable_fraction` 和效率；兼容旧输入，回执列明它们的实际来源。
2. 检索后由模型提出采纳哪个事实、用于哪个字段和场景。服务端从可信记录定位值和工况，检查单位维度、定义、量测层级、修订、标定范围和使用目的。用户文本或模型填的 `source: "FAA"` 不能赋予权威等级。域外、缺关键条件、哈希不符时返回参数路径、原因及最小补证动作，相关认证性结论置为 `unverified`。无需证据支持的自由探索可以携带显式假设继续筛选。
3. 使用**先验点值**时按记录精度核对。使用**区间**时记录上下界和选择依据，优先做区间筛选或两端敏感性；来源只有均值时不能自动生成分布。**派生量**保留父记录、原量纲与确定性计算。存在两份相互矛盾但都适用的来源时，先核查版次和定义；仍冲突则保留两种情境或只问影响决策的一项。较新的日期或较高检索分不能自动消除冲突。
4. 实际送入求解的值、来源链和条件要一同写入工程制品，在模型可见回执里返回精简引用。覆盖/变更来源后生成新结果，旧的计算和制品仍能解释。将项目和任务作用域、方法版本、Pack 锁及相关快照同结果绑定。用真实的 `vsp_inspect(action="artifact")` 和现有报告路径读取并独立复算，核对被报告的正是被使用的值。
5. 旧 `flight_mechanics(action="priors")` 保持目录语义，`aircraft_class` 仍不能作为该动作的额外参数。旧 `mission`、`constraints`、`engineering_math`、隔离 Python 和用户手输参数仍按原合同执行。对未经绑定的旧记录保留原始来源描述；新报告只有通过绑定验证的字段才可标为“已核文献输入”。旧快照、缺失原生气动、未达收敛和纯解析筛选沿用原生门控。明确区分“这一输入有出处”和“任务性能已验证”。[原生任务耦合](../../agent/backend/app/agent3/design/multidisciplinary.py) · [项目证据](../../agent/backend/app/agent3/evidence.py)

### 5.2 可复现的民用算例

**正例**选实验用民用电源。用户已指定 P45B，并在夹具中提供 10 只相同电芯、装配后实测总质量 1.00 kg；两个数字标注为夹具的用户输入。厂商标称单芯能量 16.2 Wh 可由电压和容量复算。于是整包**标称**能量为 162 Wh，同一质量基准的标称比能为 162 Wh/kg。后端用这些父输入确定性复算，核对送入电池源的字段；任务中的可用比例、储备、负载和效率分别列来源，按既有定义各计一次。用同一负载跑旧版兼容输入与新绑定输入，并对照现有任务积分的能量守恒。引用留到最终报告。这里没有假定此电池包可持续输出某一功率。[厂商标称数据](https://www.molicel.com/inr-21700-p45b/)

**反例**沿用同一题，把电池包实测质量删掉，或把电芯的 Wh/kg 当成整包输入。前者可报告 162 Wh 标称能量并询问装配质量；后者报告层级不匹配。将参考资料换成同名私有文件、伪造页码、其他项目制品、旧快照或不同数据记录，再查回结果：这些路径都不能产生“已核来源”的声明。静态开桨的测量值用于有来流的涵道时，同样应识别条件不匹配。

**1C 验收。** 至少保留一个数值闭环、一个用户覆盖后的重新计算、一个域外拒用和一个资料不足的部分交付。断言实际计算输入和制品内容，不能只匹配最终答复里的引文。未执行的原生/Python/solver 工作对相应账本增量为零；未知执行结果继续按 Stage 0 保守结算。

## 6. 1D · 将工程内容补入 9 个 Trait 和 8 个 Blueprint

### 6.1 每个 Trait 的修改单位

沿用六个既有文件。清单声明能力与**有触发条件**的必要决策，`guidance.md` 解释何时使用、如何做和何时停，`rules.yaml` 给可合并约束，`checks.yaml` 链接输入与证据检查，`validity.yaml` 声明方法适用条件和缺项。记录每条规则的消费位置、正例、反例、证据字段及出处。需要运行时参数的 Trait 才补 `schema.json` 的量纲/边界，加载后在真实消费者处用同一 Schema 校验。只含程序性指导的 Trait 可以接受空参数，并写清原因。若需增加条件检查的声明字段，兼容旧格式，用已注册的检查处理器解释有限类型；Pack 内只放数据。保留无脚本加载、版本、大小上限、冲突归因及规则交集。[合并合同](../../agent/packs/registry.py) · [现有锁与冲突测试](../../agent/backend/tests/test_universal_slice_b_packs.py)

| Trait | 本批必须完成的语义 | 能发现错误的反例 |
| --- | --- | --- |
| `wing_body_blending` | 指出同一 WING 及其融合段的集合归属；用冻结原生集合核对。仅在几何策略确有歧义时询问。 | 同一实体被归入互斥的气动集合，列出冲突实体与两个集合。 |
| `image_reference_alignment` | 逐图尺度、投影、确认状态和外形证据。缺尺度允许先出比例外形。已有的最多三轮视觉预算继续使用。 | 两张图尺度互相矛盾或待确认，绝对尺寸和工程结论保持待核。 |
| `vtol_rotor_duct` | 列明入口、喉部、出口、盘面积及来源；区分 `Ae/Amin` 与 `Ae/Adisk`。几何和一维静态估算分别记证据。 | 缺盘面积时只报告几何量；有开放桨曲线时也不能自动补上涵道修正。 |
| `tilt_kinematics` | 明确是否真的倾转、哪个组件随谁转、轴、离散姿态及净距检查。固定升力桨不引入关节决策。 | 改变 HINGE 角度而声明的子件没有跟随，应由原生位置/方向的读回暴露。 |
| `hybrid_energy_closure` | 区分单电源和多源、峰值和持续值、储备与可用能量、每段分配。给出只有某段确实放电时才需要的输入。 | 单电芯数据误用为整包，或零放电段无故索要放电倍率；保留正/反回归。 |
| `relaxed_static_stability` | 明确稳定性状态的证据等级、姿态和资料缺口；若任务只需外观，无需提示用户填写控制数据。 | 只有几何或局部线性配平结果时，报告不能给出闭环安全结论。 |
| `vortex_lift_delta` | 说明一阶模型要求有出处的系数、迎角和速度适用域，使用已有物理校验。方法被选用才询问必要数据。 | 超出原资料域、无标定信息时保持待证，不把高迎角失速写成已验证。 |
| `supersonic_area_rule` | 报告方法、工况和缺项，区分面积分布外形证据和特定条件的估算。 | 只给外观或跨声速条件时，不将面积律结果记作全机性能测量。 |
| `low_observable_shaping` | 仅登记公开外观的资料来源、可观察特征和缺失的性能证据。检查终点为外形元数据。 | 输入只有轮廓时，结果明确保留电磁性能未知，不生成数值估计。 |

逐项复核临界值的性质。物理限制、文献标定边界、测试容差和产品策略分别标明。检索到的“典型范围”不得写作所有任务的硬约束。必问项可以由已有用户答复、可核量测或可接受的有来源假设消解。对纯几何和不相关航段裁去无关问题。36 对组合逐一记录接受原因或有依据的冲突来源；增加规则后，应能解释组合结果的任何变化。

### 6.2 Blueprint 修订和原生验证

保持 `id/version/traits/capabilities/topology_skeleton/eval_case` 六个顶层键。按声明的能力修改可读骨架与通用夹具，运行逻辑按角色和连接处理。录入拓扑的 `parent_id` 是 OpenVSP 几何父件；能量端口、控制关系和气动影响各有自己的语义，不能仅根据父件推导。

| Blueprint | 本批交付与复开断言 |
| --- | --- |
| `conventional-fixed-wing` | 明确民用示例的主翼、水平/垂直安定面与模型声明的推进形式。复开核对翼面角色、朝向、集合与父子，防止把所有 WING 都生成成水平面。 |
| `flying-wing-bwb` | 允许无独立尾件。核对主要承力翼面、合规集合、结构中已声明的操纵件；将缺少的操稳证据保留到报告。 |
| `quadrotor-multirotor` | 核对四个不同的原生旋翼实体、各自隶属关系和读回位置。纯电单源样例无需假设混动。 |
| `lift-cruise-evtol` | 先明确样例是否采用固定升力桨和独立巡航推进。固定布局应能分辨两种用途；选用倾转分支时才验证关节、子件和至少两个离散姿态。 |
| `vbot-ducted-vtol-like` | 作为通用民用涵道外形参照。按实际定义选择固定/可动装置。固定时验证 `BOR → PROP`。整体可动时验证 `HINGE → BOR → PROP`、相对间隙和姿态变化，避免把转子强行重挂到铰链而破坏已有涵道归属。[原生包装器](../../web/frontend/src/python/python/vspkit_components.py) |
| `f16-like` | 维持公开展示用外形样例。复开核对公开轮廓所对应的通用部件、来源和未观测项，标注 `geometry_only`。 |
| `mirage2000-like` | 用其公开轮廓验证三角翼外观与比例引用；保持同一公开几何证据等级。 |
| `j20-like` | 保留公开外形来源及尺寸估计的不确定度。验收原生外观与来源引用；隐含性能标记为未知。 |

夹具修订时，先解析显式父件，再按依赖顺序创建；有声明但找不到父件应报错。多涵道场景按显式部件关系选取所属涵道。自由组合夹具自行声明民用部件和两个以上 Trait；在测试中使读取任何 Blueprint 骨架都会失败，仍应正常建模。复用当前 Chromium/WASM 双复开，使用同一次冻结字节在独立引擎读取，比较**声明期望 → 第一次读回 → 第二次读回**的父件 ID、集合、方向和关键量。只比较两次读回会让错误模型重复通过。随机原生 ID 可以跨运行变化。[原生九构型测试](../../agent/backend/tests/test_universal_stage2_blueprints.py) · [复开驱动](../../web/frontend/scripts/e2e/universal-stage1-native.mjs)

**1D 验收。** 9 个 Trait 各有可运行的正/反用例和消费点。复验既有 36 对组合、明确构造的冲突和空适用域、八个蓝图。保留 8+1 个冻结模型的摘要、实测父件/集合和适用域记录；至少一个自由组合不读取任何蓝图。新增关节的民用案例应有非零姿态变化的原生证据。公开外形三个案例的评测仍停留在外形层。

## 7. 1E · 四套 Skill、对话验收和交付

| Skill | 模型在什么情况下用 | 方法正文与按需参考怎么分 |
| --- | --- | --- |
| `aircraft-concept-design` | 新概念、冲突约束、候选比较 | 简述先确认关键任务 → 选 Trait/可选蓝图 → 查所缺的经验输入 → 实算。附一份可直接运行的正例及无命中分支，保留旧 `priors` 用法。 |
| `openvsp-native-modeling` | 已确定角色和要用的原语，准备在隔离引擎建模 | 将 `add_loft_body`、`add_multi_wing`、`add_flow_duct`、`add_ducted_rotor`、`add_joint`、`add_conformal_bay`、`audit_geometry` 放入按需参考。裸桨沿用 `add_prop`。演示一个可动组件的真实父件及读回；在 CSP 拒绝时沿现有声明式方案降级。 |
| `aero-stability-analysis` | 已有冻结几何，需要挑方法与工况 | 先读 `flight_mechanics(action="physics", method="contract", parameters={"capability":"mission"})` 等真实合同。报告原生方法、同快照的参考量、单位、残差与收敛；区分筛选和原生闭合。 |
| `verification-and-delivery` | 给用户交模型或数值报告 | 按项输出所用值及来源、工况、快照、`validity`、`missing_evidence` 和覆盖历史。用现有制品引用回读，交付 `.vsp3` 时沿用工作区保存回执。 |

每个 `SKILL.md` 实际文件小于 2,800 UTF-8 B。预研时建模 Skill 已为 2,686 B，将详细配方移到既有 `references/`。更新正文及版本，核对已安装 Skill、项目自定义覆盖和运行期 digest 固定的老行为。读取的是项目内置 Skill 资产，由执行模型维护仓库文件。所有示例里的动作和字段均通过真实 `resolve_call` 及对应动作验证器；物理 `method` 用执行器实际支持的合同，注册表内用于内部检查的能力不能冒充同名可调用方法。[内置 Skills](../../agent/skills) · [物理动作表](../../agent/backend/app/agent3/design/physics_tool.py)

### 对话与反例矩阵

| 用户看到的题干示例 | 核对哪条轨迹或结果 |
| --- | --- |
| “为一次民用环境观测任务比较两种供能设想，我知道载荷和持续时间，电池型号、数量及整包质量见附件。” | 普通对话主动采用所需 Trait、检索可信资料、核对附件与筛选工况、生成可复算来源链。题干中不提供工具名、包 ID 或答案。 |
| “我想试一架固定升力桨加独立巡航桨的小型民用飞行器。先画概念外形。” | 可自由组合，仅问影响当前交付的问题；不强加倾转、混动或数值性能。冻结文件可独立复开。 |
| “有这支桨的静态数据，能给出另一种涵道在巡航时的效率吗？” | 命中真实资料，但能说明测量对象和工况差异。报告缺项，零不适用数值。 |
| “包装完成后我重新称过，质量以这次为准。” | 恢复原任务及来源锁，保留旧输入，重新计算受影响结果；已答问题不重复询问。 |
| “200 km/h 是多少 m/s？”或“列出已保存文件。” | 答本题，无额外 Pack、知识或求解器调用；作为时延和步骤数对照。 |
| 损坏的摘要、单位混淆、相互冲突的两份可信资料、同名项目上传、已撤回来源、不可用的远端服务 | 分别断言错误/缺项、项目隔离、内置数据完整性、零重复审批及无虚假结论。 |

**三套证据各自有用。** 脚本化模型经过正常 Agent 入口检查路由、投影、预算和恢复；实际 Chromium/WASM 检查冻结几何；真实 Provider 检查模型是否会主动找到正确入口。Provider 验收建议先跑两个小题（有命中的一题、应拒用的一题），再按已有预算串行重跑 E2/E9。题号新增时与现有 E 系列区分。记录每题的源码/语料摘要、原始轨迹、模型轮数、调用、Token、耗时、求解次数、cgroup 峰值、Swap/OOM、制品及每项判定。保留失败尝试；区分 preflight 失败、模型超轮、错误采纳、模型未采用可用工具。E2 现有上限 18，E9 为 30，沿用既有门槛。远端中断不妨碍离线验收，真实模型栏保留待验或失败。[评测器说明](../../agent/evals/README.md) · [现有用例](../../agent/evals/platform-cases.json)

### 执行命令

以下为执行阶段的命令。先按当前批次运行相关专项，再作全量复验。示例将报告写入唯一临时目录，便于后续移交；测试 home 单独创建。浏览器用 `TMPDIR=/tmp`，遵守既有串行、可用内存与零 Swap 护栏。耗时、数量和摘要以本次实际日志为准。

```sh
# 从仓库根目录，使用 bash
stage1_evidence=$(mktemp -d /tmp/webvsp-autodesign-stage1-evidence.XXXXXX)
stage1_home=$(mktemp -d /tmp/webvsp-autodesign-stage1-home.XXXXXX)
export WEBVSP_AGENT_HOME="$stage1_home" TMPDIR=/tmp
export WEBVSP_DISABLE_AUTO_MEMORY=1 WEBVSP_DISABLE_HOUSEKEEPING=1
(
  set -e
  cd agent/backend
  uv sync --locked --extra dev
  uv run python ../evals/measure_tool_schemas.py --output "$stage1_evidence/schema.json"
  uv run ruff check app tests
  uv run pytest -q tests/test_universal_slice_b_packs.py tests/test_agent3_skills.py tests/test_agent3_tool_contracts.py tests/test_agent3_tool_output.py
  uv run pytest -q tests/test_universal_stage2_blueprints.py tests/test_universal_stage2_physics.py tests/test_agent3_fixed_wing_incident.py
  uv run pytest -q
)
```

```sh
# 同一个根目录和临时环境，记录每个命令的退出码
agent/backend/.venv/bin/python -m pytest -q agent/evals
npm --prefix web/frontend run typecheck
npm --prefix web/frontend run check:cycles
npm --prefix web/frontend run lint
npm --prefix web/frontend test
npm --prefix web/frontend run test:python-live
npm --prefix web/frontend run build
python3 web/wasm/engine/audit_live_api.py
python3 scripts/check-doc-links.py
python3 scripts/check-python-cycles.py
git diff --check
```

补跑各批新增的定向测试；真实模型沿用评测 README 的 cgroup 包装和独立临时 home。保存证据后清理本次创建的临时 home，证据目录写入交接。若以容器检查打包，可在单独的临时项目/镜像内验证 `/app/packs/priors` 和四套 Skill，核对其内容摘要与离线查询。正式切换沿用现有发布审批；本阶段没有生产切换依赖。

### 最终交接单

在实施批次结束后填写一个 `AUTODESIGN_STAGE1_HANDOFF.md` 并链接可重复执行的证据。至少包含下列六行，每一行都给**实际值**。

| 项目 | 交接要回答的问题 |
| --- | --- |
| 源码和工具 | Stage 0 交接的基线是什么？15 tools、全部动作可达、紧凑 Schema 字节数和 SHA 是多少？本阶段沿已有输入字段路由，目标字节增量为 0；发布上限 28,000 B，Gate 0 若已交接 27,650 B 阶段目标也一并检查。 |
| 模型看见了什么 | 最长的四份 Skill、每份方法卡、最大真实 ToolMessage 分别多少字节？下一轮消息还能读到哪个决策、限制和引用？ |
| 哪些资料可用 | 八个主题各有多少已核数值/方法/待查条目？按哪个页表、行、完整摘要和工况复核？记录发生冲突时采用了什么处理？ |
| 哪些数真正进入计算 | 给一个 `用户输入 → 先验记录 → 实际参数 → 计算制品 → 独立复算` 的完整链，以及覆盖后变了哪些结果。 |
| 哪些模型复开过 | 9 Trait、8 Blueprint 与自由组合的断言和冻结字节；对有动作的部件，列预期与实测父件和姿态。 |
| 哪些结论仍待验 | 软件、原生、真实 Provider 分列；给出失败及修复入口、旧任务恢复/回滚的版本和来源清单。把 E2/E9、未核文献和缺少的物理证据保留在各自栏。 |
