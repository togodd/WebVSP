> **2026-11-29 update:** the legacy `candidate.create/list/compare/promote` family and
> `app/agent3/candidates.py` were removed. References below describe the pre-removal state.

# WebVSP Agent 3.0 首轮工具盘点：案例 A（只读）／B（改几何并另存）

**结论。** 当前工作树的模型工具目录是**未绑定 30 项、浏览器绑定 51 项**（分别为 29／50 个 WebVSP 注册项，均另含原生 `write_todos`；两个配置合计 61 个不同注册/原生契约、58 个不同模型侧名字）。已绑定但浏览器离线仍是 51 项，不会自动裁掉不可执行工具；正常 API 排队调用即使未提交 session 也可能进入这套目录。首轮应优先比较 **A 的目标识别与参数/单位证据**、**B 的冻结候选、最终读回与指定文件核验**，而非按调用次数删工具。`workspace_save_candidate` 的持久化证据应保留；`geometry_inspect` 的目标与单位契约应收紧；两个案例都不应借 `python_run`、实时模型替换或求解来掩盖原有接口的缺口。

这份清单记录修复前的注册/契约基线；[A/B 实测及 Docker 复测](agent-ab.md)验证了专用路径，并记录后续对翼段地址、角度单位和冻结引用的改动。没有增加顶层工具。

## 1. 什么已验证，什么只从代码推断

