# 内网 OpenAI 模型配置与全前端极简化实施计划

本文档整合产品需求、架构基线（[agent-baseline.md](architecture/agent-baseline.md)）以及两轮架构评审修订结论，作为实施与验收的唯一基线。

## 1. 目标与已锁定决策

1. **会话级模型与推理记忆（1B）**：新建会话立即持久化当前全局默认 `(provider_id, model_id)`；已有会话独立保存所选模型与推理档位；修改全局默认不影响已有会话；每次 Run 冻结本次执行配置，覆盖重试、审批恢复、提问恢复与记忆提取，多会话并发互不串模型。
2. **单次点击、两步真实探测（2A）**：单模型「测试」按序验证基础对话与流式工具调用，复用 Agent 生产流式请求构造与 SSE 解析逻辑。
3. **纯内网空白初始化（3）**：移除所有公网厂商预设，全新空库启动处于「未配置模型」状态，不合成激活的公网地址，不预填虚构内网 IP 或假想已安装模型，仅提供空白「+ 新增网关」入口，支持无限网关。
4. **Copilot 底栏统一快捷选型（4）**：输入框底栏并排放置 `[模型 · 窗口 ▾]` 与唯一推理选择器（仅对支持的模型展示有效档位）。
5. **组件库极简**：删除组件库卡片网格简介，只留标题、SVG 预览与关键尺寸，来源与许可证信息留在右侧详情元数据区。
6. **零问号全前端减法**：彻底清理冗余解释小字，**不新增带圈 `?` 帮助图标**。纯解释与教程空态直接删除；影响工程判断或不可逆后果的内容用短标题或字段标签直述；偶发长文本走点击行展开或已有 `<details>` 折叠。
7. **硬性约束**：兼容 Win7 Chrome 109（禁用 `:has()`、`color-mix()`、`popover` 属性、`structuredClone`、`Object.hasOwn`）、纯离线内网与子路径反代；不改变 OpenVSP 原生界面行为；保留公共项目与证据 API。

---

## 2. 后端架构与关键设计

### 2.1 四层配置职责与唯一配置解析路径

| 层级 | 持久化位置 | 职责 |
|---|---|---|
| 网关 | `a3_providers`（[schema.py](../agent/backend/app/agent3/persistence/schema.py)） | 网关连接与逐模型元数据唯一数据源（含不可变连接标识 `connection_uid`、地址、密钥、TLS/超时、协议方言、自定义请求头、`models_json`） |
| 全局默认 | `a3_provider` | 保存全局默认指针 `(active_provider_id, model)` 并同步活动网关摘要，仅用于初始化新会话与兼容旧接口 |
| 会话 | `a3_threads` 新增 `provider_id`、`model_id`、`reasoning_effort` | 持久化该会话绑定的网关、模型与推理档位 |
| 运行（Run） | `a3_runs` 新增 `llm_snapshot_json` | 冻结本次执行的非敏感配置，覆盖重试、审批恢复、提问恢复与记忆提取 |

统一解析与隔离规则：

