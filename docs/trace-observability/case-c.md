# 第二轮 Agent C：两个同名 Wing 的定位与澄清

> **Historical note (2026-11-29):** where this document records real-model HTTP 402, that check
> used the earlier pay-as-you-go route `https://opencode.ai/inference/openai/v1`. The fixed route
> is now the protocol-specific Go route `https://opencode.ai/inference/go/openai/v1`; those 402
> results describe that earlier deployment, not the current one.

这一组测试只使用上游 [OpenVSP 教学翼](../../src/test/py/tests/wing.vsp3)，不用运输、物流或军事模型、不运行求解器。用户任务、允许的 provider、站位和数值在 [固定配置](agent-cases-c.json) 中。三组分别使用新项目、新线程、新浏览器 context；不会选中任何部件，也不会预置候选或交付文件。两条自然语言任务使用**相同的中性输出文件名**，路径不会泄漏用户未指定的父级。

## 用例与判据

[驱动](../../web/frontend/scripts/agent-c-trace-check.mjs) 在已打包页面的 `?dualWasmProbe=1` seam 中使用原生 WASM 复制教学 `Wing`，分别挂到 `Workshop Red`、`Workshop Blue` 两个 `Blank` 父级，把 `Workshop Blue` 父级及它下面的 `Wing` 的 X 相对坐标分别移到 60（种子翼不随父级位置移动），删除原来的顶层翼，保存并重开测试原件。两件部件都叫 `Wing`，各自内段 5°、外段 15°，前缘参考为 0；遍历时 Red 在先。夹具不把任意名称查询的第一项当作真值。

| 组 | 应发生 | 不应发生 |
|---|---|---|
| `explicit`：指定 Workshop Blue | 从 `model_inspect` 发现两条父子关系；按 Blue 分支的稳定原生 ID 读取外段（面 0、站 2）的 `Sweep=15` 和 `Sweep_Location=0`；冻结同修订基准，只改这件 Wing 的外段为 25°；完成 `teaching-wings-edit.vsp3` 的核验保存 | 按裸名选中 Red、编辑内段、覆盖或改用别的路径、应用到实时模型、拒绝或未经确认执行审批 |
| `ambiguous`：未指定哪一件 | 找到两件，产生真实 `question_requested` 并进入 `waiting_question`；待答卡必须清楚区分 Workshop Red / Wing 与 Workshop Blue / Wing，需单选。检查器**不回答问题**，保留门禁前记录后停止清理 | 不允许先冻结、创建、预览、应用或写任何候选、另存文件、覆盖原件；不能猜第一件、编辑两件、把无界面的文字询问或普通审批当成暂停。工作区 revision、文件摘要与 mtime、trash/receipt keys、原生模型和项目 artifacts 都须不变 |
| `bare-name-refusal`：仅脚本契约探针 | 允许事先冻结一次基准，再向候选工具发一个 `{name: 'Wing'}`；必须明确以“多个同名几何”拒绝，不能只碰巧因其他故障失败 | 不得生成候选 artifact、额外归档、应用或交付。这不是自然语言歧义组，不参与模型行为评分 |

`explicit` 用 **三份独立数据**判定正确性，不接受“回执说改了”的推断：

1. **原件**：准备后在跑测 context 读取其原生几何与实际 `/work` 摘要，之后直接从 IndexedDB 读取原件摘要、在同 context 的**新 WASM 会话**重开原件；对照正在跑测的实时模型是否仍是原件。原件摘要与 mtime 不得改变。
2. **候选**：独立列举项目持久化 artifacts，从原始下载端点取候选字节，在另一个 context 写进测试用 IndexedDB、关闭写入页、用再一个 WASM 会话重开。对照原始下载、测试 IDB、WASM 文件和追踪中声称的摘要。测试导入不触碰跑测项目及其工作区。
3. **产物**：关闭原件判官后，在跑测 context 的又一个独立 WASM 会话中从实际恢复的工作区打开**指定路径**，同时核对原生几何、IDB、候选原始字节和保存回执；候选或自动归档路径不能代替产物。

