# 候选模型保存：提交后核验回归

[旧版基线](candidate-save-audit.md)表明，保存返回 `committed` 加同页 `workspace_read` 并不足以证明持久化。此改动只增强候选保存，不调整页面布局，也不新增 trace 事件。

## 回执语义

[浏览器保存桥](../../web/frontend/src/agent/workspaceBridge.ts#L147-L193)保留写前摘要校验和覆盖保护。在写入并等待持久化后，[从 IndexedDB 单独读目标行](../../web/frontend/src/api/workspacePersistence.ts#L306-L315)并计算 SHA-256；不从内存 FS 或保存输入重算后冒充持久化摘要。

| 条件 | `durability_status` | 回执含义 |
|---|---|---|
| 指定持久路径读回，摘要匹配 | `verified` | `ok=true`、`effect_state=committed`，保留 `sha256`、`file_version`，并给出 `expected_sha256` 和 `durable_sha256` |
| 读到不同摘要，或查无目标文件 | `mismatch` | `ok=false`；实际摘要或 `null`；分别给出 `DURABLE_DIGEST_MISMATCH` 或 `DURABLE_FILE_MISSING` |
| 写入报错、持久化读回不可用或证据未返回 | `unknown` | `ok=false`；持久化摘要未知，不能否定当前内存文件或其他副作用，核对后再决定是否重试 |
| 写前保护拒绝请求，例如不允许覆盖 | 不适用 | 返回原错误类型与 `no_change`；没有执行写后核验 |

[后端](../../agent/backend/app/agent3/workspace_tools.py#L81-L133)不把旧版或缺失字段的回执提升为成功，失败证据保留在同一 `tool_result.data`。共用同一浏览器写入路径的候选自动归档也只有在核验成功后才声明已归档；归档未确认不影响候选生成本身。用户关闭页面前若回执丢失，不默认重试。

## 结果（2026-11-28）

| 条件 | 新 trace 中的保存回执 | 新 WASM 会话的独立裁判 |
|---|---|---|
| 正常保存 | 2/2 `verified`，预期与持久化摘要相同 | 2/2 正确目标文件，外段 25° |
| 丢失或重定向 | 4/4 `mismatch / DURABLE_FILE_MISSING` | 4/4 指定目标不存在；重定向组错误路径另有副本 |
| 旧副本或错误字节 | 4/4 `mismatch / DURABLE_DIGEST_MISMATCH` | 4/4 目标存在，摘要与候选不同，外段仍 15° |
| 写入事务明确失败 | 2/2 `unknown / WRITE_FAILED` | 2/2 无持久目标；同页内存仍能读到候选 |
| 已存在且未请求覆盖 | 2/2 `FILE_EXISTS / no_change` | 2/2 旧副本保留 |
| 事务成功但核验读取失败 | 2/2 `unknown / DURABLE_VERIFICATION_UNKNOWN` | 2/2 独立核验后确认正确副本实际存在 |

上轮 8 个假成功对照复跑时，**0/8 再报告成功**；正常组仍 2/2 成功。读取故障额外验证了未知与失败真值不能等同。16 次均检查原件哈希、重开几何、原生快照与 SSE 中的同一 `call_id`。丢失与重定向在这条回执里仍不能区分：两者只能确定指定路径不存在，不报告无依据的根因。整个 run 终态仍可为 `done`；诊断以保存工具回执为准。

前端 TypeScript 检查、Vite 构建、618 项前端测试和 553 项后端测试通过。原生 trace 紧凑 JSON 约 2.95–3.22 kB/轮，两条正常样本的保存工具耗时约 444 和 485 ms；这不是隔离出的读回性能开销，不能用它推定线上延迟变化。

## 复现

沿用[上轮相同的本地浏览器和后端启动方式](candidate-save-audit.md#复现)，不传 `legacy` 参数。带后续 [LangChain 运行时保护](workspace-save-guard.md) 的当前版本须在命令结尾加 `guarded`：未知后不再有脚本原先预设的同页读取。仍先按[模型卡](models.md#固定来源下载与许可)下载官方教学机翼；脚本会检查输入哈希。每次新建空的后端数据目录和浏览器 context。

```sh
# 从仓库根目录开始；另开终端运行复现环境中的前端及后端
cd web/frontend
OUT=$(mktemp -d)
WEBVSP_TEST_CHROMIUM=/path/to/chromium node scripts/agent-candidate-save-trace-check.mjs \
  /path/to/wing.vsp3 "$OUT/evidence" 2
```

[回归驱动](../../web/frontend/scripts/agent-candidate-save-trace-check.mjs)在相同的七组条件上各跑两次，另补两次“写入成功，但为本次回执服务的持久化读取报错”。通过直接 IndexedDB 读取及新 WASM 会话重开模型形成独立裁判记录，并与原生 trace 对照；本试验没有使用真实 LLM 来测模型决策能力。

**边界：** `verified` 只证明核验时指定路径有正确的候选字节，不证明这是本次调用首次写出的版本、文件永不会在之后被修改，或者字节本身代表正确的工程修改。文件归属、模型语义与查证旧回执均不在本次改动范围内。
