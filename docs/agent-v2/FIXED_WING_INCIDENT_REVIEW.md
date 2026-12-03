# 常规固定翼任务故障评审

2026-12-03 · 代码基线 `3d08806c` · [Phase 执行蓝图](FIXED_WING_EXECUTION_PLAN.md)

上一轮 WP-1 至 WP-6 覆盖了主要失效环节，但原方案有事实错误和会破坏现有行为的改法。本页给出复核结果，实施以配套蓝图为准。现有平台治理、工具契约和验收历史见 [平台重构记录](PLATFORM_REBUILD.md)。

## 已核实的故障链

| 环节 | 事件与代码证据 | 实施结论 |
| --- | --- | --- |
| 专用工程工具 | 事故线程 seq 41 拒绝 `flight_mechanics(priors, aircraft_class=…)`。本地复现显示发布 Schema 接受该组合，私有 `priors` 模型拒绝。发布 Schema 也接受缺必填字段的 `mission`，且隐藏了若干关键嵌套定义。当前先验目录没有机型筛选语义。 | 以现有动作模型生成发布合同，恢复常用任务和约束字段。按动作指出合法字段。保留目录已有语义，完整验证通过后再进入审批、预算与派发。 [model_tools.py](../../agent/backend/app/agent3/model_tools.py) · [concept_tools.py](../../agent/backend/app/agent3/concept_tools.py) |
| 声明式建模 | seq 147、150、161 提交的三批 `set_mass_props` 各有四个操作，十二个操作均已包含 `properties`。归一化器在判断是否为 `add_geometry` 之前取出并删除 `properties`，因此 seq 148、151、162 的 `Field required` 可由合法输入直接复现。发布 Schema 还接受真的缺少必填项的操作。 | 先修归一化，再补齐分支合同。创建和编辑都支持同批次先声明后引用。未声明、前向和跨批作用域的引用须在派发前反馈，已有原生 ID 与唯一名称语义照常适用。 [request_schemas.py](../../agent/backend/app/agent3/design/request_schemas.py) · [operation_schemas.py](../../agent/backend/app/agent3/design/operation_schemas.py) |
| 数值回执 | seq 51–71 的六次成功计算已产生 23 或 28 个 `assigned`，摘要只显示最后一个标量，数据先回显公式和输入。重复读取中间量后，seq 75 碰到 40 条数值语句的上限。事故中的 `0.284 kg` 来自自由形式的航程脚本，脚本未按螺旋桨的轴功率与 BSFC 建模。 | 在模型可见回执中优先呈现具名输出，保留审计输入。限制仍按真实语句计数，并给出修复信息。该次燃油结果无需校准或沿用。任务闭合调用现有 SI 任务工具并声明动力、耗油率和储备假设。 [task_tools.py](../../agent/backend/app/agent3/task_tools.py) · [calculator.py](../../agent/backend/app/agent3/calculator.py) · [mission.py](../../agent/backend/app/engineering/mission.py) |
| 参数截断与历史 | seq 76、84、87、91、95 各产生 8,192 个输出 token，审计的完成原因均为 `length`，每次均有一个无效调用。五轮合计 40,960 个输出 token、约 229 秒，输入从 20,742 增至 54,360 token。锁定版本的 LangChain 会补合成工具回执，OpenAI 适配器仍会重新序列化 `invalid_tool_calls`。进度守卫无法识别该纯文本回执。 | 有界化模型响应、续跑请求与摘要输入中的无效调用，并用结构化诊断计入停滞。事故能证明反复注入和截断同时存在。温度、摘要触发点和预计节省的延迟需要隔离评测。 [langchain_engine.py](../../agent/backend/app/agent3/langchain_engine.py) · [progress_guard.py](../../agent/backend/app/agent3/progress_guard.py) |
| 求解前置与错误传播 | seq 204–274 的 12 个调用使用同一候选、同一迎角网格和 `ThinGeomSet=3`。第一次显式传 `GeomSet=-1`，后 11 次省略。已对归档快照做 SHA-256 校验，Wing、Fuselage、HTail、VTail 的 `Set_List` 均未加入索引 3。12 条失败回执均暴露 `ErrnoError 44`。当前代码在几何准备后直接读 `.vspgeom`。 | 空集在冻结模型上原生读回并尽早报告。缺失输出按求解阶段定位并传播结构化诊断。省略厚面集时须区分薄面调用意图、已保存配置和显式混合面。 [solver.ts](../../web/frontend/src/agent/isolated/solver.ts) · [analysis_tool.py](../../agent/backend/app/agent3/design/analysis_tool.py) |
| 失败抑制与用量 | 这四个隔离工具目前均为 `cheap`，但只改成本也拦不住走异常路径的普通工具。注册层的异常计数仅覆盖构建，任务层先预留用量，失败结算只在收到可信信息时调整求解次数。这次 `analysis_used` 从 0 到 12，`solver_used` 增至 72。这是账本消耗，实际启动次数仍需进程证据。seq 276–279 请求把分析上限提到 20 并停在等待审批。 | 在任务预留和实际派发之前拦截确定性重复失败，同时保留分析成功缓存。并发、重放以及未知效果走现有用量和幂等链路。配置错误产生修复回执，真实额度不足仍走现有审批。 [tools.py](../../agent/backend/app/agent3/tools.py) · [task_middleware.py](../../agent/backend/app/agent3/task_middleware.py) |
| Python 沙箱 | 两个历史线程都记录了 Worker CSP 探测失败。上一轮采集到了 Edge 路径对探针返回 404，以及本机直连 Worker 响应带 CSP 的证据。当前静态发布的 Service Worker 会给 Worker 补发 CSP，`crossOriginIsolated` 可能由该 Service Worker 提供。 | 缺少可验证的 Worker 策略时拒绝运行并返回结构化诊断。缓存、代理、旧 Service Worker 和浏览器差异都是待验证条件。保留 Docker 与 GitHub Pages 的跨源隔离和沙箱能力。 [sandbox.worker.ts](../../web/frontend/src/agent/isolated/sandbox.worker.ts) · [coi-sw.js](../../web/frontend/public/coi-sw.js) · [nginx.conf](../../deploy/docker/nginx.conf) |
| DSML 兼容 | 当前顺序会先把工具转换为 OpenAI 字典，再由 DSML 中间件取名字。通过同一条 DSML 消息实测，工具对象可恢复一次调用，字典形式恢复零次。事故事件未证明这条兼容缺陷触发了本次参数截断。 | 修正当前请求已公布工具名的识别，运行实际中间件顺序的回归，并验证恢复后的请求仍经过正常校验和审批。 [text_tool_calls.py](../../agent/backend/app/agent3/text_tool_calls.py) · [model_tools.py](../../agent/backend/app/agent3/model_tools.py) |