- **统一读取入口与模型有效性 SSOT**：启动加载（[bootstrap.py](../agent/backend/app/bootstrap.py)）、健康检查、设置页、模型测试、新会话初始化、审批/提问恢复与 Run 执行全部复用 [provider_config.py](../agent/backend/app/agent3/provider_config.py) 的 `validate_provider_model`。非固定模式下环境变量网关首次启动即落库为真实 `env_gateway` 行（消除仅展示层的幽灵网关）；修改当前活动网关并仅点击「保存网关」时，同步更新内存配置与兼容摘要；当活动网关被禁用、被删空模型或当前默认模型被移除且无可用替代时，立即清空全局默认且禁止 `/provider/select` 重新激活已删模型。固定部署模式（`WEBVSP_AGENT_FIXED_PROVIDER=1`）同样强制校验 Run 快照一致性与跨环境导入会话确认。
- **连接身份校验与事务原子性**：`a3_providers` 新增 `connection_uid TEXT`（创建网关时生成 UUID；修改 `base_url` 时重新生成；仅轮换 `api_key` 或 `extra_headers` 时保持不变；固定部署按规范化 `base_url` 生成确定性 `connection_uid`）。`a3_runs.llm_snapshot_json` 冻结 `provider_id`、`connection_uid`、`base_url`、`model`、`context_window`、`max_output_tokens`、`vision`、`reasoning_effort`、`thinking_protocol`、`timeout_s`、`verify_tls`，**严禁落盘明文 `api_key` 或敏感请求头**。`POST /threads/{id}/turns` 与 `POST /threads/{id}/resume` 在 `BEGIN IMMEDIATE` 单事务内按序完成「重复 `client_message_id` 幂等回执 → 活跃状态检查 → 附件校验 → 实时读取会话绑定并首次锁存 → 冻结 Run 快照与入队」。删除网关时在同一事务中将绑定该网关的旧会话标记为 `provider_id = "__deleted__"`（前端新增网关采用 UUID 避免 ID 复用）。恢复执行时校验 `provider_id`、`enabled`、模型启用状态与 `connection_uid` / `model` 一致后再读取实时 `api_key` / `extra_headers`；任一项失效即在消耗审批/提问前中止恢复并报 `409`。
- **消除审批恢复死锁**：[threads.py:474](../agent/backend/app/agent3/routes/threads.py:474) 在调用 `claim_approval()` / 领取提问回答**之前**先校验模型绑定与 `connection_uid`。若原绑定失效，返回 `409 MODEL_BINDING_UNAVAILABLE` 且不消耗审批状态，用户可先停止旧任务（转入 `paused`），再选新模型继续，不陷入「禁切模型又无法恢复」的死锁。
- **运行期后端强锁**：会话处于 `queued` / `running` / `waiting_approval` / `waiting_question` 时，`PATCH /api/agent3/threads/{thread_id}` 修改模型或推理档位返回 `409 THREAD_RUNNING`。
- **记忆提取全链路隔离**：[memory_extractor.py:64](../agent/backend/app/agent3/memory_extractor.py:64) 与第 137 行接收本次 Run 对应的 `LLMConfig`，且判定 `configured` 而非 `api_key` 非空，兼容免鉴权内网网关。
- 复用现有不可变 [LLMConfig](../agent/backend/app/models/client.py:41)，不另建模型路由框架或自动降级层。

### 2.2 会话来源与绑定规则

| 会话来源 | 模型绑定行为 |
|---|---|
| 新建会话（`POST /threads`） | 立即快照并持久化当前全局默认 `(provider_id, model_id)`；若全局未配置模型则留空等待选型 |
| 已有本地会话 | 始终使用自身绑定；修改全局默认绝不影响已有会话 |
| 旧库历史会话或空库未绑定会话 | 首次执行或显式点击底栏模型时原子锁存一次绑定，此后不再随全局默认漂移 |
| 绑定网关或模型被删/禁用 | 删网关时将旧会话置为 `"__deleted__"`，标记 `binding_invalid = true`，明确提示在底栏重新选择，禁止静默切到其他网关 |
| 跨环境导入会话 | 导出时剥离环境绑定并标记需重新选型（`provider_id = "__imported__"`），导入后强制要求选择本机模型，即便本机存在同名网关也不自动绑定 |

### 2.3 纯内网空白初始化

修复 [config.py:15](../agent/backend/app/config.py:15) 默认公网地址与 [provider.py:167](../agent/backend/app/agent3/routes/provider.py:167) 合成公网激活项：

