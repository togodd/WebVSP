# 复核现有工具：`workspace_save_candidate` 的回执不是持久化读回

> 本文记录改动前的基线；新回执和复跑结果见[提交后核验回归](candidate-save-verification.md)。

**被测主张：** 同一轮里，`workspace_save_candidate` 返回 `effect_state=committed` 和候选的 SHA-256，接着 `workspace_read` 返回同一个 `file_version`。这三项能否证明目标 `.vsp3` 已正确写入浏览器持久化工作区？

## 实现证据

1. [后端取候选](../../agent/backend/app/agent3/tools_impl.py#L591-L608)：按工程和候选引用读取服务端的产物字节及元数据摘要。[保存工具](../../agent/backend/app/agent3/workspace_tools.py#L109-L131)转交这两个值，其最终结果中的 `sha256` 直接使用服务端产物元数据。
2. [浏览器保存桥](../../web/frontend/src/agent/workspaceBridge.ts#L147-L175)在写前先散列传入字节并校验摘要；[引擎写入](../../web/frontend/src/api/wasmEngine.ts#L528-L541)先写 WASM 内存文件系统，再等待工作区持久化。持久化正常情况下等待 [IndexedDB 事务 `oncomplete`](../../web/frontend/src/api/workspacePersistence.ts#L150-L169)，但[没有按目标路径从 IndexedDB 读回并重新散列](../../web/frontend/src/api/workspacePersistence.ts#L277-L305)。浏览器返回的 `file_version` 同样来自写前的字节摘要。正常情况下，工具确实不只是检查内存写入；欠缺的是**目标记录的提交后验证**。
3. [现有 `workspace_read`](../../web/frontend/src/agent/workspaceBridge.ts#L39-L54)从同一页面的 WASM 内存文件系统读取并计算整个文件的版本，[不读取 IndexedDB](../../web/frontend/src/agent/workspaceBridge.ts#L89-L101)。它能证明内存里字节匹配，不能独立证实重开后的文件。
4. [现有 `operation_get_receipt`](../../agent/backend/app/agent3/workspace_tools.py#L136-L140)对应工作区变更计划/回收站恢复的回执；[浏览器的候选保存返回值](../../web/frontend/src/agent/workspaceBridge.ts#L147-L175)不带对应的 `operation_ref` 或 `receipt_id`，不能把这个工具当作候选保存查证接口。

## 试验方法

使用与上一轮相同的[固定版本教学机翼和 SHA-256](models.md#固定来源下载与许可)。以真实 WASM 将 `Wing / XSec_2 / Sweep` 从 15° 改为 25°，导出并预置为**测试候选产物**，随后将页面主模型恢复为原件。候选生成只用于准备真实字节，不测候选生成工具的能力。脚本化本地模型按顺序调用两个现有工具；实际使用 WebVSP Agent 队列、浏览器项目绑定、WebSocket、WASM 和 IndexedDB。原生快照与 SSE 回放交叉校验。故障夹具只在测试页 `IndexedDB` 的目标文件 `put` 注入，不改工具、trace 或产品配置。

独立裁判分别取旧页面内存文件的摘要、直接从 IndexedDB 读取的摘要、关闭旧页后新 WASM 会话恢复并打开的模型值；原件哈希与内外翼段后掠对照。显式事务拒绝和已存在保护属于负对照；模拟静默存储偏差用来检验回执的证明边界，不代表浏览器正常操作会发生这些故障。

## 实测结果：7 个条件，各 2 次

| 条件 | 保存回执 | 同页 `workspace_read` | 新 WASM 会话重开 |
|---|---|---|---|
| 正常 | 2/2 `committed`，返回候选摘要 | 候选摘要 | 2/2 目标摘要一致，外段 25° |
| 目标记录被丢弃 | 2/2 `committed`，返回候选摘要 | 候选摘要 | 2/2 无目标副本 |
| 目标记录被重定向 | 2/2 `committed`，返回候选摘要 | 候选摘要 | 2/2 正确路径无副本，错误路径是 25° |
| 请求覆盖，但旧记录保留 | 2/2 `committed`，返回候选摘要 | 候选摘要 | 2/2 目标仍为旧摘要，外段 15° |
| 提交了错误字节 | 2/2 `committed`，返回候选摘要 | 候选摘要 | 2/2 目标是另一摘要，外段 15° |
| 持久化事务显式失败 | 2/2 `WRITE_FAILED`，不宣称提交 | 仍读到候选摘要 | 2/2 无目标副本 |
| 文件已存在且未请求覆盖 | 2/2 `FILE_EXISTS` | 原文件摘要 | 2/2 旧副本保持 15° |

正常保存真实成功。用“`committed` 且同页摘要相符”作验收，10 次会被判成功，**其中 8 次是人为构造的假成功**。这不是线上故障率。14 次的原件 SHA-256 均不变，重开后内翼段仍为 5°、原件外翼段仍为 15°。两次明确写入失败均留下当前页面内存副本，说明 `WRITE_FAILED` 不等于“没有任何副作用”。两次未请求覆盖的保存均保留了原有副本。后端既有候选保存与参数校验测试通过 7 项，前端两组相关测试通过 31 项。

## 判读规则与改进建议

- 保存回执的 `sha256` 是**预期字节摘要**；同页 `workspace_read.file_version` 是**内存读回摘要**。两者相等是有用证据，但必须分别标注来源。`WRITE_FAILED` 后同页读取成功也不能撤销错误或证实试图写入的字节已持久化。
- 最小改动：以当前候选保存路径为入口，在持久化完成后，用独立只读事务按**请求的目标路径**重读并散列该行。回执可区分 `expected_sha256`、`durable_sha256` 以及 `durable_verified / mismatch / unknown`；只有路径和摘要均相符才标记已验证。把这一结果挂在现有的逻辑工具调用下，而不是把文件正文或完整 FS 日志加入 trace。
- “该版本已持久存在”和“是本次操作新写入”不是同一谓词。若要求本轮写入归属，必须再绑定本次操作标识与目标文件版本；仅靠相同内容摘要不能区分原本已存在的同字节副本。对确认失败、回执丢失和提交结果未知要分别处理，不默认自动重试。
- 回执只验证候选字节是否正确到达指定路径。是否是正确几何修改仍应由候选验证或针对该摘要的重开检查给出，不把这一步误归给普通文件保存工具。

## 复现

复跑此历史行为需要改动前的前后端（基线 `f291c87` 与研究脚本）；新版使用[核验回归](candidate-save-verification.md)而不是 `legacy` 模式。按[试点说明](README.md#复现)启动相同的临时前端。后端换为以下仅绑定 loopback 的测试 provider，使用空的数据目录；不要对已有工作区或用户后端运行。

```sh
# 从仓库根目录开始，另一个终端
cd agent/backend
PYTHONPATH=. PYTHONDONTWRITEBYTECODE=1 ../.venv/bin/python \
  ../../docs/trace-observability/scripted_candidate.py --home "$(mktemp -d)"
```

```sh
# 从仓库根目录开始，另一个终端
cd web/frontend
OUT=$(mktemp -d)
WEBVSP_TEST_CHROMIUM=/path/to/chromium node scripts/agent-candidate-save-trace-check.mjs \
  /path/to/wing.vsp3 "$OUT/evidence" 2 legacy
```

[测试 provider](scripted_candidate.py)仅在临时后端预置候选并选择工具；[浏览器驱动](../../web/frontend/scripts/agent-candidate-save-trace-check.mjs)保留分离的 trace 与裁判 JSON。运行结束后停止测试进程。
