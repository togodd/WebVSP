# 重构执行记录

执行基线：`2241354c`，2026-11-29。用户授权按[执行计划](REFACTOR_PLAN.md)实施。
重构成果已保存为基线提交 `80902c84`，后续复查修复逐项提交，尚未推送。
表中的完成状态指代码实施和所列本机验收，
不表示远端 CI 已运行或全部产品场景都经过验证。

## 工作包

| 工作包 | 状态 | 实施和验收 |
| --- | --- | --- |
| WP-01 | 已完成 | 移除废弃分析 WASM、日志、重复环境、空目录及退出的审计容器；历史 UI 草稿移至仓库外备份，保留用户数据及其他运行服务。 |
| WP-02 | 已完成 | 内置技能发布时只保留每个包的当前 enabled 版本，回收更旧的 disabled 注册及对应生成目录；自定义路径、非内置技能和符号链接不受影响。新增回归覆盖。 |
| WP-03 | 已完成 | `base64` 协议、UTF-8 字节计数、工作区路径校验及 Python `timeout_s` 透传修复；使用真实浏览器 Python 解码器验证协议。直接 HTTP Python 端点及其超时测试随后随 Phase 0–2 写路由退役，Agent3 工具超时保留。 |
| WP-04 | 已完成 | CORS 来源环境配置，默认覆盖 5173/4173/8090；预检测试通过。 |
| WP-05 | 已完成 | 真实历史 schema fixture 增量迁移、升级前 SQLite 备份、事务回滚；Database 和直接 AgentStore 入口均拒绝未来版本。 |
| WP-06 | 已完成 | 生命周期管理覆盖队列、看门狗、任务、主机及 checkpointer；关闭/重启、部分构造失败、SQLite saver 回退的连接释放测试通过。 |
| WP-07 | 已完成 | SSE 事件订阅覆盖 artifact/waiting_browser；工作区删除只 checkpoint 一次，分别报告 live 成功与 durable 失败。 |
| WP-08 | 已完成 | Inspector、验证器和报告所需的只读证据迁入 `app/agent3/evidence.py`；Phase 0–2 写路由、兼容工作流、`app/skills`、`app/tools`、`app/legacy` 删除，读取端点保留在 projects/artifacts/tasks。 |
| WP-09 | 已完成 | HTTP 客户端统一 Headers、JSON/FormData 和结构化错误；保留实际消费的项目证据类型。 |
| WP-10 | 已完成 | 构建脚本、浏览器检查、Python 主机测试、Agent 评测分别归位；脚本引用、CI 和命令更新。 |
| WP-11 | 已完成 | Pyodide 运行时迁至 `python/`，桥与 Worker 名称更新；生成和审计路径同步，vendored Python 源码逐字节校验通过。 |
| WP-12 | 已完成 | 静态模块 Worker 替代函数字符串；引擎、查询、检查、测量、目标解析、参数写入、设计操作、结果校验、求解分别归属独立模块，单模块不超过约 350 行。真实候选/VSPAERO 浏览器回归通过。 |
| WP-13 | 已完成 | Workbench 组合壳及 header/chat/resources/activity 视图拆分；线程/SSE/发送状态与项目资源状态分开，移除原 Workbench 的 `any`。 |
| WP-14 | 已完成 | Viewport 绘制、控件族、引擎加载/请求路由/工作区 FS/子程序、工作区行/菜单/选择分别拆分；类型、单测、依赖环及生产浏览器回归通过。 |
| WP-15 | 已完成 | CSS 按模块归属并严格保留导入顺序；拼接后规则文本与基线一致（忽略空白），生产页面、候选预览及工作区运行通过。 |
| WP-16 | 已完成 | `main.py` 为薄工厂，bootstrap 管理组装与生命周期，公开路由按职责划分。 |
| WP-17 | 已完成 | Agent3 路由、设计/工程工具与仓储拆分；设计操作/请求/回读 schema 及验证进一步分开，保留兼容导入。后端测试通过；收尾清理后为 644 项。 |
| WP-18 | 已完成 | uv.lock 固定 Ruff，E9/F 检查和 Python 依赖环检查；Python 桥审计、主机测试、文档链接、Compose、Docker 与生产浏览器 smoke 接入 CI。 |
| WP-19 | 已完成 | C++ 引擎按状态、序列化、VSPM、监听、守卫、原生桥和请求族拆为独立编译单元；生产守卫矩阵、队列测试、三套 WASM 源码构建及 native smoke 通过。 |
| WP-20 | 已完成 | 库/FLTK 层先于业务源文件复制；Agent frozen uv 依赖先于业务代码；非 root、健康检查、权限层缓存。Python/TS 各改一行的增量构建实测 2.99/13.07 秒。 |
| WP-21 | 已完成 | 移除 Compose 默认值对 env 文件的覆盖；加入宿主机映射、日志轮转、停机宽限；细化缓存和隔离头，WebSocket/SSE 超时对齐。 |
| WP-22 | 已完成 | 数据完整备份后，构建并启动 `webvsp-local`；两个服务健康；HTTP、WebSocket upgrade、Python、工作区、线程接口和真实候选求解 smoke 通过。 |
| WP-23 | 已完成 | 同步 README、AGENTS、Docker、backend、web/Python 和 Agent3 指南，更新路径、命令与模块所有权。 |
| WP-24 | 已完成 | 历史流水账移除，保留 Git 历史索引；治理任务池同步，map 聚焦状态边界，建模文档明确各自接口表面；本地文件链接校验接入 CI。 |