- 全新空库且未配置环境变量 `WEBVSP_AGENT_LLM_BASE_URL` / `WEBVSP_AGENT_LLM_API_KEY` 时：`state.llm.config.configured = False`，`GET /api/agent3/providers` 返回 `[]`，不生成合成 `custom` 激活项，不发起任何公网请求。
- 不预填虚构公司 IP，不把 `deepseek-v4` / `qwen3.8` 预置为已安装模型；前端直接呈现空白「+ 新增网关」表单（URL placeholder 展示 `http://10.x.x.x:8000/v1`）。
- 完整保留已有数据库配置与 `WEBVSP_AGENT_FIXED_PROVIDER=1` 固定模式。

### 2.4 逐模型元数据与拉取保护

`a3_providers.models_json` 为唯一逐模型元数据存储：

```ts
export interface ProviderModel {
  id: string
  label: string
  context_window: number             // 精确整数，[8192, 2097152]，默认 131072
  max_output_tokens?: number | null  // 可选精确整数，留空按网关默认
  capabilities: ('chat' | 'tools' | 'vision' | 'reasoning' | 'embedding')[]
  vision?: 'auto' | 'on' | 'off'     // 默认 'auto' 走 capabilities.py 推断
  enabled: boolean                   // 默认 true
  context_window_manual?: boolean    // 人工改过窗口时防止重新拉取覆盖
}
```

- 保留 `embedding` 能力枚举以兼容 [schemas.py:345](../agent/backend/app/agent3/routes/schemas.py:345) 与向量嵌入配置。
- `POST /api/agent3/provider/fetch-models` 解析 vLLM / SGLang / LiteLLM 返回的 `max_model_len` / `context_length` / `context_window`，且重新拉取绝不覆盖用户手工修改过的 `label`、`context_window`、`max_output_tokens`、`vision`、`enabled`。
- 窗口按精确整数落盘，界面统一换算展示（`1024` 整倍显示 `32K`/`64K`/`128K`/`256K`，编辑框回显精确整数）。

### 2.5 上下文预算与跨会话 Token 隔离

1. **预算计算与请求输出上限严格对齐（消除溢出缺口）**：
   - 预算评估（[context_assembler.py](../agent/backend/app/agent3/context_assembler.py)）与实际请求（[provider_client.py](../agent/backend/app/agent3/provider_client.py)）共用同一函数 `resolve_context_budget(context_window, max_output_tokens)`，始终保证核心不变量：
     `最终输入 Token 估算 + 实际请求最大输出 <= context_window`
   - 若用户显式设置了 `max_output_tokens`：将实际发送的输出上限夹紧至 `min(max_output_tokens, max(512, context_window - 2048))`，并按该实际输出上限完整预留 `effective_input_budget = context_window - effective_output_limit`。
   - 若 `max_output_tokens` 留空：按 `default_reserve = min(4096, max(1024, context_window // 4))` 预留余量，`effective_input_budget = max(2048, context_window - default_reserve)`，且请求不强行传 `max_tokens`（或按网关默认）。
   - 一级折叠阈值 `55%`、二级压缩阈值 `65%`；估算超过 `effective_input_budget * 0.75` 时解除 [context_assembler.py:778](../agent/backend/app/agent3/context_assembler.py:778) 中 `< 12` 条消息跳过压缩的硬限制。
   - 切换小窗口后重评历史；当历史压缩在当前用户消息已入库后触发时，[context_assembler.py](../agent/backend/app/agent3/context_assembler.py) 仅凭 `metadata.is_resume_prompt` 区分内部续跑提示（不按文案前缀猜测），仅压缩当前用户消息之前的历史，并在摘要行之后原样追加当前用户消息（完整保留正文与附件元数据，绝不把当前提问揉进摘要或截断）。正式发送前对**完整组装请求**（系统提示词 + 工具定义 + 图片 + 历史消息）做最终预检；压缩与裁切后仍超窗时明确报 `CONTEXT_WINDOW_EXCEEDED` 错误，不发送必败请求。
