# LangChain 上下文与执行审计（第二轮）

这不是单段提示词评审。按 [LangChain Context engineering](https://docs.langchain.com/oss/python/langchain/context-engineering.md)，把一次模型调用的临时输入、工具自己的上下文、生命周期和持久化状态分开。对照 [Tools](https://docs.langchain.com/oss/python/langchain/tools.md)、[Custom middleware](https://docs.langchain.com/oss/python/langchain/middleware/custom.md)、[Skills](https://docs.langchain.com/oss/python/langchain/multi-agent/skills.md)、[Human-in-the-loop](https://docs.langchain.com/oss/python/langchain/human-in-the-loop.md)、[Event streaming](https://docs.langchain.com/oss/python/langchain/event-streaming.md) 和 [Test](https://docs.langchain.com/oss/python/langchain/test.md)，再核对安装版本的 `ModelRequest`、middleware 装配和 per-call HITL 实现。本机与 Docker 上轮使用 LangChain 1.5.2；新行为以测试为准。

| 实际给模型／运行时的层 | 旧问题 | 本轮设计／如何验证 |
|---|---|---|
| 核心 `system_prompt` | 同时携带角色、权限、某个翼段特例、案例式硬编码、领域知识和工具调用串，优先级混乱 | [AgentContext](../../agent/backend/app/agent3/agent_context.py) 只保留职责、授权、证据、停止；精确字段示例在 `geometry_inspect`、`design_candidate_create` 和 `vsp-parameters`，保存证据在保存工具/运行时保护。不再按固定机型或单测编排模型 |
| Native middleware 附加的块 | 旧代码用 `str(system_message.content)` 扁平化全部内容 | 用 `SystemMessage.content_blocks` 保留原来的结构／原生 `write_todos` 指引；每次临时追加浏览器状态、技能元数据、已确认记忆和有界任务摘要，不把检查点配置当指令。续跑仍由现有队列/HITL/检查点决定 |
| 工具 schema（不在 system 字符串内） | 目录不是实际的权限边界；同名模板与弱 ID 导致看似成功的错写 | 从真实 `ModelRequest.tools` 观察所见工具，而非用 Registry 数量代替模型输入。保留注册和原生审批；不要在无真实模型比较的情况下凭关键词删掉整套能力。禁止实际执行的问题在 worker 拒绝，不靠隐藏工具。动态裁剪/LLM selector 可另设有真值的对照，但本轮不加第二次付费分类调用 |
| 技能与知识 | 技能目录里有但正文未注入；全文超过模型观察阈值，完整 artifact 仍在 trace，读者误以为模型看过；KB 候选可能被不相关私有笔记挤掉 | `skill_load` 长正文先返回目录再按节给完整正文，附版本和 digest。KB 在可见且活跃范围中排序；引用保留来源和代次。验证实际 `ToolMessage.content`，不只验证服务端 artifact |
| ToolMessage 与 artifact | `content` 截断后 `artifact` 仍含全文；模型缺证据与系统没证据难区分 | 观测记录模型调用收到的工具回复 ID、工具消息内容字节数和截断标志；正文只出现在原有 approved conversation 路径，不追加到审计元数据。大结果仍需对具体工具设计有界分页，不能一概截断当成功 |
| HITL、ToolNode、Registry、浏览器 | 审批卡与原工具调用没有稳定关联；审批被拒时可能只有合成的 ToolMessage | 使用已安装版本 per-call interrupt 的 `tool_call_id`；audit hook 放到 HITL 内侧，仅记录真正进入执行包装的工具。配合 Registry、浏览器 RPC attempt ID，区分提出、批准、执行、未知与没发生 |
| 持久事件与运行观测 | 用户事件流够回放消息，但不够分辨每个生命周期阶段 | 保留现有 SSE 合约；新增 opt-in 分页审计，不引入 LangSmith、推理文本或未知外部采集。不把 LangChain v3 的 `reasoning` 投影打开。审计仅观测 LangChain 调用，不代表 SDK 内 HTTP 重试计数、也不代表浏览器内部每个 WASM op |

## 测试设计

- 单元/集成跑真实 `create_agent`、原生计划、工具节点、HITL、恢复和检查点，模型为严格脚本替身。检查它实际收到的系统块、工具 schema、工具 `content`；只看到全量 `artifact` 不算成功。
- Docker 用不同工作区/数据库跑 A/B/C，浏览器与存储裁判独立；结果、执行、陈述三类分开，配对 `run_id`、`call_id`、`attempt_id`、`rpc_id`，监测分页完整，分别报告收敛、重试/未执行以及未知而不是按成功文本计分。
- 真实模型比较固定 `[OpenCode Go] deepseek-v4.1-flash` 和用户指定端点；当前账户 402 时只允许脚本对照，不切换其他真实模型。用真实可比基线前，不把静态 prompt 缩短、脚本通过或检索离线成绩等同于自主模型选对工具。
