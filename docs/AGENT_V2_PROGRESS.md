# Agent V2 重构执行记录

批准日期：2026-11-29；工作分支 `refactor/agent-v2-native`，不推送。
[方案](AGENT_V2_REARCHITECTURE_PLAN.md) 中的退出条件逐项核验，未实测项保持待验。

| 阶段 | 状态 | 交付与验证 |
| --- | --- | --- |
| 基线归档 | 已完成 | `13628c64` 保留前轮报告、部署记录和真实限制，修正旧进度状态 |
| Stage 0 | 已实现并定向验证 | 参数化审批、清理审批、取消求解、统一 CAD schema、技能门控、RefFlag、RAG 标题/分数/collection、审计跳过向量扩展 |
| Stage 1A | 已实现并实测 | 单实例温热池、有界队列、取消/异常回收、128 MiB 快照 LRU；Docker 无 GUI Worker 构建与原生往返通过 |
| Stage 1B | 部分实现 | 批量参数读取、全局容器写入与严格回读已通过；隔离 Python 独立源浏览器测试通过（建模、API/存储/嵌套 Worker 拒绝、取消后销毁并恢复）；完整原生分析与工具接线仍在实现 |
| Stage 2–4 | 待执行 | 收敛工具、视觉、工程闭环与评估部署 |

独立裁判保持 null；当前 deepseek-v4.1-flash 不切换。测试使用临时目录，不写生产数据。
历史 API/Skills 的持久化引用保留到替代迁移通过，不能仅凭新 UI 没有调用就删除。

Stage 1 原生证据：[native-runtime.json](agent-v2/native-runtime.json)。冷启动空白 252 ms；温热候选构建 376 ms、重新打开约 88 ms、复位空白 48 ms。Xcg/RefFlag 保存重开读回一致，后续空白无几何残留。不是所有编辑均达到 200 ms。

隔离 Python 证据：`web/frontend/scripts/e2e/agent-python-sandbox.mjs` 在独立源执行真实
OpenVSP Python（`AddGeom`/`AddSubSurf`/六系翼型与 NumPy），确认 1 个几何可被主页面的隔离
worker 重新打开；Python worker 取不到主页面 `window`/`document`/`localStorage`/`parent`，
IndexedDB 看不到主页面的库，跨源 API fetch 与嵌套 Worker 均被拒绝；中止 3 秒后 iframe
被移除，随后新沙箱可正常完成脚本。该检查同时在开发双源和 Docker 生产静态源
（8090/8091）通过。生产源不代理 `/api`，生成的 `sandbox.worker-*` chunk 带限制性 CSP。
当前 `python.run` 仍走实时页面 Python；在工具契约接入沙箱前，不宣称免审批的
`vsp_sandbox_python` 已完成。

快照句柄目前仅减少重复传输，首次传输仍受 3 MiB 限制，尚未宣称大模型支持完成。5 项池/缓存测试、5 项后端策略/缓存/归属测试、661 项前端测试、678 项后端回归通过；Docker 引擎 smoke 和生产宏守卫矩阵通过。