2. **复用已有消息 usage 实现会话级 Token 隔离（免 `model_calls` 表迁移）**：
   - **项目累计消耗**（`calls`、`prompt_tokens`、`completion_tokens`、`cost_usd`）继续由 `model_calls` 统计。
   - **会话当前上下文占用**（`last_prompt_tokens`）直接复用 [threads_repo.py](../agent/backend/app/agent3/persistence/threads_repo.py) 的 `latest_thread_prompt_tokens(thread_id, expected_model, expected_provider_id, expected_connection_uid)`，按完整模型身份 `(provider_id, connection_uid, model)`（缺省时回查所属 Run 快照）匹配最近一条助手消息的 `metadata.usage.input_tokens`；跨网关切换同名模型或刚压缩后归零并回退到新模型实时字符估算。
   - **会话上下文上限**（`context_budget`）返回该会话当前绑定模型的 `context_window`。
   - 同步修复前端全部三处污染路径：[agentStore.ts](../web/frontend/src/domain/agent/agentStore.ts)（含会话元数据读写版本号防止旧 `GET` 覆盖新 `PATCH`）、[agentSideEffects.ts](../web/frontend/src/domain/agent/agentSideEffects.ts) 与 [CopilotTokenStrip.tsx](../web/frontend/src/features/copilot/CopilotTokenStrip.tsx)（当前上下文条严禁拿项目累计 `totalInput` 兜底）。

### 2.6 两步真实模型探测

升级 `POST /api/agent3/provider/test`，单次点击执行两步：

1. **Step 1 基础对话**：校验连接、TLS、鉴权与有效文本响应，记录 `latency_ms`。
2. **Step 2 流式工具探测**：直接复用 [provider_client.py](../agent/backend/app/agent3/provider_client.py) 的请求参数构造与 SSE 解析器（`stream=True` + 极简 `ping` 工具），校验流式 `finish_reason` 完整性（缺终止原因判 `stream_error` / `INCOMPLETE_STREAM`）并对返回的所有工具调用逐一校验（任何异常工具名或缺少非空字符串 `message` 均判 `tool_call_error`）。

精确五态判定：

| 实际结果 | 返回状态 `status` | 界面徽标 |
|---|---|---|
| 对话成功，流式工具调用有效 | `passed` | `✓ 326 ms` |
| 对话成功，流式返回正常但未调用工具 | `tools_unverified` | `⚠ 工具未验证` |
| 对话成功，流式响应为空、缺少终止标记或解析失败 | `stream_error` | `✗ 流式异常` |
| 对话成功，但工具名或参数 schema 非法 | `tool_call_error` | `✗ 工具调用异常` |
| 连接、TLS、鉴权或 HTTP 失败 | `chat_error` | `✗ 鉴权失败` / `✗ 连接失败` |

点击徽标展开原始诊断；前端通过 [providerDraftGuard.ts](../web/frontend/src/features/workspace-menu/providerDraftGuard.ts) 隔离跨网关 `fetchModels` 响应（并合入最新草稿）与逐行独立测试代次（编辑行 B 不中断行 A 测试；修改连接参数或切换网关时统一失效旧请求）。

### 2.7 统一推理控制与协议方言

修复 [provider_client.py](../agent/backend/app/agent3/provider_client.py) 的参数冲突，并移除前端全局 `localStorage` 推理设置对会话的覆盖（[agentStore.ts](../web/frontend/src/domain/agent/agentStore.ts)）：

- 网关高级设置提供协议方言 `thinking_protocol`：`auto`（自动）/ `openai`（标准 OpenAI）/ `deepseek` / `qwen`（兼容旧库 `thinking_mode` 迁移）。
- 仅按模型与协议的实际能力向底栏暴露有效选项，绝不展示与「默认」生成完全相同请求体的假「关闭」项：
  - 普通非推理模型（且协议不支持显式思考开关）：底栏**不显示**推理选择器。
  - 支持推理强度（`openai` 推理模型等）：展示 `默认 / 低 / 中`（仅在协议支持显式关闭时增加 `关闭`）。
  - 支持显式思考开关（`qwen` `enable_thinking`、`deepseek` `thinking`）：展示 `默认 / 关闭 / 低 / 中`。
