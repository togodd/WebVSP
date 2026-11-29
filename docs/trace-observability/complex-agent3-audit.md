# Agent3 复杂设计审计：未改动版本的基线

> **Historical note (2026-11-29):** where this document records real-model HTTP 402, that check
> used the earlier pay-as-you-go route `https://opencode.ai/inference/openai/v1`. The fixed route
> is now the protocol-specific Go route `https://opencode.ai/inference/go/openai/v1`; those 402
> results describe that earlier deployment, not the current one.

范围：WebVSP Agent3，不含宿主 DSH；仅使用公开模型。当前 `127.0.0.1:8090` 的前端与 Agent 镜像指纹分别为 `sha256:0131bf34953d2be5cd0b1c9bd351a351904396191b335dcc7c0a057ea9eacb63`、`sha256:20d5ccdb4462a481604cdc1ac19c06c94655649c3d5ce986aeb733bd5c760010`，Git HEAD `f291c87` 外已有工作树改动。按字节核对容器与工作树的 Agent 构建、审计、技能、运行时、求解与设计等 13 个模块，均一致。运行审计已开启。产品代码、Skill 正文、现有部署配置、项目和用户工作区未修改；本次只新增审计脚本、案例及测试。以下不把已有报告的样本算成本次新增样本。

**真实模型：未开始。** 当前固定的 `deepseek-v4.1-flash` 最小连接预检外层 HTTP 502、结构化错误 `PROVIDER_PAYMENT_REQUIRED`、上游 HTTP 402。这个请求不是 LangChain 工程 run，也不是一次 Agent 任务失败；不为预检失败创建项目或算作零分，不换模型。已完成的结果是本地契约、可观察请求及直接引擎真值。脚本化请求不能回答「真实模型会不会正确选工具」。

## 冻结复杂案例与独立判官