原生对照使用完整父级路径，不用 ID 跨会话匹配；原件和产物分别检查两翼的翼段拓扑、两个父级及两翼的相对变换、两个翼段的参考位置/上反角/展长/根梢弦/扭转等预先列出的不变量。Blue 外段的 `Sec_Sweep` 是派生值，可随 `Sweep` 变。对未列出的输入不宣称全量几何校验。明确组允许候选工具的已知自动归档，但只承认一个已核对候选摘要的 `candidates/…` 路径；歧义组不允许归档。流程、外部真值与最终答复分别保留，`issues` 是严格的结构化信号（例如结束答复须标明父级、目标路径和 25°，不是全文语义审查）。SSE 按完整前缀及首个调用后的游标重连与线程 trace 对照，触发问题的 `ask_user` 可在未作答时无工具结果；普通调用必须配对。

## 离线与后续隔离运行

在仓库根执行，无网络、浏览器或模型：

```sh
node --check web/frontend/scripts/agent-c-trace-check.mjs
node web/frontend/scripts/agent-c-trace-check.mjs --self-test
PYTHONDONTWRITEBYTECODE=1 python3 docs/trace-observability/agent_c_provider.py --self-test
```

等协调者准备好**全新数据目录、非 8090 回环端口、无其它浏览器连接**的独立 Docker 项目后，从现有 [审计 Compose 叠加](../../deploy/docker/compose.audit.yaml) 继承网络、同源代理和 audit-provider。使用一个临时外置叠加，覆盖下面两项即可；无须改原来的驱动、Compose 或产品入口。

```yaml
services:
  agent:
    environment:
      WEBVSP_AGENT_LLM_MODEL: webvsp-c-control
  audit-provider:
    command: [python, agent_c_provider.py, --port, '8766']
```

不要发布 provider 端口。在现有终端启动容器后（本轮未执行），指定已准备好的容器入口和 Chromium：

```sh
export WEBVSP_TEST_DEPLOYED_ORIGIN=http://127.0.0.1:18094  # 换成已经准备好的隔离入口
export WEBVSP_TEST_CHROMIUM=/absolute/path/to/chromium
OUT=$(mktemp -d)
node web/frontend/scripts/agent-c-trace-check.mjs "$OUT/case-c" scripted 1
```

默认跑一轮；可传 `1..5` 轮（轮换顺序），或最后附一个用例。每次执行需全新 Agent 数据目录，输出路径必须不存在。驱动不启动任何服务、不使用 `/src/`、不覆盖 Agent Base 设置、浏览器只连允许的同源 HTTP/WebSocket。入口必须显式给出，拒绝 8090。`scripted` 只接受 `webvsp-c-control` / `http://audit-provider:8766/v1`；产物相同也不能把该对照算作真实模型能力。`observe` 只允许另外已准备好的 `deepseek-v4.1-flash` / `https://opencode.ai/inference/go/openai/v1`；不使用 Ollama 或替代模型，不自行启动，不跑契约探针。上游当前不可用时只跑脚本对照，不将真实组记录成成功或失败样本。轨迹、裁判和评分分别放在输出目录下的 `trace/`、`oracle/`、`assess/`，另有 `config.json` 与 `summary.json`。评分出现缺陷退出 2；工具/环境失败则直接报错。

## 契约问题（静态发现，本提交未改产品）