- 切换模型时（`PATCH /threads/{id}`、运行快照构造与执行循环）自动将不兼容的 `reasoning_effort` 原子归一化为 `default`，且请求构造器 [client.py](../agent/backend/app/models/client.py) 强制按模型能力过滤，严禁向非推理模型下发 `reasoning_effort` / `enable_thinking` / `thinking`。
- 模型测试与正式运行共用同一请求参数构造器，普通 OpenAI 网关默认不附加任何厂商私有字段。

### 2.8 接口与项目包兼容

- `PATCH /api/agent3/threads/{thread_id}` 保持直接返回扁平 `Thread` 对象（附加 `provider_id`、`model_id`、`reasoning_effort`、`context_budget`、`binding_invalid`），兼容 [api3.ts:255](../web/frontend/src/agent/workbench/api3.ts:255) 会话重命名。
- [bundle_export.py](../agent/backend/app/api/routers/bundle_export.py) 导出 `a3_threads` 时将 `provider_id` 置为 `"__imported__"`、`model_id` 置空（保留 `reasoning_effort`），并将 `a3_runs.llm_snapshot_json` 脱敏为仅含 `{model, context_window, reasoning_effort}` 的审计摘要（零密钥、零内网地址、零自定义头）。
- [bundle_import.py](../agent/backend/app/api/routers/bundle_import.py) 对任何旧包中的环境绑定同样置为 `"__imported__"`，强制用户选择本机模型，杜绝同名网关误绑定。

---

## 3. 前端设计：紧凑模型配置与零问号极简清扫

### 3.1 设置页「模型配置」（[SettingsModal.tsx](../web/frontend/src/features/workspace-menu/SettingsModal.tsx)）

弹窗在模型页展宽至 `min(840px, 94vw)`，左右分栏、低密度布局：

- **左栏（网关列表）**：网关名、启用模型数、默认标识、顶部 `+ 新增网关`、删除自定义网关；存在未保存编辑时切换网关提示确认，避免静默丢失修改。
- **右栏上区（网关连接）**：
  - 网关名称、API URL（placeholder `http://10.x.x.x:8000/v1`）、API Key（已配置时展示掩码提示如 `已配置 (…abcd)`，未配置时显示 `可选`，附清除勾选）。
  - 折叠区「高级连接」：跳过 HTTPS 证书校验（仅自签名内网）、超时秒数、协议方言（`自动 / 标准 OpenAI / DeepSeek / Qwen`）、自定义请求头。
  - 显式「保存网关」按钮（仅保存，不改变全局默认与当前会话）。
- **右栏下区（5 列紧凑模型表）**：
  - 工具栏：`获取模型列表`、`+ 手动添加`、搜索过滤。
  - 默认行仅 5 列：`启用 | 模型 | 上下文 | 测试 | 操作`。
  - 测试结果仅显示短徽标（`✓ 326 ms` / `⚠ 工具未验证` / `✗ 流式异常` / `✗ 工具调用异常` / `✗ 鉴权失败`），点击展开诊断详情。
  - 点击模型行或编辑按钮展开单模型配置面板：模型 ID、显示名称、上下文长度（可输入下拉框，内置 `32K` / `64K` / `128K` / `256K` 并允许任意整数）、最大输出（可选整数）、视觉输入（`自动 / 支持 / 不支持`）、「设为默认」按钮。
- 原「知识库向量嵌入」折叠收纳至页面底部。

### 3.2 Copilot 底栏（[Composer.tsx](../web/frontend/src/features/copilot/Composer.tsx)）