## 已核实的计划修正与额外缺陷

- `EngineeringInspector.tsx` 消费 requirements/comparison/sizing/performance/constraints，
  Agent report 使用 `constraint_summary`。这些读取保留，但实现已迁入
  `app/agent3/evidence.py`，旧写工作流不再保留。
- 技能历史注册原计划作为版本追溯依据保留；本轮确认内置包按 digest 重发、没有回滚路径，
  改为只保留当前 enabled 版本并回收更旧注册与目录，自定义技能路径不动。
- SQLite 原连接上下文不负责关闭连接，现统一事务结束后的连接释放。
- 测试辅助函数原先可能把前一轮的终止事件当作新一轮已完成，现按事件游标等待。
- Pyodide 拷贝脚本迁移后的目录 URL 补齐尾部 `/`，避免目录被解析成文件基址。
- 子程序依赖注入保持对象身份，确保运行中替换的回调仍生效。
- BLANK 也是有效原生几何；没有曲面不能阻止候选创建。自动绘制允许空网格，
  显式曲面预览仍给出“没有可预览曲面”的明确错误；新增单测并通过 37 BLANK 实机检查。
- Agent 镜像原先在业务层递归 chmod 整个虚拟环境，导致缓存复制开销；现在用户/数据目录
  在依赖层初始化，权限修复仅遍历较小的业务源码和技能目录。

## 复查跟进（2026-11-29）

- `Workbench.tsx` 拆分后残留的 `if (!open)` 会解析为浏览器全局 `window.open`，改为按
  `docked` 判断，避免非停靠场景错误渲染。
- Docker 构建与生产 smoke 拆到独立 [docker-smoke.yml](../.github/workflows/docker-smoke.yml)：
  文档改动只跑轻量检查，不再触发完整 WASM 构建；冷构建超时提高到 240 分钟。
- 删除已迁移的 `app/skills/performance/`、`app/skills/sizing/` 空壳目录。
- [Docker 运维指南](../deploy/docker/README.md) 补充升级检查：Compose 不再注入 embedding
  默认值，依赖宿主机 Ollama 的旧部署需在 `agent/.env` 显式写 `WEBVSP_EMBED_BASE_URL`，
  否则会退化为 lexical 检索。