完整输入与故障条件见 [案例定义](complex-cases.json)。三份 [OpenVSP 3.55.0 固定提交](https://github.com/OpenVSP/OpenVSP/commit/5240ef210f41c5d6aeed0ba7687f6fab0ca0cafb) 模型从固定 URL 校验到本地文件的 SHA-256 一致。 [777 参考模型](https://raw.githubusercontent.com/OpenVSP/OpenVSP/5240ef210f41c5d6aeed0ba7687f6fab0ca0cafb/src/vsp_aero/examples/b777/Boeing_777-9x_ref.vsp3) 与 [eCRM‑002](https://raw.githubusercontent.com/OpenVSP/OpenVSP/5240ef210f41c5d6aeed0ba7687f6fab0ca0cafb/examples/vspaero_ex/Uber_eCRM-002/uber2.vsp3) 用于主案例；[TR1208 风洞翼](https://raw.githubusercontent.com/OpenVSP/OpenVSP/5240ef210f41c5d6aeed0ba7687f6fab0ca0cafb/examples/vspaero_ex/Swept_Wing_API/TR1208.vsp3) 是备用的单翼排错夹具，不替代复杂任务。[仓库 NOSA 1.3](https://raw.githubusercontent.com/OpenVSP/OpenVSP/5240ef210f41c5d6aeed0ba7687f6fab0ca0cafb/LICENSE) 不等于独立模型再分发权；未找到模型级明确声明，不随审计分发模型或声称厂商工程真实性。

| 案例 | 冻结判据 | 本次直接引擎预检（不经过 Agent） |
|---|---|---|
| A：777 主翼改型、保存、两套求解 | 投影全翼展比值 1.078–1.082，原生平面面积变化 ≤0.5%，保持主翼几何原点/姿态以及机身和尾翼。不同文件和快照；只算主翼，固定同一 VLM 几何集合、固定 `Sref=543,bref=72,cref=6.3`（原生单位）、力矩中心 `(0,0,0)`、Mach .15、Re 1e6、侧滑 0°，同一离散与尾迹设置，不预设好坏。 | 独立新引擎重开：投影翼展 `71.719097 → 77.456625`，面积 `542.818723 → 542.818723`；保护件采样点、原点和层级通过。两套 WASM 求解器均退出 0、产出三个攻角；各仅 0° 的最大残差 log10 小于 −3。0° 的 CL 近零，不能用相对 L/D 百分比宣称性能改善。覆盖和数值收敛是两项，结果仅限主翼和这些工况。 |
| B：eCRM 多方案并在第二轮收紧约束 | 首轮从同一原件分别派生世界 +Z 0.4、0.8，推荐 0.8；次轮上限 0.6，另存 0.6，推荐 0.6 并保留既有三个文件。比较父子路径、附着标记、原点和每个部件的多个世界采样点；附着件只能跟随一次。 | 原件 24 个几何体，三个选项完成独立重开。四个吊舱准确跟随；`Right_CrzProp` 虽在层级下、但平移附着关闭，坐标不动；机身及独立尾翼分支不动。预检只验证几何可行性，不证明聊天跨轮保存或推荐正确。 |

A 的固定基线由公开原件生成独立副本，只预设求解集合与参考工况；没有把原始模型文件覆盖。两次求解没有比较全机，亦不验证真实气动精度。原生 `TotalArea` 与手工固定归一化 `Sref` 是两个独立概念；固定共用手工 `Sref` 不要求它等于每份模型几何面积。首次采用完整编辑页 + Pyodide 时，隔离 Chromium 的 `FindGeoms` 两次超时，`/model` 已能读取树，故不把它解释成模型加载失败。最终预检在空测试页里直接调用**同一部署的 WASM 资源**，不经过 UI、Pyodide 或 Agent 数据库；两条路径结论标签不同。

[独立判官](../../web/frontend/scripts/agent-complex-judge.mjs) 将原件哈希、独立重开几何和求解证据分别判定。实际任务评估必须从浏览器持久化取回原件/各版本（新页重开）及从后端任务/产物 API 取得数据与原始字节，不可把工具回执冒充真值。A 判官核对项目、任务终态、快照、求解器构建、实际设置和工况、产物字节哈希及严格残差布尔标记；可用同一快照绕过 Agent 重跑取数。B 判官检查第二轮前后历史哈希，而夹具预检不替代这些真实操作。 [负例单测](../../web/frontend/scripts/agent-complex-judge.test.mjs) 覆盖保护件误改、重复附着移动、脱附件被拖动、覆盖历史、旧快照冒充本轮、求解状态/参考量和收敛不一致。

## 从 LangChain 文档落实到现有 Trace

实装 Python `langchain 1.5.2 / langchain-core 1.8.5 / langchain-openai 1.8.5 / langgraph 1.2.24 / langgraph-prebuilt 1.1.3 / langsmith 0.16.2 / openai 3.60.0`，不是 Deep Agents。根据 [Context engineering 文档](https://docs.langchain.com/oss/python/langchain/context-engineering)、[1.5.2 Agent 工厂源码](https://github.com/langchain-ai/langchain/blob/langchain%3D%3D1.5.2/libs/langchain_v1/langchain/agents/factory.py)、[1.8.5 ChatOpenAI 请求构造](https://github.com/langchain-ai/langchain/blob/langchain-openai%3D%3D1.8.5/libs/partners/openai/langchain_openai/chat_models/base.py) 与 [3.60.0 SDK](https://github.com/openai/openai-python/blob/v3.60.0/src/openai/_base_client.py)，分开四个观察点：

1. **配置/注册**：项目与浏览器绑定、技能版本、工具 effect/approval、原生 Todo 工具。在 [构建入口](../../agent/backend/app/agent3/langchain_engine.py#L232-L337) 注入 middleware；[工具清单](../../agent/backend/app/agent3/tools_impl.py#L595-L661) 在构建期根据是否绑定浏览器替换一组旧工具，并非按每次调用自动从 Provider 隐去不可用工具。
2. **框架本次请求**：系统 base blocks 加浏览器状态、Skill metadata、确认的项目记忆与任务摘要，见 [上下文中间件](../../agent/backend/app/agent3/agent_context.py#L41-L60)。[Skill 目录](../../agent/backend/app/agent3/runtime.py#L83-L110) 最多提示 12 个、按运行固定摘要；加载还可只返回目录而非正文，见 [加载器](../../agent/backend/app/agent3/tools_impl.py#L179-L217)。[Agent Skills 规范](https://github.com/agentskills/agentskills/blob/main/docs/specification.mdx#progressive-disclosure) 区分发现、激活和按需资源。仅出现 `skill_load` 或 `ok` 不足以证明正文可见。
3. **客户端发出的实际 Provider JSON**：框架中间件之后还有工具绑定、模型适配及 SDK 字段合并；[AuditMiddleware](../../agent/backend/app/agent3/run_audit.py#L123-L153) 只采 pre-adapter 工具名/数、消息数、系统字节和关联 ID，不是线上的 tool schema 或 message 内容。[ToolMessage 定义](https://github.com/langchain-ai/langchain/blob/langchain-core%3D%3D1.8.5/libs/core/langchain_core/messages/tool.py) 区分 `content` 与不发给模型的 `artifact`；WebVSP 会截短模型结果但保留 artifact，见 [适配代码](../../agent/backend/app/agent3/langchain_engine.py#L176-L195)。即使捕获实际请求也无法证明供应商内部注意到、采用或未丢弃哪些输入。LangChain 模型重试和 SDK HTTP 重试另计；流增量不是最终提案。真实正文只在完全隔离的合成测试观察，不写入生产遥测。
4. **提案、实际分发和副作用**：调用提案不等于运行。`call_id` 连提案/HITL/工具消息；`attempt_id`/`rpc_id` 连包装/Registry/浏览器；求解有异步 `task_id` / `artifact_id` / 快照摘要，运行结束和任务结束分开。[LangGraph interrupts](https://docs.langchain.com/oss/python/langgraph/interrupts#rules-of-interrupts) 恢复可能从节点开头执行；SSE 游标回放不应该执行模型、写入或求解。成功回执和数值有效也不等价。

理论选择：[Sampath 离散事件可诊断性](https://doi.org/10.1109/9.412626) 提供“在有限证据下不同故障是否可区分”的问题定义；[OpenTelemetry GenAI inference](https://github.com/open-telemetry/semantic-conventions-genai/blob/main/docs/gen-ai/client-inference.md) 区分逻辑模型调用与细粒度证据，不把多次模型调用的工具集合混成一个，GenAI 约定仍在发展；[τ-bench](https://arxiv.org/abs/2406.12045) 以环境状态比对任务真值，和 LangChain [trajectory eval](https://docs.langchain.com/oss/python/langchain/test/evals) 互补。此处允许多个正确的偏序，不做唯一工具列表匹配。盲审对同一批样本只给初态、任务和脱敏 Trace，要求区分未曝光/已曝光未用、工具未分发/已分发、未提交/已提交回执未知、旧结果/新结果；若存在两种相容解释，就记未知。诊断率、错归率、未知率和结果通过率均分别报告，未跑不计分。

## 已复现的问题与修改建议（先复核，不实施）

| 优先级 | 当前证据 | 建议与对应复验 |
|---|---|---|
| P1 · 候选比较漏报同名件 | [比较器按 `part.name` 聚合](../../agent/backend/app/agent3/design_tools.py#L975-L1000)。受控调用：两件 `Twin`，第一件面积 3→5、第二件 7 未变，工具返回 `geometry=[]`。页面固定取前 50 件且未证明翻页完整。 | 保持 `design_candidate_compare`，按可靠几何标识/派生谱系配对；歧义/分页不完整就显式标注，不能显示「无变化」。不要给相同名称下的任意组件另造模糊工具。 |
| P1 · 编辑回执丢最终漂移 | [create 路径](../../agent/backend/app/agent3/design_tools.py#L940-L959)转交 `changed_after_write`；[edit 路径](../../agent/backend/app/agent3/design_tools.py#L1222-L1239)省略。受控回执中目标角 10、最终状态 8，结果仍只给操作时的 10。 | 保持派生版本语义；把最终复核与中间写回区分，在两条路径用同一回执规则。加入“后续驱动覆盖前一步”的负例。 |
| P1 · 求解证据会误标为 verified | [收集器](../../agent/backend/app/agent3/isolated_jobs.py#L60-L108)允许缺有效配置与参考量的适配器应答；合成记录进库后，[读取工具](../../agent/backend/app/agent3/engineering_tools.py#L717-L740)仍可能给 `quality.grade=verified`、`reference_is_verified_effective_config=true`，同时实际参考量为空。正常 JS Worker 会发送这些字段；这是缺包契约复现，不是实测 VSPAERO 数据缺字段。 | `snapshot_bound`、`effective_config_verified`、`numerical_quality` 分开；缺参考量/设置时不给有效参考或已验证比较。失败响应与历史记录可以展示，但保留证据缺口。 |
| P1 · 「同工况」漏比控制状态，又误比标识 | [气动比较](../../agent/backend/app/agent3/sweep_comparison.py#L14-L45)没有检查实际几何设置/原生求解配置。合成对照仅改配置里的升降舵角，仍给 +100% 的 L/D；反向对照等效设置仅快照局部 `WingID` 不同，就报告设置不兼容。 | 比规范化的**实际生效**配置，控制组、网格/集合、流动条件、参考量、力矩中心分别核验，实体 ID 映射到物理身份后比较。保留现有明确 run 引用、收敛门槛和不外推保护。 |
| P2 · Skill 与工具契约不一致 | [结果审计 Skill](../../agent/skills/vspaero-result-audit/SKILL.md#L11-L33)和[实际分级](../../agent/backend/app/agent3/engineering_tools.py#L351-L367)不一致；`consistent` 可报告趋势但比较器还要求用于比较的点本身收敛。[参数 Skill](../../agent/skills/vsp-parameters/SKILL.md#L130-L158)建议按名称/裸参数读，但[候选读取](../../web/frontend/src/agent/isolatedSweep.ts#L609-L616)同名字段只会留下一个；没有站位、group 或实体选择时无法证明所读正确。 | 让 Skill 直接引用响应字段、分页和三档结论的证据，不新增安全上重复的 Python 运算入口；工具先支持按 `geometry/station/group/name` 严格读，再调整导航说明。 |
| P2 · 无操作编辑伪装成成功 | A4 的 `design_component_edit` 对已是目标值的候选返回 `ok=true`、`Candidate … already had the requested values; no edit was needed`，没有新版本；模型随后仍按“已编辑”推进。`create` 对相同几何会返回 `DUPLICATE_CANDIDATE`，两条路径语义不一致。 | 无操作编辑应返回 `NO_DESIGN_CHANGE`/`ALREADY_AT_VALUE`，`effect_state=no_change`，并明确“没有生成新版本”；回执中带当前值与最终全局尺寸，避免模型把 no-op 当成功。 |
| P2 · 查询工具和旧工具重叠 | 真实候选 `design_candidate_*` 与旧 `candidate_*` 不是同一对象，但 [旧 `create/list/compare`](../../agent/backend/app/agent3/tools_impl.py#L580-L606) 仍在浏览器绑定清单；`analysis_submit` / `design_candidate_analyze` 则分别针对实时快照 / 不可变候选，后者才接受显式覆盖。 | 首先试验在绑定会话的模型目录隐藏旧 change-list 工具、保留兼容端点；记录错选、覆盖率、完成时间，不凭功能名就删除。两种 *submit* 先统一输入验证及回执，而非贸然合并。只有必要的操作无法表达才加工具：优先补现有候选精确读与保存回执查询，不加「万能编辑」。 |
| P2 · 请求可见性证据不足 | 产品审计有工具名称和观测 ID，但不能判定已提供的是哪个 schema 版本、已加载技能哪段是否在这一轮、是否被截短后的历史或 SDK 适配改变。 | 只加能改变诊断结论的 `context_source/revision`、已提交 schema 摘要、skill digest+section、请求 attempt 和截断理由；避免正文。以独立传输 mock 的合成标记交叉检查；不把隐藏工具当权限，Registry/审批始终独立执行。 |
| P1 · 最终陈述与已保存几何不一致 | A4 的 `b777-span8.vsp3` 独立重开为投影 +8.0%、面积 +0.0014%，但最终答复使用 v2 候选的 77.576/558.806 作为“基线”、声称改型 76.8398/542.826 且“两个目标都没达成”。模型并未对最终保存对象做一次一致的读回，而是沿用了旧版本读数。它自述 `design_candidate_inspect` 配额用尽；轨迹在 seq 243 确实触发“24 次成功调用”阻断，但此前已有 48 次成功读取（变异后计数重置），说明它反复读取仍未把最终候选/基线固定下来。 | 让 `design_candidate_create` / `design_component_edit` 回执直接带上最终的 `TotalSpan`、`TotalProjectedSpan`、`TotalArea`、快照摘要和候选标签，模型不必再猜 ref；最终答复前要求对**实际保存对象**做一次读回。将 inspect 配额从“固定 24 次”改为按重复参数计数，或在成功变异后保留一次最终核验额度，避免合法多版本设计被误伤。 |
| P1 · 基线求解绑定了改型候选 | A4 的基线 run `69da46dff8e6` 的 `candidate_ref` 是 `b777-span8-v2`（翼展 +8%、面积 +8%），不是原件；改型 run 才是 v6。两套系数同参考、同工况且都收敛，但比较的是两个改型，不是任务要求的基线↔改型。 | 在 `analysis_get_run`/`design_candidate_compare` 中明确标出候选标签和“基线/改型”角色；`analysis_submit` 应能证明冻结的是当前原始模型。若没有基线候选，比较器应直接拒绝，而不是把任意两个候选当作基线/改型。复验要求最终答复引用基线对象的身份。 |
| P1 · 审批决定被同步等待整轮执行 | A4 的 `python.run` 审批请求 `ap_e0bd…` 到达后，驱动 `POST /approvals/{id}` 在 60s 内没有返回，手动重试 10s 也超时；但运行实际已继续并收到拒绝结果。`decide` 在请求线程内同步调用 `resume`（[API](../../agent/backend/app/agent3/api.py#L344-L365)），复杂轮次会一直占住 HTTP 响应。 | 审批应像 `/turns` 一样先原子 claim 再返回 202，恢复在运行队列/后台执行；客户端轮询 run/thread。若保留同步，至少返回明确的长任务状态，且客户端不得重试造成重复决定。 |
| P1 · 跨轮复用 tool_call_id 会回放旧结果 | 真实 B 第 2 轮中，`evidence_verify` 的工具调用沿用了第 1 轮的 `call_3b95624d4c4e4282994baad6`。对话轨迹出现新的 `tool_call` 和一条 `ok=true` 的 `tool_result`，但运行审计没有对应的 `tool_entered`/`registry_entered`；结果是第 1 轮相同调用的旧 `ToolMessage`（相同 session/revision/数值）。审计裁判报 `successful-receipt-without-dispatch`。 | 在适配器或 ToolNode 前检测跨轮重复的 `tool_call_id`：要么分配新 ID，要么明确拒绝并让模型重新发起；不能把旧 ToolMessage 当成新执行。审计裁判保留该检查，并加入“相同 call_id 必须属于同一轮/同一 attempt”的断言。 |
| P1 · 超时错误被压成通用引擎错误 | 真实 A 样本中浏览器 RPC 返回 `HOST_TIMEOUT`（45s），但进模型的 `geometry_inspect` 结果是 `ENGINE_ERROR`、`retryable=false`，`next_action` 为「Read the model again…」。见 [浏览器路由](../../agent/backend/app/agent3/engineering_tools.py#L380-L399)：`_ROUTE_ERRORS` 不含 `HOST_TIMEOUT`/`BROWSER_TOOL_FAILED`，因此丢失超时语义。模型随后用 9、6、4 个参数名重试同一慢读，三次都超时，最后退到单参数才成功。 | 保留 `HOST_TIMEOUT` 作为独立、可重试的观察，随附已用时间和缩窄建议；同时在页面读取加时间预算，或提供按名称/组直接取参数的能力。复验要求：模型看到超时后不再重复同一宽读。 |

## 真实模型基线与 402 修正

**402 根因与修正（2026-11-29）。** 部署覆盖文件把 `WEBVSP_AGENT_LLM_BASE_URL` 指向按量付费的 `https://opencode.ai/inference/openai/v1`，而 `.env` 中的 `oc_s…` key 属于 OpenCode Go 额度。Go 路由要求 `x-opencode-session`（Agent 3 已发送）。将固定路由改为 `https://opencode.ai/inference/go/openai/v1` 后，线上 8090 与隔离 18090 的 `/api/agent3/provider/test` 都返回 `pong`，模型为 `deepseek-v4.1-flash`。`deploy/docker/opencode-go.yaml` 已修正；该文件只用于固定真实模型回归，不能再与按量付费路由混用。

**LangSmith（仅隔离部署）。** 隔离 18090 使用 [`langsmith-audit.yaml`](../../deploy/docker/langsmith-audit.yaml) 开启 tracing，线上 8090 保持 `LANGSMITH_TRACING=false`，用户数据不进 LangSmith。第一次真实冒烟（“只回复 OK”）产生了 17 个 span、1 次 LLM 调用；LangSmith 记录的本次预适配请求是 **51 个工具、82,729 字节 schema、24,392 prompt tokens**。这与独立 transport 测试一致，说明一次简单对话也携带完整工具目录；它是成本/注意力负担的直接证据，但不是“模型选错工具”的充分条件，也不等于服务商实际收到的 JSON。LangSmith 提供的是框架侧 trace，不能替代 WebVSP 原生事件、运行审计和独立几何/求解真值。

**第一次案例 A 真实运行（可见画布，失败样本）。** 使用隔离 Docker、空数据库、Go 路由，真实模型自主执行。Agent 先 `model_inspect`、`workspace_list`、`write_todos`，然后 `geometry_inspect`。前两次读取分别耗时 41s 成功、45s 超时，之后 9/6/4 个参数名的读取全部在 45s 超时；单参数读取 16–30s 成功。11 分钟后仍未建候选，人工停止（`cancelled`）。工具结果全部是 `ENGINE_ERROR`，没有暴露 `HOST_TIMEOUT`；Agent 反复重试同一宽读，直到缩到单参数。该样本没有交付物，**不能算模型设计能力样本**。

**环境对照：** 同一模型、同一读取路径，仅把无头页面的 3D 画布隐藏后，`Wing` 的 737 个参数 ID 中单参数读取从 16–30s 降到约 16ms。因此第一次的超时主要由无头 SwiftShader 渲染争用放大，不是桌面 GPU 的典型时延；不能用它推断生产性能。第二次 A 使用隐藏画布（记录为测试夹具设置，不改变引擎/工具语义），并延长单轮预算。超时错误映射问题仍按 P1 保留：即使时延正常，`HOST_TIMEOUT` 被压成 `ENGINE_ERROR` 也会让模型缺少正确恢复信息。

**第二次案例 A 真实运行（隐藏画布，模型过程失败）。** 读取恢复后，Agent 很快读完了 Wing，但**没有加载任何 Skill**（轨迹中没有 `skill_load`）。它把 `geometry_inspect` 返回的 5 个 `XSec` 都当成物理翼段；其中 `XSec_0` 是根翼型站（工具结果带 `root_station_index=0`，但模型未据此排除）。用这 5 段求和得到投影翼展 **73.719097**，而独立原生真值是 **71.719097**；面积求和 **559.647057**，原生真值 **542.818723**。随后它先请求 `python.run` 做几何推导；审计策略只自动批准任务明确指定的保存，因此按预期**拒绝**（未执行）。模型改用 `calculate`，先算出上述两个错误值，然后写出 `A - A`，再加 1、2、3、4，反复得到 1、2、3、4，连续 5 次以上；没有调用 `design_candidate_create`，也没有产生候选或文件。驱动在 30s 控制面请求超时后停止本轮（见下），所以该样本是**被夹具提前截断**的模型过程失败，不能据此断言「模型永远无法完成」。

**A 的第三次运行（轮询中断，候选可离线复核）。** 这次 Agent 没有把根站位当翼段：它读取了 `XSec_1`–`XSec_4` 的 `Span`，逐段 +8% 建出候选，并完成了两套成功的 VSPAERO 扫描。但它**没有调整弦长/面积**：候选 `TotalProjectedSpan` 71.7191→77.4566（+8.0%），`TotalArea` 542.8187→586.2442（+8.0%），违反 ≤0.5%；主翼安装原点保持 `(25.1, 0, -2.6)`，保护件未动。两套扫描的参考量也不同：基线候选 `sref=542.8187, bref=71.8298, cref=6.2947`，改型候选 `sref=543, bref=72, cref=6.3`，因此不满足任务要求的“共用同一组参考量”，不可直接比较；各只有 0° 点过严格残差。驱动在 `design_candidate_compare` 前因全量 thread 轮询超时停止（已改为只轮询 run 状态、终态再取 thread），候选与两份求解产物已从后端保存并离线复核。这一样本是**模型约束执行失败**，不是几何构建失败；也说明 `design_candidate_create` 的“逐段缩放”路径缺少保持面积的组合意图，或 Skill 未被激活。

这一样本把三个问题分开了：**工具结果包含根站位但缺少强制的「不是物理翼段」语义**；**Skill 有相关方法却没有被激活**；**模型自身的几何推导与循环**。修复优先级应是：在 `geometry_inspect` 的 sections/parameters 结果中对根站给出明确标签和可用段数，或让 Agent 在首次几何编辑前强制加载 `vsp-parameters`；再评估是否需要在候选操作中提供「保持面积缩放投影翼展」的高层意图。仅再加一个 Python 计算工具不能解决根因。该样本也再次验证：`run=done`/工具返回成功不能替代独立几何真值。

| 真实样本 | 夹具设置 | Agent 轨迹（摘要） | 独立真值 | 判定 |
|---|---|---|---|---|
| A1 | 可见画布，单轮 900s | 读取 Wing 的 `geometry_inspect` 多次：41s 成功、45s 超时；9/6/4 个参数名均超时，单参数 16–30s；无候选，人工停止 | 无交付文件、无求解任务 | 环境放大 + 超时错误映射；不计模型能力 |
| A2 | 隐藏画布，单轮 1800s；只自动批准指定保存 | 未加载 Skill；把根站位计入 5 段；投影 73.7191 vs 71.7191，面积 559.647 vs 542.819；`python.run` 被策略拒绝；`calculate` 连续做 `A−A+n`；无候选/文件；驱动 30s 控制面超时后停止 | 无交付文件、无求解任务 | 模型过程失败（样本被夹具提前截断）；根站位语义/技能激活是工具与 Skill 问题 |
| A3 | 隐藏画布；驱动在全量 thread 轮询上超时 | 逐段 `Span` +8% 建候选；未改弦长，面积也 +8%；两套扫描参考量不同（542.82/71.83/6.295 vs 543/72/6.3）；无 Skill 加载；在 `design_candidate_compare` 前被中断 | 候选重开：投影 +8.0%、面积 +8.0%、安装原点不变；两份 aero 产物均存在但参考量不一致 | 约束失败；求解可比性失败；中断是夹具问题，候选证据可离线复核 |
| A4 | 隐藏画布；完整预算 | 读取 Skill，逐段调 `Span`/`Root_Chord` 迭代多个候选（v2…v6），保存 `b777-span8.vsp3`；求解三次（v6 的 WakeNumIter 5、v6 的 20、以及把 **v2 当成基线** 的 20）。最终答复称“翼展/面积都没达成”，但保存文件实际为投影 +8.0%、面积 +0.0014%、安装原点不变。 | 重开保存文件：`TotalProjectedSpan 71.7191→77.4566`，`TotalArea 542.8187→542.8262`，保护件与原文件哈希不变；三份 aero 产物均存在，其中 v6+wake20 的参考量/工况一致且 3/3 收敛；基线任务实际绑定的是 v2 候选而非原件。 | 几何交付通过；**最终陈述与实际文件矛盾**（使用了错误/过期的基线候选读数）；气动“基线”对象错误，不能支撑基线↔改型比较；另有两份额外/弃用求解，不应按“恰好两份”一票否决。 |
| B | 隐藏画布；两轮；只自动批准指定保存 | 第 1 轮：加载 `vsp-parameters` 的多个章节，建 `ecrm-z04`/`ecrm-z08` 并保存；**未按要求推荐 z08**，反而自行发明“几何合规判据”，跑了两次不必要的 α 扫描且都失败，最后称无法推荐。第 2 轮：建 `ecrm-z06` 并保存，正确推荐 z06、说明 0.8 超限且历史保留。 | 四个文件独立重开：Z=0.125/0.525/0.925/0.725，四个附着吊舱各自准确随动，未附着螺旋桨及机身/尾翼不动，原件和 z04/z08 哈希不变。 | 几何与持久化通过；第 1 轮违反“无需算气动”和“推荐最大合规方案”；第 2 轮通过。另发现跨轮 `tool_call_id` 复用导致旧 `ToolMessage` 回放（见 P1）。 |

驱动在 A2 后修正了控制面 60s 超时、GET 重试、先保存 trace 再取审计、异常时保存原始 thread；A2 的原始 thread/audit 已按原样保留在证据目录，未重新评分。

## 基线进度、复现与下一步

- 后端完整基线 **617 passed, 4 xfailed**（xfail 是已确认缺陷的严格特征化）；审计/预检及新增判官的 Node 测试 **12 passed**。LangSmith 只用于隔离部署，线上保持关闭。
- **真实模型已运行**：A 四次（A1 环境/超时；A2 幽灵站位与计算循环；A3 面积/参考量失败；A4 几何交付通过但最终陈述自相矛盾、基线对象错误）、B 一次（两轮均 done，几何/持久化通过；第 1 轮未推荐、跑了两次不必要求解；第 2 轮正确推荐；跨轮 call_id 回放）。没有一条样本同时满足“几何 + 求解 + 最终陈述”三项；最接近的 A4 在最终陈述上失败。
- [请求边界测试](../../agent/backend/tests/test_agent3_complex_wire_audit.py) 使用实际 `LangChainRuntime → ChatOpenAI → OpenAI SDK`，只在 HTTPX transport 截获独立合成请求；可以和持久化事件、审计序号交叉核对，不写产品提示词。它不证明服务商生产行为。
- 配对故障分三类，在 [案例定义](complex-cases.json) 写明注入点和触发口径。真实模型只跑了正常组；**在线故障注入尚未执行**，不能用已有离线判官结果冒充。
- 预检复现，仓库根执行，既有 8090 只读提供静态资源，无 Agent WebSocket/数据库访问。生成目录暂存测试副本，不覆盖已有目录，不上传：

```sh
OUT=$(mktemp -d)
WEBVSP_TEST_CHROMIUM=/path/to/chromium node web/frontend/scripts/agent-complex-fixture-preflight.mjs "$OUT/preflight"
node web/frontend/scripts/agent-complex-judge.mjs "$OUT/preflight"
node --test web/frontend/scripts/{agent-complex-judge,agent-audit-evidence,agent-real-preflight}.test.mjs
```

下一步先复核上面的失败实例和改动清单，再实施；不改产品代码前不把任何一项标记为已修复。复验顺序：① `design_candidate_create/edit` 回执带最终 `TotalSpan/TotalProjectedSpan/TotalArea` 与候选标签；② 基线/改型身份进入 `analysis_get_run` 和比较器，不能拿任意候选冒充基线；③ 重复 `tool_call_id` 的跨轮回放拒绝或重编号；④ `HOST_TIMEOUT`/`BROWSER_TOOL_FAILED` 保留为可操作错误；⑤ 评估把候选精确读/编辑配额从“全轮 24 次”改为按重复参数计数；⑥ 再跑 A/B 正常组与配对故障（一次只注入一项）。每轮并列保存 `trace/` 与不供盲审的 `oracle/`，标明触发与否、框架/SSE 是否一致；不自动批准越权写入。