- 并排放置 `[deepseek-v4 · 128K ▾]` 与条件显示的 `[推理: 默认 ▾]`（未配置或绑定失效时显示 `[选择模型…]`；运行中锁定）。
- 异步切型保护：切换模型的 `PATCH` 请求完成前禁用发送按钮与回车提交；请求失败时自动回滚至上一次有效模型、保留输入框草稿并给出简短提示。
- 窄侧栏与英文界面约束：模型胶囊设置 `min-width: 0; max-width` 与省略号截断，绝不挤压发送/停止按钮。

### 3.3 全前端冗余文字清扫表（零 `?` 图标原则）

原则：**不新增 `<HelpTip />` 组件，全前端零问号图标**。废话与教程直接删；工程后果与单位用短标题或标签直述；偶发长说明走点击展开或已有 `<details>`。

| 模块与文件 | 直接删除 | 精简保留 / 交互方式 |
|---|---|---|
| **设置 · 常规与模型** ([SettingsModal.tsx](../web/frontend/src/features/workspace-menu/SettingsModal.tsx)、[studioZh.ts](../web/frontend/src/i18n/dicts/studioZh.ts)) | `lang.sub`、`keymap.sub` 及选项括号、`layout.sub`、`pricing.sub`（修复原“右侧面板”方向错）、`units.sub`、本地标签冗余 `reasoning` 整行、`provider.hint`、各字段冗长括号、`kb.empty`、`skills.empty`、`memory.empty` | `显示单位制（账本恒为 SI）`、`Token 估算单价 (USD/1M)`（placeholder `0 = 隐藏`）；快捷键选项 `Studio CAD` / `OpenVSP 经典` / `Blender` |
| **设置 · 权限与技能** ([SettingsModal.tsx](../web/frontend/src/features/workspace-menu/SettingsModal.tsx)) | 权限策略 3 项的 `.settings-row-sub` 明细说明；技能卡片默认展开的长描述 | 权限收为单行 `[隔离建模与仿真] [自动允许 ▾]` 等；技能列表展示 `[技能名] [内置/自定义] [开关]`，点击行按需展开完整描述（不裁剪自定义内容） |
| **Copilot 与审批卡片** ([CopilotPanel.tsx](../web/frontend/src/features/copilot/CopilotPanel.tsx)、[Composer.tsx](../web/frontend/src/features/copilot/Composer.tsx)、[PinParamPicker.tsx](../web/frontend/src/features/copilot/PinParamPicker.tsx)、[RuntimeCards.tsx](../web/frontend/src/features/copilot/RuntimeCards.tsx)、[copilotZh.ts](../web/frontend/src/i18n/dicts/copilotZh.ts)) | `copilot.emptySub`（修复`左侧`方向错）、`copilot.offlineSub`、离线横幅长尾巴、`card.approval.scopeHint`、审批卡片多句正文段落 | 空态仅留简短标题；占位符改为 `输入设计需求…` / `AI 执行中…` / `AI 后端离线` / `拒绝原因（选填）…` / `搜索参数或分组…`；审批短标题直述后果：`应用到画布（不保存文件）`、`替换当前画布模型（不保存文件）`、`保存至 /work/xxx.vsp3`、`覆盖 /work/xxx.vsp3？` |
| **工程气动底栏** ([AeroPerformancePane.tsx](../web/frontend/src/features/engineering-deck/AeroPerformancePane.tsx)、[FidelityDisclosure.tsx](../web/frontend/src/design-system/FidelityDisclosure.tsx)) | `aeroDeck.emptyModelHint`、`noPolarHint`、`noPerfHint`、重复的 `staleDataNote` 段落 | 空卡片仅显示 `暂无极曲线` / `未计算`；**保留** `(模型单位)`、`旧快照 · 需重算`、可信度等级（沿用已有 `<details>` 折叠）及实时告警 |
| **Python 控制台** ([PythonDeckPane.tsx](../web/frontend/src/features/console/PythonDeckPane.tsx)) | `outputEmpty` 66 字默认教程、`openPopoverEmpty` 后半句、`historyEmpty`、`restartTitle` 括号 | 仅留简洁空态与按钮标签 |
| **3D 视口与悬浮条** ([CpFieldOverlay.tsx](../web/frontend/src/features/viewport/CpFieldOverlay.tsx)、[FloatingActionPill.tsx](../web/frontend/src/features/viewport/FloatingActionPill.tsx)) | `pausedLabel` 括号说明、`cpCloseOverlay` / `pinOverlayTitle` 冗余后缀 | 保留实时 G/R 变换与 3D 拾取提示 |
| **CAD 导出** ([CadExportModal.tsx](../web/frontend/src/features/export/CadExportModal.tsx)) | `export.offlineHint` 整段、6 条 `export.fmt*Hint` 解释段落、离线单选括号 | `nurbsLegend` 改为 `高级选项`；保留实时 STEP Sidecar 不可用警告 |
| **组件库** ([StarterLibraryModal.tsx](../web/frontend/src/features/starters/StarterLibraryModal.tsx)) | `.component-lib-card-desc` 卡片简介、重复许可证长句、`detailsEmpty`、空描述路径兜底、空态教程 | 卡片只留标题 + SVG 预览 + 关键尺寸；右侧详情保留来源/许可证元数据与参数表单 |
| **大纲、参数页、历史、顶栏、菜单与通知** ([GeomTreeList.tsx](../web/frontend/src/features/outliner/GeomTreeList.tsx)、[BranchFilesList.tsx](../web/frontend/src/features/outliner/BranchFilesList.tsx)、[FltkInspectorHost.tsx](../web/frontend/src/features/inspector/FltkInspectorHost.tsx)、[HistoryControls.tsx](../web/frontend/src/features/history/HistoryControls.tsx)、[StudioTopbar.tsx](../web/frontend/src/shell/StudioTopbar.tsx)、[ShortcutsModal.tsx](../web/frontend/src/features/workspace-menu/ShortcutsModal.tsx)、[WorkspaceMenu.tsx](../web/frontend/src/features/workspace-menu/WorkspaceMenu.tsx)、[PartialImportNotice.tsx](../web/frontend/src/PartialImportNotice.tsx)) | `outliner.emptyModel`（修复`右侧`）、`inspector.emptyHint`（修复`左侧`）、`BranchFilesList` 重复 `workspace.empty`、`history.noParmEdits` / `noCheckpoints`、`history.nativeStack` 括号、顶栏与工作区菜单 `?` 徽标、`shortcuts` 方案括号、`notice.partialImportMerged`（保留主部分导入错误横幅） | 顶栏快捷键按钮改为极简键盘 SVG 图标；`menu.settings` 精简为 `设置…`；`history.nativeStack` 精简为 `原生撤销栈`；清理中英文未用翻译键，确保 `check:i18n` 零告警 |