## 对原方案的取舍

| 原工作包 | 评审决策 |
| --- | --- |
| WP-1 工具合同 | 保留 15 个顶层工具和现有名称。当前合同实测 27,899 B，既有门槛为 28,000 B。优先共享引用和清理冗余描述，再在真实 provider 请求上验证动作分支。公开结构规则可检查一致性，项目归属、引用先后和物理条件仍由语义校验负责。冻结读回已支持一部分别名，按实际项目范围扩展。省略 `task_id` 只讨论普通更新，并复用当前活动任务和版本校验。 |
| WP-2 输出与解码 | 优先修好回执和无效历史。按实际 provider 支持的参数设置输出上限。早停先在受控流中验证可识别的重复模式、连接关闭和误报，再决定是否启用。默认温度保持现状，固定 4,096 token、自动升温和亚秒止损都缺少当前证据。 |
| WP-3 熔断与预算 | 采用独立于成功缓存的失败策略。经验证的前置失败释放分析与求解预留，实际执行过的份额和未知效果按原账本规则结算。使用真实求解启动次数，覆盖同批并发、恢复及批准仍待处理的情况。 |
| WP-4 VSPAERO | 以有效的厚薄面组合和原生成员为输入。空集、越界、两组重复成员、未生成几何是不同诊断。厚体出现在薄面集时给诊断和建模建议，并以原生支持的行为为准。先锁定省略字段和快照默认值的语义，再决定具体默认规则。 |
| WP-5 沙箱 | 移除用 JS API 替换作为安全降级的方案，以及按 `crossOriginIsolated` 自动注销注册的方案。基于受控测试区分策略拒绝和网络失败。Nginx 的空值映射、缓存策略、代理转发和 SW 生命周期只有在复现相关场景后才进入修复范围。 |
| WP-6 验收 | 同时覆盖确定性事故回放、现有 E1/E2 工程评测、原始 Prompt 真实回归与 Docker 同源验证。工具首调成功在确定性夹具中验证。真实任务按用户选项、两份候选、可追溯 VLM 结果、比较适用性和诚实披露残差验收。 |

## 本次复核的边界

只读核对了本地事件与审计摘要、归档快照的哈希和集合标记，并在临时库中复现发布合同及 DSML 差异。现有后端定向测试 43 项和前端全量单测 805 项通过。这些是基线测试，新的回归需要覆盖上面已定位但现有门禁漏掉的行为。Edge / 代理的具体故障来源、原生缺失文件的实际分支和 provider 参数兼容仍需验证。实施与部署验收安排在后续 Phase。