- 清理 `store.py`、`workspaceFiles.ts` 的多余空行和 `migrations.py` 的重复事务上下文；
  `useAgentThread.ts` 的三条 hooks 依赖告警消除。

## 收尾清理（2026-11-29）

- **builtin-skills 历史版本**：`ensure_builtin_skills` 发布后按 `project_id='reference'`
  且路径实际位于 `builtin-skills/` 的条件，删除同一包中早于当前 enabled 行的 disabled
  注册；随后回收没有注册引用的生成目录。`store.resolve_data_path` 兼容宿主机与容器
  `/data` 路径，自定义技能路径、符号链接和非内置包不受影响。新增历史版本回归测试。
- **旧 Phase 0–2 写路由退役**：删除 `POST /api/projects/{id}/python`、
  `PUT /api/projects/{id}/requirements`、`POST /api/projects/{id}/requirements/analyze`、
  `POST /api/projects/{id}/concepts/compare`、`POST /api/projects/{id}/design/start`、
  `POST /api/projects/{id}/geometry/build`、`POST /api/projects/{id}/performance/run`、
  `POST /api/projects/{id}/analysis/run`、`POST /api/approvals/{id}/decide`，以及仅供
  这些流程使用的 `GET /api/projects/{id}/snapshot`。
- 保留工作台和 Inspector 实际消费的 `POST /api/projects`、`GET /api/projects`、
  `GET /api/projects/{id}`、`GET /api/projects/{id}/sizing|constraints|tool-executions`、
  artifacts、tasks 和 host 桥读取端点；只读证据改由 `app/agent3/evidence.py` 提供。
- 删除 `app/legacy/`、`app/skills/`、`app/tools/` 与对应旧测试；保留
  `isolated_vspaero` 任务处理、Agent3 工具、`app/engineering` 计算和持久化。测试改为
  直接构造 `Requirements` 覆盖 sizing/performance，并保留 units、持久化和任务运行器覆盖。

## 验证结果

| 检查 | 结果 |
| --- | --- |
| `cd agent/backend && uv run --locked --extra dev pytest -q` | 646 passed（含第二轮复查） |
| `uv run --locked --extra dev ruff check app tests` | 通过 |
| `python3 scripts/check-python-cycles.py` | 99 模块，0 循环 |
| `cd web/frontend && npm test` | 656 Vitest + 12 Node passed（含第二轮复查） |
| `npm run typecheck` / `check:cycles` / `lint` / `build` | 通过；164 个生产模块无运行时循环，lint 仍有现存 React/hooks 警告 |
| `npm run test:python-live` | 全部主机测试通过 |
| `audit_live_api.py` | 780 functions / 122 shapes / 0 problems |
| `check-native-modules.mjs` | vendored 模块和 Constants 与上游源码一致 |
| C++ production guard matrix / `queue_turn_test.py` | 通过 |
| Docker 源码构建 | vsp、vspaero、vsploads 的 JS/WASM 全部生成 |
| Docker 重建（本轮） | `webvsp:refactor`、`webvsp-agent:refactor` 重建成功；`docker compose up -d --wait` 后两个服务 healthy |
| 清库后启动 | projects 0、threads 0、reference 技能 9 个且全部 enabled、`builtin-skills` 目录 9 个；`/api/health` 正常，日志无 ERROR/traceback |
| `vsp_wasm_smoke` | OpenVSP 3.55.0；831 个 tessellation 点；保存/重载 2 个几何；翼展 30；advanced-link 结果 12 符合预期 |
| `deploy/docker/smoke.sh` | health、HTML、COI worker、三套 WASM、Pyodide、哈希 assets、API 和 WebSocket upgrade 的隔离头/缓存通过 |
| `deploy/docker/browser-smoke.mjs` | 跨源隔离、引擎、Python AddGeom、host、线程创建/读取/删除；文件多选、F2 重命名、菜单 Escape、新文件夹、多选删除、刷新恢复通过 |
| `scripts/e2e/design-browser-check.mjs`（production） | Wing/Fuselage、数字/NACA2412 编辑、37 BLANK、候选检查分页、原生曲面预览、三点 VSPAERO、stale/字节守卫拒绝及原子应用通过 |
| CSS 对照 | 模块拼接后的原规则文本和顺序与基线一致（忽略空白） |
| `scripts/check-doc-links.py` | 58 个 Markdown，0 个缺失本地目标；不校验标题片段，排除 3 份依赖生成图的上游文档 |