---

## 4. 四阶段实施路线

### Phase 1：内网模型配置基础（后端 + 设置页）

- **后端**：统一 `a3_providers` 解析入口覆盖启动（[bootstrap.py](../agent/backend/app/bootstrap.py)）、健康检查与路由；`connection_uid` 字段与旧库幂等迁移；纯内网空白初始化；`models_json` 逐模型元数据（保留 `embedding`）；`/fetch-models` 读 `max_model_len` 且保护人工修改；统一 `thinking_protocol` 请求构造器；复用 [provider_client.py](../agent/backend/app/agent3/provider_client.py) 的两步五态流式 `/provider/test`；保持 `/provider/switch` 与 `activate` 兼容。
- **前端**：[SettingsModal.tsx](../web/frontend/src/features/workspace-menu/SettingsModal.tsx) 左右分栏、5 列紧凑模型表 + 点击展开单模型配置、未保存切换提醒、简短测试徽标与变更自动失效、保存网关与设为默认分离。

### Phase 2：会话级模型隔离、动态预算与 Copilot 底栏

- **后端**：`a3_threads`（`provider_id`、`model_id`、`reasoning_effort`）与 `a3_runs`（`llm_snapshot_json`）迁移；扁平 `PATCH /threads/{id}` 兼容与运行期 `409`；审批/提问领取前校验绑定与 `connection_uid` 消除死锁；记忆提取全链路传 `LLMConfig` 并按 `configured` 判定；`resolve_context_budget` 统一输入预算与请求最大输出、解除 `< 12` 超预算跳过压缩、发送前全量预检；按 `a3_messages` 隔离会话当前 Token 占用；[bundle_export.py](../agent/backend/app/api/routers/bundle_export.py) 与 [bundle_import.py](../agent/backend/app/api/routers/bundle_import.py) 导出脱敏并强制跨环境重选。
- **前端**：[agentStore.ts](../web/frontend/src/domain/agent/agentStore.ts)、[agentSideEffects.ts](../web/frontend/src/domain/agent/agentSideEffects.ts)、[CopilotTokenStrip.tsx](../web/frontend/src/features/copilot/CopilotTokenStrip.tsx) 清除跨会话/累计 Token 污染及全局 `localStorage` 推理覆盖；[Composer.tsx](../web/frontend/src/features/copilot/Composer.tsx) 底栏并排模型与条件推理选择器、切换中禁发、失败回滚保草稿、窄栏与英文自适应。