- **本次实测：**从 `f291c87` 上已有未提交修改的工作树导入实际注册器，构造真实 LangChain agent 图（仅构图，不运行）；检查全部 `StructuredTool`、原生中间件贡献、ToolNode 名称及本地 OpenAI 工具 schema 转换。`env -i`、内存 SQLite 和内存 checkpointer；模型对象不允许绑定或生成，浏览器只用对象占位。未启动服务、访问网络/真实浏览器/模型、加载用户配置或执行工具 handler。本次只新增本文。详情见[复现命令](#5-本次注册快照的复现)。
- **静态证据：**排队入口、浏览器桥/失效转移、审批/额度、参数与结果契约、异常分支及副作用来自当前源码；不能据此说每条真实调用走过这些分支，也没有验证实际 provider 是否保留、改写或拒绝 schema。
- **既有实验，不是本次实测：**[案例 A 卡](cases.md)给定只读任务和独立裁判；[模型卡](models.md#案例-b识别翼段与调参)给出教学翼预检。B 的[旧 Python 保存对照](results.md)与[专用保存故障回归](candidate-save-verification.md)不是同一契约；[真实模型试点](real-model-pilot.md)和[保存保护复测](workspace-save-guard.md)用的是**已有候选的交付子任务**，不是完整的自然语言改几何并另存。本文不把这些结果外推为 A 已跑、B 完整链已跑或工具可删除。

### 暴露与执行是两回事

| 口径 | Registry → ToolNode | 证据 / 含义 |
|---|---:|---|
| 未绑定 | 29 → 30 | 有遗留模型/工作区/候选工具，还有通用、任务工具。未绑定不等于「只读」或「无浏览器」：遗留 handlers 用全局 `state.hosts.host`（最近连接的 host），不是当前项目 tab 的证明。 |
| 已绑定、session 缺失或断开 | 50 → 51 | 注册依据是 `_browser_binding`，不是 socket 健康；快照模拟无 session。专用工具仍可被选，各 handler 再拒绝或尝试路由。 |
| 已绑定、模拟在线 | 50 → 51 | 目录、描述、参数及顺序与绑定离线一致；`default/always/never` 与模拟授权只改变中间件配置，不改变目录。 |

- [注册分支](../../agent/backend/app/agent3/tools_impl.py#L575-L640)从 22 个通用/遗留注册项中替换或去掉 10 个，再加 9 个 workspace、10 个 engineering、2 个 context、10 个 design；两边都加 7 个 task。**共享 19、仅未绑定 10、仅绑定 31，外加一个原生项**。`Registry.schema_for_model()` 会列 dotted 名且不含原生项，不是生产模型绑定入口；实际 `StructuredTool` 用 `exposed_name` 将 `.` 等字符换成 `_`。[转换与装配](../../agent/backend/app/agent3/langchain_engine.py#L160-L210)、[名称规则与执行](../../agent/backend/app/agent3/tools.py#L27-L99)。跨目录同名的 `model_inspect`、`workspace_read` 和 `analysis_submit` **合约不同**，不能用模型侧名字单独聚合 trace。
- **排队与重连：**[API 接收可选 `browser_session_id`](../../agent/backend/app/agent3/api.py#L218-L242)，[队列 worker](../../agent/backend/app/agent3/runs.py#L98-L107)进入 `resume_run` → `replay=True` → `bind_browser`，即使没有保存的 session。直接非 replay 且无 host 才走未绑定分支；[问题恢复](../../agent/backend/app/agent3/langchain_engine.py#L539-L571)强制绑定，[审批恢复](../../agent/backend/app/agent3/langchain_engine.py#L688-L715)按已保存 host 或 `workspace_` 前缀决定。注册快照验证分支，不等于量过线上分支占比。在专用 browser 路径，[绑定 session 失效后只有一个 live host 时可能重绑并更新保存的 host](../../agent/backend/app/agent3/langchain_engine.py#L216-L236)；前端对 scoped RPC 仍验 session、project、run ID 格式，[检查代码](../../web/frontend/src/agent/bridge.ts#L192-L215)。同项目另一唯一 tab 不能仅凭这些检查证明还是同一工作区/原页面。共享 `python.run`/`skill.run` 走 legacy `host()`：绑定时只找当前 `_browser_session`，RPC 本身**不走** scoped `__target` 检查；未绑定用[全局 host](../../agent/backend/app/compute/registry.py#L24-L60)。不要把“没有跨 tab fallback”当作当前树的保证。
- **别名实测：**仅绑定 Registry `_aliases` 有 `design_candidate_edit` → `design_component_edit`、`design_edit` → `design_component_edit`、`design_candidate_build` → `design_candidate_create`、`design_candidate_inspect_geometry` → `design_candidate_inspect`。[注册处](../../agent/backend/app/agent3/design_tools.py#L1211-L1217)；它们只在直接 `Registry.execute()` 时解析，不是四个额外 ToolNode 工具，模型提出这些名字不能靠此映射救回。初判**合并到 canonical 名，暂留内部兼容**，查实际 caller/unknown-tool 轨迹后再删或决定是否做集中归一；不要把别名另行加进模型目录。`task_id`/`run_id` 入参兼容、`XSec_2` group 归一、候选唯一标签回退、被忽略的 `artifact_ref`/`include` 字段是**字段兼容**而非工具别名。

### 过滤、开关与边界

| 机制 | 当前效果 / 初判 |
|---|---|
| 注册、发现、技能 | [运行上下文、组装和传给 LangChain 的完整列表](../../agent/backend/app/agent3/langchain_engine.py#L246-L351)，没有通用按工具 allowlist、A/B 案例或连线健康动态裁剪；`context_get`/`capability_find` 是模型可选工具，返回状态或最多 12 项 registry 匹配（最多 8 个词，任一命中），不含 `write_todos`、不反映已授予许可，按 `spec.host` 判可用性会误标依赖浏览器的 backend 工具。技能启用/撤销和 digest pin 影响提示与加载，不增删 tools；[manifest 白名单](../../agent/backend/app/agent3/skills.py#L46-L53)甚至含非暴露名 `shell.run`、`model.capture`。`skill_load` 对 canonical registry 做缺项提示，不是权限；`skill_run` 读已启用脚本并在页面执行，没逐项强制 manifest 的 `allowed-tools`。[运行上下文 pin](../../agent/backend/app/agent3/runtime.py#L83-L125)、[技能实现](../../agent/backend/app/agent3/tools_impl.py#L171-L245)、[启用/查找](../../agent/backend/app/agent3/skills.py#L240-L304)。**改契约**，不要把发现或技能声明当安全边界。 |
| 审批/授权 | 缺省 `read/model/artifact` 不拦、`write/execute/network` 拦；`approval=auto/once` 覆盖，`requires_approval=False` 不取消默认拦截（例如 `candidate_create`）。`Registry.execute` 自己不执行审批；真正拦截在 `HumanInTheLoopMiddleware`，线程/项目 grant 用 canonical 名跳过普通 HITL，`ask_user` 独立为 `respond`、只拦参数通过验证的调用，批准/回答不等于执行或提交。[策略](../../agent/backend/app/agent3/tools.py#L17-L24)、[HITL 组装](../../agent/backend/app/agent3/langchain_engine.py#L265-L303)、[grant 落库与范围](../../agent/backend/app/agent3/api.py#L339-L362)。**保留**隔离/批准；比较时固定授权，不将藏 schema 替代服务端权限。 |
| 重试 | provider `retry` 保存为 `default/never/always`；`never` 不装工具重试，`always` 只取注册 `read/model` 的模型侧名称（不含原生 `write_todos`，也不含写/执行），但不是“都无副作用”。**实测 `default` 过滤器仍是 `analysis.status`、`kb.search`，而图里名字是 `analysis_status`（仅未绑定）、`kb_search`，精确匹配下两者都不中**。另外 Registry 把大多数 handler 异常转成失败结果，LangChain tool retry 捕捉抛错、不重试普通失败 ToolMessage；设置不是实际重试计数。模型 retry 是另一层（连接/超时一次，provider client 还有自己的重试）。[provider 设置](../../agent/backend/app/agent3/api.py#L366-L411)、[装配](../../agent/backend/app/agent3/langchain_engine.py#L299-L344)、[Registry 捕获](../../agent/backend/app/agent3/tools.py#L83-L99)。**改契约**，区分 no-change/unknown 及真正的尝试次数；不补“写失败自动重试”。 |
| 预算、取消、超时 | `WEBVSP_AGENT_BATCH_MODEL_CALLS` / `WEBVSP_AGENT_BATCH_TOOL_CALLS` / `WEBVSP_AGENT_BATCH_PYTHON_CALLS` 默认各 500、按 batch；持久任务预算默认 model 500 / analysis 12，analysis 按逻辑调用留 receipt/去重，复用释放预算；另有 Registry run guard（Python 成功上限 2、`calculate` 30、候选创建 6/编辑 24 等，失败/不变另处理），最长 8 批。取消和 lease 有分发前检查；`ToolSpec.timeout_s` 默认 120 秒是元数据，不是统一硬截止：scoped browser 默认 45 秒，具体 API 覆盖 120/180/300；legacy host/Python 另传 30/60/300 或参数。部分非保存 scoped timeout 仍直接标 `no_change` 并建议重试，不证明已经派发的副作用不存在。[run guard](../../agent/backend/app/agent3/tools.py#L102-L234)、[预算](../../agent/backend/app/agent3/task_state.py#L35-L54)、[用量与回执中间件](../../agent/backend/app/agent3/task_middleware.py#L43-L138)、[batch](../../agent/backend/app/agent3/langchain_engine.py#L489-L537)、[浏览器超时](../../agent/backend/app/agent3/browser_target.py#L8-L80)。`design_candidate_apply_new_model`、preview 和 mkdir 等不在该长超时表中，不能从同系列名称推导时限。**改契约**：将 budget、拒绝、排队、执行、未知分别记录。 |
| 运行时保存保护、进度与模型上下文 | 显式保存的失败回执有路径且 `durability_status=effect_state=unknown` 才触发 `WorkspaceSaveGuard`，恢复时读同轮持久事件；`mismatch`、写前拒绝、候选自动归档失败不会触发。之后序列化分发的 `write/execute/artifact/network` 被挡，未执行的审批/提问 siblings 被解决，下次模型调用前通过 runtime notice 结束；先跑完的副作用不撤销，不是对 `read` 或原生工具的通用拒绝。`ProgressGuard` 可在无进展时替模型答复；`WEBVSP_CONTEXT_TOKENS` / `WEBVSP_CONTEXT_KEEP`（60000/12）控制摘要，可能改变模型所见证据。`WEBVSP_AGENT_REASONING_EFFORT`、provider model/base 与[前端 `VITE_WEBVSP_AGENT_SAME_ORIGIN`/连接设置](../../web/frontend/src/agent/api.ts#L3-L22)改变模型或连线，不替换注册表。`WEBVSP_EMBED_PROVIDER` / `WEBVSP_EMBED_BASE_URL` / `WEBVSP_EMBED_MODEL` 改 KB 检索后端，不隐藏 `kb_search`。[保存保护](../../agent/backend/app/agent3/workspace_save_guard.py#L22-L73)、[分发](../../agent/backend/app/agent3/langchain_engine.py#L160-L184)、[进度保护](../../agent/backend/app/agent3/progress_guard.py#L59-L82)、[embedding](../../agent/backend/app/agent3/embeddings.py#L93-L110)。**保留**故障分支并在研究中单独归因，不能把运行时答复算模型主动遵循。 |

## 2. 全量清单与初判

列中名称是**模型侧**；`←` 后为不同的 canonical 注册/事件名。`R/W/E/A` 分别是 Registry 标的 `read/write/execute/artifact`；`!` 为**无 grant 时**普通审批，`?` 为人类答题中断。`页` 为 `ToolSpec.host=page`；`后` 为 `backend`（不保证不依赖 browser）。**保留**是必要能力，**改契约**不等于删除，**合并**指先收敛名称/类型或迁移 legacy，不混并安全语义，**暂缓**指不纳入首轮任务路径或暂不更改。除原生项外，所有行来自注册实测；解释、风险、建议均为源码推断，不是实际调用结果。

### 两边共享（19）

来源：[通用注册](../../agent/backend/app/agent3/tools_impl.py#L491-L573)、[任务工具](../../agent/backend/app/agent3/task_tools.py#L206-L225)。

| 模型侧工具 | 标注 | 契约 / 初判 |
|---|---|---|
| `python_run` ← `python.run` | 后/E! | **暂缓（只作历史对照/逃生）**。code、可选 timeout；页面 Pyodide 可改实时模型/文件，受 `/work` 等边界约束但不是只读，返回嵌套 `data.ok/stdout/value`，外层 `ok=true` 不等于脚本成功，更不等于持久化。不要当 A/B 的专用工具等价替代。 |
| `kb_search` ← `kb.search` | 后/R | **保留**；query/limit → 段落与来源。检索可触发配置的 embedding 服务；不是模型实读，项目/共享资料与文本注入都应按数据处理，不给 A/B 自动送真实工程内容。 |
| `skill_list` ← `skill.list` | 后/R | **保留**；显示项目/参考技能及启用状态，不等于本轮 pin 可载入。简单读角度无需先调。 |
| `skill_load` ← `skill.load` | 后/R | **保留**；name/version 切分、digest pin、正文和缺失工具；不授予权限。 |
| `skill_run` ← `skill.run` | 后/E! | **改契约**；skill/script/args/timeout → 页面执行，只有一个脚本时可能替换错名，最后 stdout 行可解析为结果；固定脚本/digest、显式作用域/失败回执，和自由 Python 都不纳入首轮常规路径。 |
| `asset_list` ← `asset.list` | 后/R | **保留**；项目资产及版本，不是工作区文件、当前打开模型或 native 候选。 |
| `memory_propose` ← `memory.propose` | 后/W! | **保留**；写 DB 的 proposed 记忆，不等于已确认并注入后续模型；与 A/B 无关。 |
| `sizing_estimate` ← `sizing.estimate` | 后/R | **保留**；已有项目需求+显式输入/方法，返回带适用范围的初筛，并非几何、求解或验收。 |
| `performance_evaluate` ← `performance.evaluate` | 后/R | **改契约**；指定已完成扫描，检查快照、SI 参考面积/密度及流态匹配，否则只给所需 CL；`task_id` 与 `run_id` 收敛，显式绑定同一设计的 sizing/requirements。不是 A/B 读回。 |
| `candidate_create` ← `candidate.create` | 后/W! | **合并/迁移**到原生候选域（先断开 `cd_…` 与 native ID 的误导）。只存变更清单，不生成 `.vsp3`；绑定表仍暴露，实际默认需审批。 |
| `candidate_list` ← `candidate.list` | 后/R | **合并**列表语义或暂标 legacy，与 native 候选 ID/产物不能互换。 |
| `candidate_compare` ← `candidate.compare` | 后/R | **合并/迁移**；对遗留清单与调用者给的 `evidence` 比较，不是绑定作业的数值验收。 |
| `calculate` | 后/R | **保留**；表达式/变量 → 数值（含已赋值量），不推断单位，别用 Python 替代纯计算。 |
| `task_context` | 后/R | **保留**；读取持久 task/todos、版本、预算与证据 ID。不是 `context_get` 的连线状态。 |
| `task_update` | 后/W | **改契约**；只改任务/证据或 checkpoint，不改 todos。并发冲突可能在新版本重放字段补丁，回执应能看出 rebased 与原值；完成状态不等于 A/B 真值。 |
| `task_budget` | 后/W! | **保留**；task_id/reason 加至少一项额度，不能低于已消耗；审批 scope 必须与实际扣费分开。长任务工具，不是 A/B 修复按钮。 |
| `atmosphere` | 后/R | **保留**；显式 SI 输入与 ISA 适用范围；无求解/无几何副作用。 |
| `tail_sizing` | 后/R | **保留**；尾容积/面积/尾臂等，单位须一致，警告不代表工程验收。 |
| `ask_user` | 后/R? | **保留**；WebVSP 注册（不是 native 自带）。2–3 个唯一选项，兼容自定义/可选跳过，经 HITL 挂起，handler 直跑会报 `ASK_USER_INTERRUPT_REQUIRED`。只在不可从证据取得的真正歧义处询问；跳过不当作授权。 |

### 仅未绑定（10 个 legacy canonical 项）

来源：[legacy handlers / 注册替换](../../agent/backend/app/agent3/tools_impl.py#L64-L151)、[候选](../../agent/backend/app/agent3/tools_impl.py#L433-L489)、[注册端](../../agent/backend/app/agent3/tools_impl.py#L491-L586)。

| 模型侧工具 | 标注 | 契约 / 初判 |
|---|---|---|
| `model_inspect` ← `model.inspect` | 后/R | **合并**到 scoped 版；全局 host 的 id/name/type 清单，没有可供 scoped 读的 `model_ref` 或可靠同项目 tab 证明。 |
| `model_read_params` ← `model.read_params` | 后/R | **合并**到 scoped geometry read；`geom/name` 子串、重名时报错，遗留 bridge 只列固定常用参数（包括带索引的 Sweep），缺明确 surface/section/参数 ID 和单位。 |
| `analysis_submit` ← `analysis.submit` | 后/E! | **合并/迁移**；平铺 alpha 参数，返回 `task_id`，遗留 runner 不等于冻结的孤立扫掠，一轮成功上限 1。与同名 scoped 版不可互换。 |
| `analysis_status` ← `analysis.status` | 后/R | **合并**进 `analysis_get_run` 的薄状态视图；用 task_id 读状态和精确关联的 sweep 摘要，但 task 查询本身未校验 project，不能用「取不到当前项目产物」代替任务隔离。 |
| `workspace_read` ← `workspace.read` | 后/R | **合并**到 scoped 版；要绝对 `/work/` 路径，读文本前 4,000 字符，无分页、文件版本或持久证明。与同名 scoped 版方向相反。 |
| `workspace_write` ← `workspace.write` | 后/W! | **暂缓/迁移**；legacy 通用文本写，无路径版本/提交读回，静态检查还看到参数不符：后端发 `data`，前端 `write_work_file` 读取 `base64`。不要当 B 保存后备。[后端](../../agent/backend/app/agent3/tools_impl.py#L134-L142)、[前端](../../web/frontend/src/agent/bridge.ts#L120-L123)。 |
| `verifier_run` ← `verifier.run` | 后/R | **改契约再合并**成显式证据校验/独立写回；会 `verifier.save` 持久化但标签为 R，不是严格纯读，也不走写锁。项目总体 ready 不代表指定路径或几何通过。 |
| `report_build` ← `report.build` | 后/A | **合并报告数据层，保留格式差异**；项目全量收集，写 HTML 和可选 PDF；不同于 scoped 指定证据 HTML，另有 [HTTP 直接调用](../../agent/backend/app/agent3/api.py#L526-L539)不属于模型目录。 |
| `geometry_build` ← `geometry.build` | 后/E! | **暂缓/迁移**；后台任务按项目概念构建，非 scoped 冻结候选、不许用于只改一个外段。 |
| `candidate_promote` ← `candidate.promote` | 后/W! | **暂缓/迁移**；遗留全局 host 逐项写 live/readback、尝试回滚，不是事务；`get(candidate_id)` 未显式以 project 查询，回滚 originals 仅按 key 记录。保持审批，不用它做 B 另存。[查询](../../agent/backend/app/agent3/candidates.py#L82-L93)。 |

### 仅绑定（31）

| 模型侧工具 | 标注 | 契约 / 初判 |
|---|---|---|
| `workspace_save_candidate` | 页/W | **保留，B 关键边界**。项目内 native candidate_ref、工作区相对路径、`overwrite=false` 默认；创建父目录，写后单独读目标 IndexedDB 字节，比 `expected_sha256`/`durable_sha256`，同时校验路径、长度和版本。`verified` 不是语义正确或以后永远不变。**小改契约**：`.vsp3` 目前只是说明（`SaveCandidate.path` 非扩展校验），覆盖无 expected-file-version；B 指定副本不得默认覆盖原件。 |
| `workspace_mkdir` | 页/W | **改契约**；描述“父目录须存在”，实际逐段创建/持久化，后段失败可能已建父目录，不能笼统报 `no_change`。B 保存已可创建父目录，不需先调。 |
| `workspace_list` | 页/R | **保留**；相对目录、过滤、递归、版本和 cursor。列到路径只证明当时活页视图，不能当写后验收。 |
| `workspace_read` | 页/R | **保留**；相对文件路径，有界 UTF-8/line range、live `file_version`，对二进制或超限不适用；同页读不能担保 reload/durable，不能替代保存回执。 |
| `workspace_plan_change` | 页/R | **保留并说明副作用**；登记有期限的可逆 trash plan（内存），不是无状态读，也不删文件；明确 scope/exclusions 和 revision。 |
| `workspace_apply_change` | 页/W | **保留可逆性，改审批/副作用契约**；plan_id 同 run/owner、revision、持久回执。可大范围移至 trash 并更新当前模型文件关联；默认 auto，不得用于 A/B 目标达成。 |
| `workspace_restore` | 页/W | **保留**；receipt_id 恢复批次，项目/工作区约束，路径冲突保留版本；是写，不是回执查询。 |
| `workspace_write_text` | 页/W! | **保留**；文本 create/带 live file_version 的 overwrite，和 `.vsp3` 的字节/耐久核验不同；持久化出错仍可能留下内存改动，不是保存回退。 |
| `operation_get_receipt` | 页/R | **保留**；原 plan/receipt ID 检查 trash/restore 的提交；显式候选保存目前只有工具回执，没有同类 operation_ref，不能拿该工具证明 B 的目标文件耐久。 |
| `model_open` | 页/W! | **保留，排除 A/B 常规路径**；载入相对 `.vsp3`、替换实时模型可能丢未保存编辑。独立重开应是裁判动作，不要为核验而让 Agent 原地替换用户模型。 |
| `model_inspect` | 页/R | **保留，A/B 定位起点**；按 ID、准确名称（不区分大小写）、类型/选择过滤，分页，回 `model_ref`、父子、ID 和 engine context。`model_ref` 是实例（project/session/epoch），不是 revision 或内容 hash。 |
| `geometry_inspect` | 页/R | **改契约，A/B 核心读**；需 `model_ref,geometry_id,include`，可 `section_id,parameter_names`；当前站列表是 native 顺序 ID，结果缺稳定的明确站类型/序号及按参数定义的单位。`constraints` 返回缺失，不把 active/limits 当驱动约束。 |
| `analysis_submit` | 页/E | **保留隔离**；`model_ref,kind=alpha_sweep,conditions`，冻结 digest＋求解器版本并复用，返回 `run_id`，不是求解结果；非实时修改但会耗计算、建任务；同名 legacy schema 不互换。 |
| `analysis_get_run` | 后/R | **保留**；显式 run_id、可 wait≤20 秒、include/cursor，case/references/quality/来源及产物；区分已排队、完成、收敛、可报告、任务归属。第一轮不用它验证 B 编辑。 |
| `analysis_list` | 后/R | **改契约**；可按当前 model_ref 冻结 hash＋solver build 查复用（这会碰 browser），`required_metric=pitch_slope` 要 model_ref；列表摘要不是指定结果，保留相对 `get` 的发现职责。 |
| `analysis_cancel` | 后/E! | **保留**；对项目内明确 run_id 请求取消，queued/`cancellation_requested` 不等于 solver 停止；读终态，不用重复 cancel 探测。 |
| `evidence_verify` | 后/R | **改契约**；对指定 geometry 或 sweep 做显式 checks。几何分支需浏览器，只有 `unit=native` 能 pass/fail，否则 insufficient；`ok=true` 不是所有 checks pass，且不能查冻结候选/持久目标语义。和读取共用参数证据，不把它当独立裁判。 |
| `artifact_build_report` | 后/A | **保留**；明确完成扫掠的证据引用和 HTML 格式，写报告 artifact；不是重新求解，报告存在不能提升证据等级。 |
| `artifact_get` | 后/R | **保留**；项目 artifact ID、有限字符范围，部分类型仅元数据；不是 `/work` 读取，也不是 `.vsp3` 内容证明。 |
| `context_get` | 后/R | **合并发现层**或保留精简状态；连接状态、可逆 cleanup、冻结提交布尔不证明现时可调或授权。简单任务不必先调。 |
| `capability_find` | 后/R | **改契约**；应该区分注册、模型暴露、能否在当前 scope 执行、已授权、原生工具，不能以当前粗略 `host` 元数据引导反复发现；可与 context 共用来源。 |
| `design_snapshot` | 页/A | **保留，B 基线**；利用 `model_ref` 和捕获时的 session/revision 存原生 base_ref/SHA；没有改 live，但写后端快照。非编辑案例 A 不应为“读”无条件创建产物。 |
| `design_new_base` | 页/A | **保留**；从真正空白隔离模型出发、写 base artifact；不是当前模型副本，B 不用。 |
| `design_candidate_create` | 页/A | **保留，B 构建；改读回/归档契约**。base_ref+有序 typed ops → candidate/hash/readback；候选在隔离引擎，可能自动归档到 `candidates/...`，不是用户指定路径。回执分别记录请求、有效值、驱动重算/最终漂移和已归档/未知。 |
| `design_component_edit` | 页/A | **合并操作语法，保留 lineage**。从已存在候选产生新版本或 no-change；复用相同底层构建；描述/JSON Schema/操作集边界应一致（schema 的 `Operation` union 大于说明，有 station 子集，需收敛），同样可能自动归档。B 从 base 建一次即可，不默认 create 后还 edit。 |
| `design_candidate_list` | 后/R | **保留**；有界项目 native 候选清单、digest/ID，无隐含工程评分；不能和 `candidate_list` 的 `cd_…` 混用。 |
| `design_candidate_compare` | 后/R | **保留，改依赖和匹配契约**；比较两份 native 候选要读取浏览器几何，现有几何汇总以名称作键，同名可能合并/覆盖；有明确 `run_a/run_b` 时才比较等迎角或等 CL 的可比气动。不按最新作业猜，也不是单目标候选交付必经步骤。[比较实现](../../agent/backend/app/agent3/design_tools.py#L912-L938)。 |
| `design_candidate_inspect` | 页/R | **改契约并共享 live 的读证据类型**；冻结 hash 绑定；先候选树再带 geometry_id/section 或 batch IDs，支持精确名字、substring、分页；参数查询不带 ID 会拒绝，compat `include/artifact_ref` 不决定读什么。显示单位是 native；inspect 不证明某路径已保存。 |
| `design_candidate_analyze` | 页/E | **保留隔离，首轮暂缓**；explicit candidate_ref/conditions，可选 native settings，精确绑定快照、求解器、工况和任务；不把求解当几何编辑验证。 |
| `design_candidate_preview` | 页/R | **保留用户请求的预览，改 UI 副作用语义**；开/改预览 UI，虽不动 live 几何却非纯观察；保存已知候选不应默认先开。 |
| `design_candidate_apply` | 页/W! | **保留且排除 B**；审批后覆盖 live（未保存），捕获基线要验证旧身份/修订/内容；空白基线走内部 `candidate_apply_new_model` 替换 live；不是另存。 |

来源：[workspace 注册](../../agent/backend/app/agent3/workspace_tools.py#L142-L201)、[保存和桥](../../web/frontend/src/agent/workspaceBridge.ts#L39-L203)、[trash/restore 幂等与作用域](../../web/frontend/src/api/workspaceChanges.ts#L280-L409)、[engineering 注册](../../agent/backend/app/agent3/engineering_tools.py#L871-L913)、[design 注册](../../agent/backend/app/agent3/design_tools.py#L1180-L1235)、[候选归档与落库](../../agent/backend/app/agent3/design_tools.py#L699-L723)、[冻结分析复用](../../agent/backend/app/agent3/isolated_jobs.py#L20-L55)。

### 原生（两边各 1）与非目录接口

- `write_todos`（**保留**）由 LangChain `TodoListMiddleware` 注入；`todos:[{content,status}]`，status 为 `pending/in_progress/completed`。整表替换/每模型回复最多接受一份，不是追加，也不验证完成真值；agent 把更新持久化为工程计划及事件。[图装配](../../agent/backend/app/agent3/langchain_engine.py#L299-L351)、[计划及事件映射](../../agent/backend/app/agent3/langchain_engine.py#L579-L646)。它不走 WebVSP Registry 审批/副作用锁，简单 A 无需它，B 也不强制把短链包装为长规划。
- 其余 runtime middleware 不贡献模型工具；`ask_user` 已计在共享 19。`engineering_design_candidate_apply_new_model`、`agent_workspace_write_bytes`、`engineering_analysis_*`、`set_geom_parm`、通用 WASM/Pyodide API、HTTP 的上传/资源/任务入口，以及旧的非 Agent 3 [工具注册器](../../agent/backend/app/tools/registry.py)，都不是额外的模型工具。它们能在既有工具内产生副作用；不能用“没暴露该名字”断言下层动作不会发生。

## 3. A／B：先补判据，再决定是否合并工具

**A · 只读外翼段后掠角。** 定位 `model_inspect` 的 `Wing`（保留稳定 ID、父子、实例、engine revision），再用 `geometry_inspect` 的 `sections` 得到 surface 和站 ID，以准确 `section_id` 读取 `Sweep` 与 `Sweep_Location`；`XSec_0` 是根站，外段 `XSec_2` 与 `Sec_Sweep` 不能混用。**仅依据 `Sweep=15` 泛称前缘或度不够**：前缘需位置为 0；角度单位需可信原生字段定义或本例已冻结的字典，`geometry_inspect` 现在明确 `unit=null`。前端 live bridge 现返回有序 station ID 字符串（后端接受更丰富对象不代表实际已经发），按名称的是有界逐项扫描，提早找到足够数目就停、并可能截断；缺值/歧义时不得猜“字段不存在”。建议用一致的 `{geometry_id,parent_id, surface_index,section_id,section_index,station_kind, parameter_ref,name,group, value,unit,unit_source}` 加 `engine_revision`/`completeness`，提供 exact target 的有界查询，不补全局猜测。**先用 trace 分开**未选到站、误选 `Sec_Sweep`、读回缺失/超限、单位缺证据和读对后答错。方法源：[案例词义和预检](models.md#案例-b识别翼段与调参)、[实时读取契约](../../agent/backend/app/agent3/engineering_tools.py#L402-L477)、[前端扫描](../../web/frontend/src/agent/engineeringBridge.ts#L20-L64)、[原生 XSec 枚举和参数元数据](../../web/wasm/engine/engine.cpp#L1505-L1599)、[OpenVSP 主/次后掠字段定义](../../src/geom_core/WingGeom.cpp#L638-L648)与[以度转弧度的实现](../../src/geom_core/WingGeom.cpp#L837-L855)。

**B · 只把同一外段 15° 改到 25°，另存 `wing-copy.vsp3`、原件不动。** 目标发现如 A；`design_snapshot(model_ref)` 冻结，`design_candidate_create` 显式传 Wing ID、surface 0 / section 2 和唯一精确 `Sweep`，用冻结输入、输出 hash 和请求/有效/最终读回确认是哪一版。尤其不能假定显式索引必按字面执行：`SetParameter.section` 的文案说站 0 不重定向，但前端对部分 `WING` panel 字段（包括 `Sweep`）把 0 重定向至 1，并标 `ghost_panel_redirect`；以解析后的站为准，明确指定外段 2。[schema](../../agent/backend/app/agent3/design_tools.py#L95-L127)、[实际索引解析](../../web/frontend/src/agent/isolatedSweep.ts#L1082-L1131)。不要仅信写入瞬间的 readback（驱动、后续 op 可能改变值）；只有读回不够或用户要求再查时才 `design_candidate_inspect`。`workspace_save_candidate` 使用 exact ID（不像部分 design handlers 接受唯一标签），相对目标、默认不覆盖；只读取其对应路径的 `verified` 和一致的摘要。**候选构建/自动归档、另处路径、预览、同页 `workspace_read`、全局 revision、`run=done` 都不是交付证明。** 独立裁判以新 WASM 会话重开本路径并核对原件输入 SHA、目标摘要、内段 5°、外段 25° 和冻结的不变量；原件活页是否被误改另核对 live epoch/revision 和对应目标状态，不能只验原始文件。`unknown` 不等于未保存，`mismatch` 只断言目标路径缺失或摘要不符；两者均不盲重试，不换路径/改 `overwrite`、不转 Python。当前 guard 只强制处理其中一种 unknown 条件，不以提示词当作执行授权/运行时保护。自动归档是真实额外写，应对 B 单列；若研究定义严格「只写请求目标」，需把它显式变成可选择的产品契约，而不能把 side effect 从评分里抹掉。[创建/readback 与漂移](../../agent/backend/app/agent3/design_tools.py#L842-L900)、[保存 schema/回执](../../agent/backend/app/agent3/workspace_tools.py#L68-L139)、[前端持久化读回](../../web/frontend/src/agent/workspaceBridge.ts#L147-L193)。

**初轮研究决策。** 若做新旧方案对照，不要把“案例 A/B”与实验分组混名；可在两个案例内各设「当前契约」/「候选契约」配对，固定同一模型/版本、输入、提示、审批/预算、tab 和冻结模型，先隔离变更（工具契约与运行时拦截不要一起改后归因为其中之一）。基线至少区分真实模型选择、固定脚本选择和 runtime notice；报告走到所测读/写工具的分母、故障实际触发分母、正确完成、未知及夸称、非目标副作用、重复/修复及额外时间，保留未触发样本而不算通过。P0 不降低真实执行审批，先补 A 精确读与 B 可重放的证明；P1 统一 live/frozen 参数**证据形状**、区分不同 ID/作用域、校准目录与重试；P2 才依 trace 决定收敛 legacy 候选/分析/报告入口。未观测到某工具不能证明无用，尤其是取消、恢复和其他案例。

## 4. 哪些问题只能靠 trace，哪些仍要独立真值

| 要回答的问题 | 已经能静态/由快照判定 | 首轮需要的运行证据；若缺失如何降级 |
|---|---|---|
| 模型见到了什么，后来选了什么？ | 本地构图的目录、已知相同暴露名跨 profile 的差异；`capability_find` 不是实际目录。 | 每次模型请求记录 `toolset/schema digest`、绑定状态、可用性/授权策略版本、所选名字与有效入参；provider 接受/拒绝、提示裁剪或摘要后的可见数据要从边界核对。只看 tool_call 不能证明模型收到了某未选择工具。 |
| A 是选错、读错、内容截断还是最终转述错？ | 目标参数和站的语义；输入校验与扫描上限；返回可能截断。 | 连起 `run_id → call_id → resolved target/parameter_ref → engine_revision + read value + unit_source + complete → 模型可见摘要 → assistant_message`，与独立的同目标 15° 和原件 SHA 对照；缺稳定身份或模型可见性只能判证据不足，不能指认模型无视了值。 |
| B 到底执行了哪一步，有没有重复写或改错版？ | 两条图上调用可用，guard 条件、候选自动归档、实时 apply 和另存是不同能力。 | 记录候选 lineage/hash、source/target session 与 workspace（匿名化）、请求/实际路径、审批/分发/attempt/子操作 ID、回执出于内存或 durable、写前/读回版本，明确自动归档与用户目标，关联原始模型和终答。订单/授权记录不等于 handler 写入；一次模型 call 可以被拦、复用或包含多个下层操作。 |
| 实际是否保存正确，能否归因为丢失、重定向或旧版本？ | 结构化 `verified/mismatch/unknown` 的证明范围；`verified` 只在核验时绑定当前目的地和字节。 | 已有回执可作当时运行证据，再用独立关闭/重载打开及原件/副本检查给真值。没有目标/持久摘要只可判未知；`DURABLE_FILE_MISSING` 没有实际提交路径/关联 commit 时不能分丢失与重定向；正确保存也不说明此前没有重复写或已确认成功。 |
| 哪些重复真可删/合并？检测失败来自哪层？ | 静态只能识别候选重叠、冗余别名和明显 bug；不能量调用流或顺序/成本。 | 用最小 spans 区分新模型 call、同一 call 的重试、解析拒绝、HITL/租约/额度停、handler dispatch、WASM/IndexedDB 阶段、复用、最终答复来源。比较有效利用率、参数错误修复次数、时长与副作用；观测不到的阶段不补写成已发生。 |

**已有轨迹能用什么：**[事件记录](../../agent/backend/app/agent3/langchain_engine.py#L579-L665)用 run/seq 和模型 `call_id` 对齐 `tool_call`/`tool_result`，会用 artifact 的完整 `data` 替代解析结果；工具发送模型的 content 则可能缩成 `data_preview/truncated`（16,000 字符阈值），所以**事件里有 → 不等于模型见到**。问答/审批以 interrupt/question/approval ID 表达，当前批准事件并不直接是原始 tool `call_id` 的可证映射；内部 `ToolCall` ID 与 LangChain message ID 也不应混作一个。run `done` 可能出于保护终止；故排障最少要配齐顺序、作用域、`effect_state` 和真实回执来源。沿用[原生 SSE/快照对照](README.md#测试对象)核对漏读，不隐藏未知态。新增采样时优先收最小结构字段、hash、区间与分类，不复制原文件、完整 Python/stdout、技能正文、密钥、用户私有正文或大量参数目录；不给每个 WASM 参数读取都打 span。模型未知后的声明由用户可见响应评估，不采集私有推理。

## 5. 本次注册快照的复现

从仓库根运行；没有写临时脚本或用户数据。`CandidateStore` 构造会 `CREATE TABLE IF NOT EXISTS`（[源码](../../agent/backend/app/agent3/candidates.py#L62-L68)），因此不能把 `build_registry` 指向用户 AgentStore；此处 `_connect` 只连 `:memory:`。记录 `pwd`、`git rev-parse --short HEAD`、`git status --short` 的工作树基线，非干净 `HEAD` 复现要用同一源码状态。依赖实测 LangChain 1.5.2 / langchain-core 1.8.4 / LangGraph 1.2.24 / Pydantic 2.14.4。

```sh
env -i PATH=/usr/bin:/bin PYTHONPATH=agent/backend LANGSMITH_TRACING=false agent/backend/.venv/bin/python -B - <<'PY'
from contextlib import closing
from hashlib import sha256
from importlib.metadata import version
import json, sqlite3
from types import SimpleNamespace as NS
from unittest.mock import patch
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.utils.function_calling import convert_to_openai_tool
from langgraph.checkpoint.memory import InMemorySaver
from app.agent3 import langchain_engine as engine

class NeverInvoke(BaseChatModel):
    @property
    def _llm_type(self): return 'registration-only'
    def _generate(self, *args, **kwargs): raise AssertionError('no model calls')
    def bind_tools(self, *args, **kwargs): raise AssertionError('no model binding')

for name in ('langchain', 'langchain-core', 'langgraph', 'pydantic'):
    print(name, version(name))
all_names = {}
with closing(sqlite3.connect(':memory:')) as db:
    for bound, online, retry, grant in [
            (False, False, 'default', False), (True, False, 'default', False),
            (True, True, 'default', False), (True, True, 'never', True),
            (True, True, 'always', False)]:
        def describe(*args, **kwargs):
            captured.update(kwargs)
            return real_create(*args, **kwargs)
        real_create, captured = engine.create_agent, {}
        fake_store = NS(_connect=lambda: db,
                        granted_tools=lambda *_: {'workspace_write_text', 'python.run'} if grant else set(),
                        run_host=lambda *_: 'test-session' if online else None)
        state = NS(a3retry=retry, a3checkpointer=InMemorySaver(),
                   hosts=NS(session=lambda *_: object() if online else None))
        runtime = engine.LangChainRuntime(state, fake_store)
        thread = NS(id='audit-thread', project_id='audit-project')
        if bound:
            runtime.bind_browser(thread, 'audit-run')
        with patch.object(engine, 'create_agent', describe), patch.object(engine, '_to_langchain_model', return_value=NeverInvoke()):
            graph, _ = runtime._agent(thread, thread.project_id)
        specs = runtime.registry.specs()
        names = [tool.name for tool in captured['tools']]
        native = [tool for mw in captured['middleware'] for tool in getattr(mw, 'tools', ())]
        provider = [convert_to_openai_tool(tool) for tool in native + captured['tools']]
        node = graph.nodes['tools'].bound
        node_names = list(node.tools_by_name)
        assert node_names == [row['function']['name'] for row in provider]
        assert [tool.name for tool in native] == ['write_todos'] and len(set(node_names)) == len(specs) + 1
        assert not set(runtime.registry._aliases) & set(node_names)
        fingerprint = sha256(json.dumps(provider, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
        assert all_names.setdefault(bound, fingerprint) == fingerprint
        mw = {m.name: m for m in captured['middleware']}
        hitl = next(m for m in mw.values() if type(m).__name__ == 'HumanInTheLoopMiddleware')
        retry_mw = next((m for m in mw.values() if type(m).__name__ == 'ToolRetryMiddleware'), None)
        print(f'bound={bound} online={online} retry={retry} grant={grant} registry={len(specs)} graph={len(node_names)} sha256={fingerprint}')
        print(' approved-needed:', ','.join(hitl.interrupt_on))
        print(' retry-names:', retry_mw._tool_filter if retry_mw else None)
        if not online:
            print(' aliases:', runtime.registry._aliases)
            for spec, name in zip(specs, names):
                print(spec.name, name, spec.host, spec.effect, spec.approval, spec.cost, spec.max_per_run, spec.timeout_s,
                      'required=' + ','.join(spec.parameters.get('required', [])), sep=' | ')
            print(' middleware:', ','.join(mw))
            print(' native params:', json.dumps(provider[0]['function']['parameters'], sort_keys=True))
PY
```

全部断言通过：本地已转换、带顺序的 schema SHA-256，未绑定 `bb2e2c9d8a6915254eec0e205767f3bf9794ad6ee77a197c8f68bc5851c80c73`，其余四个绑定条件均 `2a81e4c73a204f65620853674535df48c252e9da058f5c3e697e77f74c36dd10`。无 grant 两边的 HITL 表均为 9 个普通审批加 `ask_user`；模拟 grant 后只从表中去掉已授予的两个普通审批，schema 不变；模拟 `never` 无 ToolRetry，`always` 的绑定读取过滤器有 29 项。该摘要是重跑指纹，不是生产网络抓包、权限执行测试或 A/B 正确率。

### 第二轮已落地的契约修正（2026-11-28）

- **技能 `allowed-tools` 集合**：删掉从未注册的 `model.capture`、`shell.run`，补齐实际注册的工程／设计／工作区名；新增测试从真实 Registry 校验每个声明名确实存在，避免技能把模型引向不存在的工具。
- **`skill_run` 脚本选择**：只省略脚本名时才允许选唯一脚本；显式写错的名字不再被“唯一脚本”静默替换，改为报错并列出可用脚本。
- **遗留候选与原生候选**：`candidate.create/list/compare/promote` 的描述明确标注 legacy、不构建或保存 `.vsp3`，并指向对应的 `design_candidate_*`；新增契约测试锁定“遗留构建不接受 `base_ref`”。
- **`capability_find`**：不再把后端工具一律标成可用；改为返回 `host`、`requires_page`，且只对 page 工具给出本次连接的 `available`，描述说明后端工具也可能依赖页面。