浏览器检查使用临时 Chromium profile，不使用用户已有浏览器工作区。T3 内置预览浏览器
仍在下载，实际验收使用本机 Playwright/Chromium。未调用真实 LLM provider 做付费对话，
也未做全量像素截图对比；相关更广产品验证保留在架构任务池。没有运行远端 GitHub CI。

## 数据与本机部署

- 备份：`/home/togo/.local/state/webvsp/backups/refactor-20261129T084803Z/data`。
  包含整个原数据目录；备份时服务未运行，两个 SQLite 文件加载 vec0 后均通过 quick_check。
  历史 UI 草稿保存在同级 `ui-drafts`。该备份早于本轮收尾清库，第二轮复查后已按用户确认删除。
- 部署后曾只读核对原始主键：projects 192、threads 277、runs 206、events 21,024、
  artifacts 1,050、checkpoints 58,348，全部保留；domain DB 的 quick_check 通过。
- 2026-11-29 收尾按用户要求清空全部数据库且不保留新备份：删除 `agent.db`（148M）、
  `checkpoints.db`（5.8G）及其 WAL/SHM、`.data/backups` 下的旧库；保留
  `artifacts/`、`reference/`、`uploads/` 等工作区文件。重建启动后 projects 0、threads 0、
  reference 技能 9 个且全部 enabled、`builtin-skills` 目录 9 个；`agent.db` 384K，
  `checkpoints.db` 在首次会话时重新创建。
- 清库前用旧库启动重建镜像，确认内置技能注册由 42 行收敛为 20 行（9 个内置 + 11 个
  自定义 reference 技能），历史 disabled 行与对应 22 个生成目录被回收；随后才执行清库。
- Compose project：`webvsp-local`，保留已有 `opencode-go.yaml` 固定 provider 覆盖。
  本机 `.env` 已记录镜像、project 和 Compose 文件组合，后续直接运行 Compose 会作用于同一套服务。
- 镜像标签：`webvsp:refactor`、`webvsp-agent:refactor`。访问 `http://127.0.0.1:8090`。
- 停机、备份、升级和回滚步骤见 [Docker 运维指南](../deploy/docker/README.md)。
  用户数据库、真实 `.env` 和凭据均未纳入镜像或版本控制。

第二轮复查后的运行镜像 ID（容器 Image 与本地标签一致）：

- Web：`sha256:76d0aad7b5586c7ea4c078efaefa393587880a277636e5c1e6052313e4d56fe5`
- Agent：`sha256:5acc10eec1313885e94827d32a763edd8954c500a713ee5afecab564a49dba69`

已核对容器实际 Image 与上述标签一致，两个服务均 healthy，最终启动后的日志无
`ERROR:` / traceback。复查修复后重新构建镜像，并再次通过 HTTP、浏览器工作区和候选
VSPAERO 验收。

## 第二轮复查修复（2026-11-29）

- 基线快照已提交为 `80902c84`；后续每项问题分别验证并提交。
- P1：删除提交无处理器任务的 `analysis.submit` 和 `geometry.build`，同步移除技能
  权限声明；保留历史分析读取与浏览器绑定的 `analysis_submit` / 候选设计工具。
  回归覆盖工具目录和技能权限不再暴露两个退役入口。
