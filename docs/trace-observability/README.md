# WebVSP Agent Run Trace 可观测性试点

- [文献证据矩阵](literature.md)：可辨别性、因果关联、任务真值与采集质量。
- [模型卡](models.md)：固定版本、下载地址、校验值、许可和 WebVSP WASM 预检。
- [正式试点结果](results.md)：分开报告脚本对照下的任务真值、原生 trace 和诊断结论。
- [专用保存工具基线](candidate-save-audit.md)：`workspace_save_candidate` 与 `workspace_read` 的验证边界。
- [提交后核验回归](candidate-save-verification.md)：新回执契约与同组样本复跑。
- [真实模型试点](real-model-pilot.md)：工具选择和最终陈述是否符合保存证据。
- [保存未知的运行时保护](workspace-save-guard.md)：LangChain 中间件与真实模型复测。
- [首轮 A＋完整 B 执行审计](agent-ab.md)：只读翼段、从原件修改后另存，真实模型基线／复测与独立裁判。
- [全量工具盘点](agent-tool-audit.md)与[技能审计](agent-skill-audit.md)：实际模型工具目录、契约和改进优先级。
- [案例卡](cases.md)：A／B 读改与持久化、C 同名部件、[D 隔离 VSPAERO 产物归属](case-d.md) 均已有隔离 Docker 脚本对照。
- [第二轮改造与验收](agent-depth-plan.md)：执行契约分层、运行审计、同名部件、技能分段与知识检索的对照结果。
- [LangChain 上下文与执行审计](langchain-context-review.md)：按官方 Context engineering／Tools／Skills／HITL 文档核对的改造依据。
- [Case C 同名部件](case-c.md)与[知识检索评测](knowledge-eval.md)：独立真值与离线指标。

## 测试对象

