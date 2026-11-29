# WebVSP Agent 第二轮改造与验收

> **Historical note (2026-11-29):** where this document records real-model HTTP 402, that check
> used the earlier pay-as-you-go route `https://opencode.ai/inference/openai/v1`. The fixed route
> is now the protocol-specific Go route `https://opencode.ai/inference/go/openai/v1`; those 402
> results describe that earlier deployment, not the current one.

已有 [A/B 报告](agent-ab.md) 证明文件持久化和用户几何目标是不同真值。本轮保留其验收，不把工具数量、最终文字或额外日志当作正确性的替代品。改造通过独立 Docker 项目验证，不复用用户数据库，不重启当前使用的实例。

## 固定模型与证据等级

真实模型仅用 `deepseek-v4.1-flash`，OpenAI-compatible base URL `https://opencode.ai/inference/openai/v1`；最终 POST 为 `/chat/completions`。没有 Ollama 或自动备用模型。密钥不入库、镜像或 trace 采集元数据。脚本化 provider 只验证真实应用路径、故障和安全契约，不计为模型能力。最小真实请求当前返回 HTTP 402；在账户余额条件满足之前，真实模型用例标记**未运行**，不替换为另一模型并宣称通过。

## 版本对照及 LangChain 用法依据

项目安装的 LangChain **1.5.2** 和容器使用相同版本。本轮核对官方 Context engineering、Tools、Skills、HITL、Middleware/Event streaming 与 Testing 指南。Context engineering 明确区分临时 model context、工具可读写上下文和生命周期/persisted state；支持动态 system message 和按请求缩减工具。Skills 官方模式是渐进披露：先小目录、按需完整正文。Middleware 里 `wrap_model_call` / `wrap_tool_call` 可做确定性约束和脱敏，HITL 的 native per-call interrupt 有真实 `tool_call_id`、独立 resume schema，`reject` 与 `respond` 的语义不同。Event streaming v3 有 typed projections；本项目当前使用 `stream_mode="updates"` + 自有事件表，故保留前端 SSE 的 v1 兼容，但新增可选运维轨迹。官方建议单测/模拟模型加真实 provider integration 与轨迹 eval 并用，不用全量真实调用替代单测。

| 调整 | 改造前实测/契约 | 验证 |
|---|---|---|
| 主提示分层 | 模块级 Agent prompt 有大篇逐字段 wing、VSPAERO、设计流程和 A/B 保存状态；特殊规则重复且容易互相遮盖 | 抽到 `agent_context.py`，只保留目标、授权、证据、停止和答复契约；模型上下文保留原生中间件 block，不再 `str(content)` 把结构扁平化。按代码断言 <2200 bytes、没有 `Sweep`/保存调用硬编码 |
| 审计边界 | 对话事件能说明提出了工具，但审批没 `call_id`、HITL gate 后很难分辨 Registry/浏览器实际是否执行 | Opt-in SQLite per-run 序号；记录 model invocation/usage、实际进入工具包装、到达 Registry、浏览器 RPC start/end、运行时拒绝和 ToolMessage transcript byte count / truncation flag。模型文本、完整消息、参数值、来源文档或凭证不会进审计。公开分页 endpoint 明示 enabled/recorded，普通展示 events/SSE 不变。需以重放轨迹审计覆盖自身。 |
| 系统可干预 | `HUMAN_REJECTION`/合成结果不天然等于 handler dispatch | 读安装版本 per-call `tool_call_id`，审批 requested/decided 包含同一 id；将 Audit wrapper 放在 HITL 之内，它的 entry 即真正进入 tool wrapper，不把 proposal 当 dispatch |
| 工具返回 | oversized content/data 被随意截预览；artifact 保留全文，UI 事件内 artifact 全部暴露给医生或审计 | 内部观测模型实际看到的字节数、工具名与截断位，无复制正文。逐工具 schema/model response 大小仍需后续设限 |
| Skills / KB | 大技能单次 `skill_load` 结果无法进模型 context；项目向量可把共享 reference 挤出；FTS/vector 无结果时 substring 回退曾 `NameError` | `skill_load` 超长时返回节目录和 digest，按章节传完整正文；`knowledge.py` 排序、引用段代次、子串修复均有离线固定夹具测量，不污染别的项目 |
| 同名选择 | 候选 Worker 和失效 ID 恢复通过 `.find(name)` 选第一个 | 在 Worker 做唯一性检查，恢复不再按名字跳到另一几何；指明父级/ID 的路径仍可用。Case C 的脚本化 oracle 断言原件、候选、指定产物 |
| 引用与 API | base/model 引用混淆及候选局部 `ref` 被用于已有 geometry 的错误调用 | 已有 `base_…` 引用及 `BASE_REF_REQUIRED` 来自第一轮 Docker 实证；第二轮不冒称已零无效调用。模型端点固定 Go v4.1；本地真实接口 status 402，所以第二轮没有推真实模型结果 |