- P1：连接前验证缓存项目，确认 404 后清除项目/线程指针并创建新项目；刷新时同样可恢复。
  线程初始化等待项目连接成功，复用已有线程，共享初始化 Promise 避免 StrictMode 重复创建。
  SSE 重连前校验线程；线程删除后恢复项目和会话，后端缺失线程的 events 返回 404。
  临时网络/服务错误保留缓存，不创建重复项目/线程。7 个前端恢复测试、34 个后端
  P0/save-guard 测试及 typecheck/循环检查通过。
- P2：全仓库检索确认无调用后，删除 `legacyBridge.py` 的六个旧参数写入/索引分支；
  保留五个现用桥接入口与原生 API 转发。架构任务池与 WP-03 同步说明旧写路由退役，
  基线提交说明更新；修正基线新增文件的尾部空行和文档行尾空格。
- P2：Docker CI 的 pull_request/push 过滤器加入 `src/**`、`Libraries/**`，并对照
  Dockerfile 补入 examples、TestXSec、许可证、CHANGELOG、图标等构建输入；普通目录内
  Markdown 仍跳过完整构建。路径匹配检查覆盖两种事件、原生源码、三方库和文档例外。
- 全量回归发现 wire-audit 的 unbound 测试仍断言已退役 `analysis_submit` 的旧 schema；
  改为断言两个退役工具不会进入模型工具列表，浏览器绑定工具的 schema 检查保留。
- 浏览器实测补充：SSE 恢复时必须先刷新项目，再一起重置线程与触发初始化；否则 effect
  提前清理会跳过初始化。新增真实页面回归覆盖缓存失效、在线删除、短暂断网、刷新复用和
  单次创建；Docker CI 在临时数据目录上执行该检查。

## 第二轮部署与数据收尾（2026-11-29）

- P2：重建 `webvsp:refactor`、`webvsp-agent:refactor` 并重新创建容器，修复 Web 容器
  仍引用旧镜像的漂移。两个服务 healthy，容器 Image 与当前镜像标签逐一一致；生产
  HTTP smoke 通过，启动日志没有 ERROR/traceback。源码引擎层沿用未变更的构建缓存。
- 用户明确确认清理旧产物与指定备份。停止生产 Agent，扫描两个 SQLite 数据库全部
  表的文本/字节字段中的 SHA-256 引用，仅删除没有引用的内容寻址文件：1,138 个，
  156,970,980 字节。`artifacts/` 保留为空目录（4 KiB）；数据库 quick_check 通过。
- 删除指定旧备份 `~/.local/state/webvsp/backups/refactor-20261129T084803Z`，共
  6,703,042,331 字节；删除过时的本地 `webvsp_agent.egg-info/`。`uploads/`（60 KiB）
  和 `reference/`（81 MiB）保留，未自动重新注册或导入参考资料。恢复 Agent 后核实
  projects / threads / artifacts 均为 0，9 个内置技能保留；本次生产 smoke 创建的空项目
  已按确切主键、名称、创建时间及无任务/产物条件删除，没有遗留测试会话。
- 全量验证：后端 646 passed、ruff 通过；前端 656 Vitest + 12 Node passed，
  typecheck、循环检查通过；lint 无 error，现存 76 条 warning 保留。Python live 全部
  通过；API audit 780 functions / 122 shapes / 0 problems；58 篇文档无失效本地链接。
- 真实浏览器检查在独立 Compose 项目、临时数据目录和浏览器 profile 上完成：旧
  project/thread 恢复、在线线程删除、短暂断网、刷新复用、无重复创建全部通过；
  候选 Wing/Fuselage、参数和 NACA2412 编辑、VSPAERO、stale/字节守卫和原子应用通过。
  原生产 browser smoke（引擎、Python、工作区、host/线程）也通过；测试 Compose 服务
  已关闭。所有代码和记录均本地提交，未推送或触发远端 CI。