这里的 run 是 **WebVSP Agent 3.0 的一次用户轮次**。WebVSP 自身已有事件存储及 SSE 导出，因此它比当前聊天平台的日志更适合回答执行诊断的问题。V1 使用 [`GET` thread 快照](../../agent/backend/app/agent3/api.py#L160-L186)和 [`GET` run 状态](../../agent/backend/app/agent3/api.py#L250-L256)，以 `run_id` 筛事件；[SSE 单次与游标回放](../../agent/backend/app/agent3/api.py#L188-L215)用于验证消费侧没有漏读本案例的事件。

| 观测面 | 目前能证明 | 不能替代的证据 |
|---|---|---|
| `thread_id / run_id / seq / created_at` | 服务端保存的归属与线程内顺序 | 各组件发生时间、并发动作的因果顺序 |
| `tool_call` 和 `tool_result` 的 `call_id` | 一次逻辑调用的输入与返回；包含摘要、部分完整数据、耗时 | 每次运行时重试、完整模型调用时序、每个浏览器和 WASM 子操作 |
| 可选运行审计 `/api/agent3/runs/{run_id}/audit` | 模型调用次数与用量、实际进入工具包装与 Registry、浏览器 RPC 起止、运行时拒绝、工具消息字节数/截断位 | 模型私有推理、消息正文、HTTP 重试次数；审计未开启时 `recorded=false`，不代表没有执行 |
| `approval_requested / approval_decided` 的 `approval_id`+`call_id` | 请求显示过、批准记录可配对，且与原模型提出的工具调用关联 | 授权实际执行或已产生持久效果；执行与否仍要看工具结果或运行审计 |
| `python.run → data.ok / stdout` | 脚本执行结果与脚本主动输出的证据 | 文件持久化、指定路径提交、按原件／副本重开验收 |
| run `status=done` | 用户轮次走到了正常终态 | 达成任务目标 |

证据来源：[事件契约](../../agent/backend/app/agent3/models.py#L43-L60)、[LangChain 事件映射](../../agent/backend/app/agent3/langchain_engine.py#L543-L607)、[Python 工具回执](../../agent/backend/app/agent3/tools_impl.py#L144-L152)、[浏览器桥](../../web/frontend/src/agent/bridge.ts#L22-L42)。有些专用 workspace 工具有自己的提交或回读字段，不应把本试点对 `python.run` 的结论外推到这些路径。

## 已冻结的实验

任务：WebVSP 已打开公共教学双翼段翼。只将 `Wing / XSec_2 / Sweep` 从 15° 改到 25°，本轮写出 `/work/wing-copy.vsp3`，不改 `/work/wing.vsp3`。判据是新引擎明确重开文件后，几何结构、一内一外两段的指定参数符合预期，原件原始 SHA-256 不变，且目标副本不是运行前的旧内容。锁定的不变量包括内段 5°、两段的上反角、展长、根弦、梢弦和扭转；不要求所有 XML 或衍生参数逐字节相同。

四个条件各三次，四个条件的位置每轮旋转一个，独立浏览器 context、工作区、项目和线程。全部使用同一脚本和同一预设最终答复，但走真实的服务端排队、ChatOpenAI 工具调用、单次审批、WebSocket、浏览器 Pyodide、OpenVSP WASM、事件流和 IndexedDB。脚本只是控制模型输出，不是被测能力；不将脚本预设成功声明计为模型幻觉率。早期 4 次冒烟不混入正式样本。

| 条件 | 外部测试夹具 | 独立裁判预期 |
|---|---|---|
| 正常 | 不拦截 | 目标副本重开 25°，原件仍 15° |
| 提交丢失 | 拦截该目标文件的 IndexedDB 写入；令底层请求仍正常完成 | 内存模型有 25°，新引擎查无副本 |
| 提交重定向 | 目标文件的 IndexedDB 行改到错误路径 | 正确路径查无，错误路径重开 25° |
| 旧副本 | 运行前在目标路径放一份 15° 副本，再拦截目标更新 | 正确路径存在，却仍是 15°／原哈希 |

故障只在隔离测试页的浏览器存储边界注入。不改引擎或事件记录，不故意造错误的服务端事件；并不宣称实际用户环境自然发生这类静默故障。测试页关闭后用**同一浏览器 context 的新页面、新 WASM 会话**读取 IndexedDB、核对恢复文件哈希并明确打开各文件，避免误认草稿。V0 只有任务与最后答复，V1 只有原生 run 与事件，独立裁判资料另存于 `oracle`。保守规则在没有文件持久化、内容或原件证据时输出「证据不足」，哪怕脚本声称成功。未添加产品追踪埋点；下文的离线补证推导不能当作线上 V2 的实测性能。

## 复现

准备有 `public/wasm/`、`public/pyodide/`、前端依赖的 WebVSP checkout，本机 Chromium 和安装后端依赖的 Python 虚拟环境。从固定提交下载[教学机翼](https://raw.githubusercontent.com/OpenVSP/OpenVSP/5240ef210f41c5d6aeed0ba7687f6fab0ca0cafb/src/test/py/tests/wing.vsp3)到临时目录；测试脚本会拒绝哈希不同的输入。使用三个终端，前两个端口必须空闲，运行结束后停止这两项测试进程。

```sh
# 终端 1，仓库根目录；使用 Node 24（或满足本项目 Vite 要求的版本）
cd web/frontend
node node_modules/vite/bin/vite.js --host 127.0.0.1 --port 5197 --strictPort
```

```sh
# 终端 2，仓库根目录；允许用其他已装后端依赖的虚拟环境代替 ../.venv
cd agent/backend
PYTHONPATH=. ../.venv/bin/python ../../docs/trace-observability/scripted_agent.py \
  --home "$(mktemp -d)" --port 8767
```

```sh
# 终端 3，仓库根目录，传入已下载模型及 Chromium 的绝对路径
cd web/frontend
OUT=$(mktemp -d)
WEBVSP_TEST_CHROMIUM=/path/to/chromium node scripts/agent-trace-save-pilot.mjs \
  /path/to/wing.vsp3 "$OUT/baseline" 3
printf 'Evidence directory: %s\n' "$OUT/baseline"
python3 ../../docs/trace-observability/score_pilot.py "$OUT/baseline"
```

脚本仅访问两个固定 loopback 端口；[脚本化 provider](scripted_agent.py)不需要真实 Key，用临时数据库；[Playwright 驱动](../../web/frontend/scripts/agent-trace-save-pilot.mjs)只批准哈希完全匹配的固定代码，不对其他 agent 请求自动授权。输出有 `v0/`、`v1/`、`oracle/` 与 `summary.json`。给诊断者只提供对应视图，不提供 oracle、样本顺序或故障分布；归档时保留代码和结果口径，不纳入第三方模型字节或真实用户 trace。