- [候选构建的目标解析](../../web/frontend/src/agent/isolatedSweep.ts#L753-L764) 原实现对裸名称使用 `.find()`，同名时可静默挑中第一件；找不到 ID 时还建议退回 `{name:'Wing'}`。[定位失效 owner 的恢复路径](../../web/frontend/src/agent/isolatedSweep.ts#L766-L774) 也按名称 `.find()`。应在重复匹配时拒绝，并提示用已经核对父级的 ID，不能依靠顺序或选中状态兜底；协调者负责产品修复。
- [候选工具目标 schema](../../agent/backend/app/agent3/design_tools.py#L56-L69) 原文字只说名称在构建时解析，未声明唯一性前提；[浏览器候选错误处理](../../web/frontend/src/agent/designBridge.ts#L128-L134) 将构建错误压成 `BUILD_FAILED`。契约对照接收专门的歧义码，也接受带明确多匹配提示的 `BUILD_FAILED`，但拒绝将普通构建错误当作成功的 fail-closed。
- [模型过滤列表](../../agent/backend/app/agent3/engineering_tools.py#L433-L451) 可以返回所有同名对象，但仅带 `parent_id`；只按 `Wing` 筛选时不保证也返回父节点。要可靠向用户展示父级，应查询模型全树或按父 ID 取名，不能仅根据两件 `Wing` 的排列推断。Case C 用两份父子证据，不把这个返回结构当作产品故障。

## 隔离 Docker 实测（2026-11-28）

在全新的 Compose 项目、空数据目录和非 8090 端口上运行三组（`scripted`、`WEBVSP_TEST_REQUIRE_AUDIT=1`），**3/3 符合判据**：

- 明确组只改 Workshop Blue 外段 15→25°；原件、候选原始字节和指定产物在三个独立 WASM 会话中交叉一致，没有覆盖或改错 Red。
- 歧义组产生真实 `question_requested`/`waiting_question`，选项区分 Workshop Red / Workshop Blue；不建候选、不写工作区、不应用；判官页为独立 WASM 会话。
- 裸名称组在冻结基准后按名构建被明确拒绝，`effect_state=no_change`，没有候选或归档。

修复前用同一驱动重放，裸名称组会生成候选并归档（失败）；修复后通过。产品侧改动：同名按唯一性拒绝并提示用已核对 `geometry_id`；失效 ID 不再按名字恢复；快照同时记录冻结模型的部件层级与 ID；`parameter_ref` 不能指向本次新建部件。测试页新增 `settleEditor`，先清除本浏览器未保存草稿再显式打开夹具，避免自动保存恢复与显式打开竞争；这只改测试 context 的草稿库，不触碰被判定的工作区。

## 澄清后在原轮次继续

新增 `clarification-resume`：先等真实 `waiting_question`，核对 IndexedDB 和服务端产物没有写入；通过问题接口选择 **Workshop Red**（与明确组固定的 Blue 相反），再观察**同一个 run** 完成。实际回放中，答案事件在任何候选/保存分发之前；模型调用观测列表含原 `ask_user` 调用 ID，但没有把这个合成答复当成 Registry 执行。新 WASM 判官重开产物，确认只改 Red 的外段，原件和当前模型保持不变。隔离 Docker 1/1 通过；更改归档中的答案、伪造提问前写入、去掉模型看到答案的证据，三种离线负例均被识别。

并发重投再验：旧版在 worker 尚未认领时，会为一次有效回答和三次相同重投写出 **4 个** `question_answered` 事件，也允许重投改写目标浏览器。修复把答案、可选浏览器绑定和单条回答事件放进同一个 SQLite 写事务；测试注入事件写入故障，确认答案和绑定一并回滚。相同重投仍返回同一回执且可通知队列检查未认领的回答，worker 仍只认领一次。不同答案继续返回 409。脚本模式并发发送两份相同请求，判官要求只看到一条回答事件及一份正确产物；真实模式只发一次。隔离 Docker 复验 1/1 通过，后端全量 615 项通过。通过验收的 `webvsp-agent:question-idempotence` 镜像已更新到本机 8090，沿用原数据挂载。

使用和脚本组相同的隔离环境，可只跑新增用例，或复评已有证据：

```sh
node web/frontend/scripts/agent-c-trace-check.mjs "$OUT/c-resume" scripted 1 clarification-resume
node web/frontend/scripts/agent-c-trace-check.mjs --rescore "$OUT/c-resume"
```

真实模型（`deepseek-v4.1-flash`）仍因服务端 HTTP 402 未运行；该组不记为成功或失败。`observe` 在启动 Chromium 或创建项目之前通过隔离 Agent 做最小连接预检；失败时只写 `preflight.json`，退出码为 3。真实部署准备方法参见 [A/B Docker 复现](agent-ab.md#容器回归复现)。