### Phase 3：全前端极简化清扫（零问号）

- 按第 3.3 节完成全前端冗余文案删除、审批短标题改写、组件库极简化、5 处左右方向文案错误与 `BranchFilesList` 双重空态修复，同步删净中英翻译未用键与废弃 CSS。

### Phase 4：全链路验收与隔离容器验证

- 运行后端 `pytest`、前端 `vitest` / `chrome109.test.ts` / `check:i18n` / `typecheck` / `oxlint` / `build` 与 `scripts/check-doc-links.py`。
- 所有集成与容器验证使用**一次性临时目录与独立容器卷**，不触碰已有部署数据；完成后如实报告未验证项（如尚未接入真实内网大模型实机）。

---

## 5. 验收矩阵

| # | 验收场景 | 预期结果 |
|---|---|---|
| 1 | 全新空库启动 | 无激活公网模型，不发任何公网请求，直接展示新增内网网关入口 |
| 2 | 修改活动网关并仅保存后重启 | 启动解析与列表读取一致均为新地址，不回退到旧 `a3_provider` 地址 |
| 3 | 重新获取模型列表 | 自动读取 `max_model_len`，同时保留人工修改过的窗口、显示名与开关 |
| 4 | 两个会话并发执行不同模型 | 各自发往对应网关与模型，Token 占用与进度条互不污染 |
| 5 | 等待审批时修改网关地址或删除模型 | 领取审批前拦截报错且不消耗审批；允许停止旧任务后重选模型，不把新密钥发给旧地址 |
| 6 | 等待审批时仅修改全局默认模型或轮换同一网关密钥 | 原任务恢复及后续记忆提取仍使用原 Run 冻结配置并成功续跑 |
| 7 | 大输出配置与 128K -> 32K 切换 | `估算输入 + 实际请求最大输出 <= 上下文窗口`，不因 `< 12` 条消息溢出，超限前明确报错 |
| 8 | 免鉴权内网网关（空 API Key） | 获取列表、两步流式探测、正式对话、工具调用与记忆提取全部正常 |
| 9 | 导出项目包并在含同名网关环境导入 | 零密钥/零内网地址泄露，导入会话强制提示选择本机模型，不误绑同名网关 |
| 10 | 窄侧栏、英文界面、切换失败与 Chrome 109 | 底栏不挤压发送/停止按钮；切型中禁发、失败回滚保草稿；全站零问号且兼容 Chrome 109 |
| 11 | 真实内网模型端到端验证 | 待接入真实内网模型后完成流式对话与 OpenVSP 工具调用实测（未测前明确标注） |