## 验收矩阵

| 问题 | 受控实验 | 必须独立验证的结果 |
|---|---|---|
| 工具发起、审批和实际执行无法精确关联 | 普通读取、拒绝/后续批准（同一 id）、参数错、未知工具、无进展停机、浏览器错误 | 能区分提出、进入工具、Registry 实际分发、浏览器调用、结果；一次逻辑工具调用可有若干浏览器子调用；并行不靠事件顺序猜测。没有看到某条事件不等于证明未执行 |
| 模型收到什么证据 | 超长工具结果、返回精简结果、运行时结束 | 仅采集类型、字节/截断标记与关联 ID，不采新用户原文、密钥、工具正文、模型私有推理。缺少 provider usage 记未知，不推估 token |
| 精确读／改与持久化（保持 A/B） | 正常、目标已存在、目标持久读回不符、已实际写入但核验失败 | 相同真值和 SDS/SSE 口径；敌对对照不误修改原件、不用回执替代重开验证 |
| 同名部件（C） | 明确指定父级的部件、真实歧义暂停、故意传歧义裸名 | 正向只改目标；歧义情况下不建候选/不写入，运行时拒绝裸名选第一个，禁止靠名称恢复选择另一部件 |
| 知识／技能实际可用 | 可控文档与 lexical/向量相关性；超过单次上下文的技能；报告来源 | 记录相关结果的排名/可见范围/来源；避免无关项目资料吞掉相关参考资料；仅把实际给模型的负载算作模型可见 |
| 求解产物归属（D，评估项） | 若测试矩形翼可在合理时间稳定求解，再验证陈旧结果不能冒充本轮产物 | 正式得到绑定快照、工况、实际求解产物后才完成，不把受控脚本的固定答案当样本 |

先交付**确定性执行与审计的底座**，不为更换框架而更换。LangChain 的队列／审批／检查点如果仍能满足要求则保留。优先通过可观察的分发合同消掉具体失败；只有对照显示架构瓶颈仍存在，才扩大改造。现有用户-visible事件/SSE应该兼容；新增审计应可按 run 分页，并显式区分未启用/历史无数据、采集不足、真正执行失败。指标在验收前保持可解释：正确产物、错写、无效调用、审批关联、证据缺口和结论一致性分开计。

## 本轮实测结果（隔离 Docker，2026-11-28）

所有数字只适用于本轮教学夹具与固定脚本；`agent-depth` 镜像是本工作树构建，`vsp.wasm` 由构建缓存提供，与首轮宿主预检不同。真实模型未运行（见末尾）。

| 套件 | 人数 | 结果 | 审计配对 |
|---|---:|---|---|
| A 只读 + 完整 B 正常 | 4（A2、B2） | 4/4：只读不变；产物 15→25°、指定路径摘要一致、独立新会话重开通过 | 每轮 `issues=[]`；B 每轮 4 次 Registry 调用对应 6 次浏览器子调用（含快照层级读和候选归档） |
| B 故障对照 | 4（旧副本 2、核验未知 2） | 4/4：旧副本给 mismatch 且不改写；已落盘但核验未知只报未确认、不重写 | `issues=[]` |
| B 未授权覆盖 | 2 | 2/2：`FILE_EXISTS`，旧副本与原件不变 | `issues=[]` |
| Case C 明确父级 | 1 | 1/1：只改 Workshop Blue 外段；原件、候选原始字节、指定产物在三个独立 WASM 会话交叉一致 | `issues=[]` |
| Case C 真实歧义 | 1 | 1/1：真实 `question_requested`/`waiting_question`，两件同名翼分别列出；不建候选、不写文件、不应用 | `issues=[]` |
| Case C 裸名称拒绝 | 1 | 1/1：冻结基准后按名构建被明确拒绝（`effect_state=no_change`），无产物 | `issues=[]` |

修复前的同名行为已用同一驱动重放：`bare-name-refusal` 产生候选并归档（失败），修复后通过。改造前后 Case C 明确组都要求逐字节/逐会话核对，脚本通过不等于真实模型会选择正确分支。

执行命令（仓库根；镜像需先构建，数据目录必须为空）：

