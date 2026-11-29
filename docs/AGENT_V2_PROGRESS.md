# Agent V2 重构执行记录

批准日期：2026-11-29；工作分支 `refactor/agent-v2-native`，不推送。
[方案](AGENT_V2_REARCHITECTURE_PLAN.md) 中的退出条件逐项核验，未实测项保持待验。

| 阶段 | 状态 | 交付与验证 |
| --- | --- | --- |
| 基线归档 | 已完成 | `13628c64` 保留前轮报告、部署记录和真实限制，修正旧进度状态 |
| Stage 0 | 已实现并定向验证 | 参数化审批、清理审批、取消求解、统一 CAD schema、技能门控、RefFlag、RAG 标题/分数/collection、审计跳过向量扩展 |
| Stage 1A | 已实现并实测 | 单实例温热池、有界队列、取消/异常回收、128 MiB 快照 LRU；Docker 无 GUI Worker 构建与原生往返通过 |
| Stage 1B | 部分实现 | 批量参数读取、全局容器写入与严格回读已通过；隔离 Python 同源沙箱与完整原生分析仍待 M1/M2 |
| M0 架构纠偏 | 已验收 | 拆除 8091 双端口沙箱；`vsp_worker` PTHREAD_POOL_SIZE=2；非 GUI Mirror 边界与条件变量唤醒；`workspace_restore` 强制审批；快照句柄迁到 HostRegistry 并支持 32 MiB 分块读取 |
| Stage 2–4 | 待执行 | 收敛工具、视觉、工程闭环与评估部署 |

独立裁判保持 null；当前 deepseek-v4.1-flash 不切换。测试使用临时目录，不写生产数据。
历史 API/Skills 的持久化引用保留到替代迁移通过，不能仅凭新 UI 没有调用就删除。

Stage 1 原生证据：[native-runtime.json](agent-v2/native-runtime.json)。冷启动空白 252 ms；温热候选构建 376 ms、重新打开约 88 ms、复位空白 48 ms。Xcg/RefFlag 保存重开读回一致，后续空白无几何残留。不是所有编辑均达到 200 ms。

快照句柄挂在持久化 `HostRegistry` 的标签页会话上，跨轮对话与 HITL 恢复保留；
小快照仍内联，超过 3 MiB 的快照从页面按 1 MiB 分块拉取，客户端与后端上限 32 MiB。
5 项池/缓存测试、5 项后端策略/缓存/归属测试、680 项后端回归、662 项前端测试通过；
历史 Docker 引擎 smoke 和生产宏守卫矩阵通过；本次 M0 尚需核验当前构建与单端口部署。


2026-11-30 M0 验收：`7b3ef273` 拆除双端口部署；当前 Docker 仅绑定 8090。
`vsp_wasm_smoke` 在 `webvsp-engine:m0` 中实际执行通过（原生模型/网格/存取/高级联动），
生产宏守卫、队列测试、API 审计、文档链接、Python cycles 通过；前端 662 项与 eval 12 项全绿，
后端 680 项全绿，补充协议负向与惰性读取后 95 项定向回归通过，新增前端协议测试 11 项通过。
Lint 返回成功，既有 React 与正则警告仍存在，不宣称零警告。
大快照返回按 1 MiB 拉取并临时文件溢出；发送时优先会话句柄，首次大文件按项目范围 HTTP 二进制流读取并验证 SHA-256。
当前仍为持久化候选，不宣称所有中间候选已惰性落盘；32 MiB 上限前后端一致。
升级前数据备份在 `/home/togo/.local/state/webvsp/backups/m0-20261129T164636Z/data`，未删除。
后续以 [M0–M5 规范](AGENT_V2_MILESTONES.md) 的顺序执行。

M1 调度切片：独立 design/solver 池，队列等待上限 240 秒，执行预算出队后开始；
桥接按 live/isolated/control 调度，保持 live 捕获/写入/回读串行，取消可终止隔离任务。
类型检查与 17 项调度/缓存协议定向测试通过；Python 同源沙箱尚待实现，M1 不标为完成。