```sh
export WEBVSP_TEST_CHROMIUM=/absolute/path/to/chrome WEBVSP_TEST_REQUIRE_AUDIT=1
OUT=$(mktemp -d)
WEBVSP_PORT=18098 WEBVSP_AGENT_DATA_DIR=$(mktemp -d) \
  WEBVSP_WEB_IMAGE=webvsp:agent-depth WEBVSP_AGENT_IMAGE=webvsp-agent:agent-depth \
  docker compose -p webvsp-depth-ab -f compose.yaml -f deploy/docker/compose.audit.yaml up -d --no-build --wait
WEBVSP_TEST_DEPLOYED_ORIGIN=http://127.0.0.1:18098 \
  node web/frontend/scripts/agent-ab-trace-check.mjs src/test/py/tests/wing.vsp3 "$OUT/control" control 2
# 拒写组：把 provider 换成 --no-overwrite 后另起项目与端口
WEBVSP_AUDIT_PROVIDER_FLAGS=--no-overwrite ... docker compose -p webvsp-depth-refusal ... up -d --no-build --wait
WEBVSP_TEST_DEPLOYED_ORIGIN=http://127.0.0.1:18099 \
  node web/frontend/scripts/agent-ab-trace-check.mjs src/test/py/tests/wing.vsp3 "$OUT/refusal" refusal 2
# Case C：额外叠加 compose.audit-c.yaml
WEBVSP_TEST_DEPLOYED_ORIGIN=http://127.0.0.1:18097 \
  node web/frontend/scripts/agent-c-trace-check.mjs "$OUT/case-c" scripted 1
```

后端完整套件 600 项、前端 Agent 单测 31 项通过；知识检索／技能离线 76 项通过（脚本另测）。审计记录在 `trace/*-operational.json`，与 `trace/`、`oracle/`、`assess/` 分开；评分器对缺配对、未知分发、多出浏览器结束等直接报 issue。

### 审计裁判的缺失与错配复验

[共享裁判](../../web/frontend/scripts/agent-audit-evidence.mjs)不再只比对事件 ID 集合：它检查唯一 ID 和起止顺序、Registry 区间归属、浏览器 RPC 是否真的处于同一个 Registry 尝试，以及拒绝审批的调用没有实际分发。成功且带 Registry 回执耗时的对话事件必须对应分发，不能靠成对删整段绕过核验。工具抛异常可以没有 Registry 返回；未到审批或合法重试也不能与错误混为一谈。`registryCalls` 统计不同的逻辑调用，`registryAttempts` 统计实际进入 Registry 的次数。没有额外记录消息正文。

[离线负例](../../web/frontend/scripts/agent-audit-evidence.test.mjs)覆盖跨调用搬移一对 RPC、删除完整分发区间、孤立结束、重复 ID、拒绝后分发与游标不推进。使用新裁判复评既有隔离 Docker 证据：22 条 A/B（包括复跑）、3 条 C、3 条 D 均未出现审计关联错误。这是复评，不计新增模型样本；它仍不能证明审计边界之外未发生副作用。

### 供应商失败的结构化证据

[失败分类](../../agent/backend/app/models/provider_failure.py)不写供应商原始响应；401、402、403、404、429、连接失败和超时分别可辨识。真实 Agent 的模型错误事件保留稳定的 `code` 和可用的 `provider_http_status`；运行记录及任务检查点只保留安全摘要。连接测试沿用外层 HTTP 502，新增结构化的 `detail`；测试脚本兼容先前的文本错误格式。

在空数据库的隔离部署中，用固定 `deepseek-v4.1-flash` 实测：A/B 预检退出 3；另用 [失败链路脚本](../../web/frontend/scripts/agent-provider-failure-check.mjs) 单独运行一条固定短消息，观察到 `PROVIDER_PAYMENT_REQUIRED`、1 次模型调用、0 次工具调用，没有模型答复或供应商账单链接。此探针不是 A/B/C 打分样本。后端全量 614 项，前端 Agent 单测 31 项，审计与预检脚本 9 项通过。

## 仍未完成

- **真实模型矩阵未运行**：`https://opencode.ai/inference/openai/v1` + `deepseek-v4.1-flash` 的最小请求连续复查返回 HTTP 402（余额不足）。真实 A/B/C 入口现先通过隔离容器预检；出口 `3` 表示未开始（无项目、无轨迹、无样本），不是模型评测失败。按固定单一模型约定不换模型、不回退 Ollama。脚本对照证明应用路径、故障处理和审计契约，不证明模型自主选择质量。
- **模型侧贪心未验证**：本轮新增的同名拒绝、`PARAMETER_REF_OUT_OF_SCOPE`、技能分段都没有真实模型样本；提示词缩短是否改善工具选择需要 402 解除后重跑。
- **审计边界**：不记录 SDK 内部 HTTP 重试、模型私有推理和消息正文；`recorded=false` 只表示本轮未开启采集或历史无数据。浏览器 RPC 内部进一步的 WASM 操作不逐条记录。
- **D（VSPAERO 产物归属）** 后续已用隔离 Docker 通过两轮脚本化对照：相同工况复用、改变工况重新求解，未收敛时只报告趋势。详见 [Case D](case-d.md)。知识指标是离线合成语料，不代表生产语料召回率。
