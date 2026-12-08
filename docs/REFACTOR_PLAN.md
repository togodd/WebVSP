# WebVSP 彻底重构与 Docker 部署执行计划

> **基线提交**：`2241354c`（`main`）
> **适用对象**：本计划按「原子工作包（Work Package, `WP-01` ~ `WP-24`）」编排，每个工作包均给出**明确边界、涉及文件、改动细则、验收命令与回滚约束**，可直接逐项派发给不同 coding agent 按序执行。

---

## 一、现状诊断与验证基线

### 1.1 当前自动化测试基线（2026-11-29 实测）

| 模块 | 命令 | 现状 |
|---|---|---|
| Frontend 类型检查 / 依赖环 / Lint | `cd web/frontend && npm run typecheck && npm run check:cycles && npm run lint` | 通过 |
| Frontend 单测 + 脚本单测 | `cd web/frontend && npm test` | 644 Vitest + 12 Node tests 通过 |
| Agent Backend 单测 | `cd agent/backend && .venv/bin/pytest -q` | 689 passed |
| Python Live API 审计 | `python3 web/wasm/engine/audit_live_api.py` | 780 functions / 122 shapes / 0 problems |
| Python Live API 主机测试 | `web/frontend/scripts/test-live-*.py`（18 个文件） | **未接入 CI** |
| Docker 构建验证 | `Dockerfile` / `deploy/docker/agent.Dockerfile` | **未接入 CI**，当前本机运行 `webvsp-local`（2 个容器）+ 6 个已退出历史审计容器 |

### 1.2 核心问题盘点（全部已通过源码核实）

#### A. 已确认的线上 Bug 与严重隐患
1. **跨端协议错配（运行即报错）**：[tools_impl.py:138](../agent/backend/app/agent3/tools_impl.py:138) 调用 `write_work_file` 发送字段 `{"path": path, "data": payload}`，而浏览器端 [bridge.ts:120-122](../web/frontend/src/agent/bridge.ts:120-122) 读取 `args['base64']`，触发 `KeyError`。
2. **超时参数被吞掉**：[main.py:735-751](../agent/backend/app/api/main.py:735-751) 中 `POST /api/projects/{project_id}/python` 声明了 `PythonRun.timeout_s`，但调用 `call_tool("run_python", ...)` 时完全未透传。
3. **CORS 端口配置过时**：[main.py:676-682](../agent/backend/app/api/main.py:676-682) 硬编码允许 `5191`/`4175`（遗留测试端口），缺少常规开发端口 `5173`/`4173`/`8090` 且不支持环境变量配置。
4. **破坏性数据库重建逻辑**：[sqlite_store.py:213-224](../agent/backend/app/store/sqlite_store.py:213-224) 在 `PRAGMA user_version < SCHEMA_VERSION` 时直接 `DROP TABLE IF EXISTS` 全部 17 张表，后续一旦升级 Schema 将清空用户数据。
5. **FastAPI 缺少停机生命周期回收**：[main.py:670-674](../agent/backend/app/api/main.py:670-674) 的 `lifespan` 没有任何关闭逻辑，`SqliteSaver` 连接（`checkpoints.db`）、`TaskRunner` 后台线程、`HostRegistry` WebSocket 均未优雅关闭。
6. **内置技能目录磁盘泄漏**：[skill_registry.py](../agent/backend/app/agent3/skill_registry.py)（原 `skills.py:74-99`）的 `ensure_builtin_skills()` 每次摘要变化都会 `copytree` 新目录到 `agent/.data/builtin-skills/<name>-<digest>`，从不清理旧目录（目前磁盘已堆积 30+ 份过期副本）。
7. **Docker Compose 环境变量优先级 Bug**：[compose.yaml:26-36](../compose.yaml:26-36) 在 `environment:` 中用 `${VAR:-default}` 为 `WEBVSP_AGENT_LLM_BASE_URL`、`WEBVSP_EMBED_BASE_URL`、`WEBVSP_AGENT_REASONING_EFFORT` 设了默认值；Docker Compose 中 `environment` **优先级高于 `env_file`**，导致用户在 `agent/.env` 里配置的模型地址和嵌入地址会被静默覆盖。
8. **Linux 原生 Docker 缺少 `host.docker.internal` 映射**：[compose.yaml](../compose.yaml) 未配置 `extra_hosts: ["host.docker.internal:host-gateway"]`，仅在 Docker Desktop 凑巧可用，原生 Linux Docker 下访问宿主机 Ollama 会直接失败。
9. **Docker 构建缓存失效严重**：
   - [Dockerfile:21-27](../Dockerfile:21-27) 在编译 `-Stage libs` 与 `-Stage fltk` 之前就执行了 `COPY src/ src/`，导致任意修改 1 行 C++ 都会触发三方库与 FLTK 全量重编。
   - [agent.Dockerfile:6-10](../deploy/docker/agent.Dockerfile:6-10) 在 `pip install .` 之前复制了整个 `app/`，且未使用锁文件 `uv.lock`，导致任意修改 1 行 Python 都要重装全部依赖且版本不可复现。
10. **Nginx 代理超时与缓存配置缺陷**：[nginx.conf:17,49,61](../deploy/docker/nginx.conf:17) 全局强制 `Cache-Control: no-cache`（包括带内容哈希的 `/assets/*` 和大型 `.wasm`），且 `/ws/host` 的 `proxy_read_timeout 330s` 远小于 Uvicorn 的 `--ws-ping-timeout 900`，长时 Python/VSPAERO 任务会被 Nginx 提前断连。
11. **残留事件/检查点一致性问题**：Agent3 实时 SSE 与历史回放事件口径未完全统一（[backlog.md G-08](../docs/architecture/backlog.md:14)）；[workspaceFiles.ts:116-122](../web/frontend/src/api/workspaceFiles.ts:116-122) 删除文件后存在未表征的重复 checkpoint（[backlog.md G-09](../docs/architecture/backlog.md:15)）。

#### B. 冗余、过时、命名混乱与巨型模块（Code Smells）
1. **两代 Agent 代码并存**：[main.py](../agent/backend/app/api/main.py)（1,077 行）中约 700+ 行属于已退居二线的 Phase 0–2 流程端点与方法，以及 `app/skills/{concepts,design,geometry,requirements}/`、`app/tools/{registry,analysis}.py`、前端 [agent/api.ts](../web/frontend/src/agent/api.ts) 中 175 行未使用的旧类型、`bridge.ts` 内联 Python `PRELUDE` 中的遗留 RPC。
2. **原型命名泄漏到生产目录**：生产级浏览器 Python 运行时原先位于 `web/frontend/src/dualWasmProbe/`（现已迁至 [python](../web/frontend/src/python/README.md)），文件命名为 `syncProbe.ts`、`syncWorker.ts`。
3. **巨型“上帝文件”**：
   - [engine.cpp](../web/wasm/engine/engine.cpp)：**7,361 行**单文件（混杂任务队列、VSPM 网格序列化、指纹监控、Live API 桥、建模写入、测试注入桩）。
   - [isolatedSweep.ts](../web/frontend/src/agent/isolatedSweep.ts)：**1,624 行**，名为 sweep 实则塞入 5 套独立隔离 Worker 管线（`sweep`/`design`/`inspect`/`preview`/`blank`），且第 72 行存在重复联合类型 `'ghost_panel_redirect' | 'ghost_panel_redirect'`。
   - `design_tools.py`（1,504 行，已合并至 [design/tools.py](../agent/backend/app/agent3/design/tools.py)）、`engineering_tools.py`（1,240 行，已合并至 [design/tools.py](../agent/backend/app/agent3/design/tools.py)）、`Viewport.tsx`（原 1,072 行，现已迁至 [StudioViewport.tsx](../web/frontend/src/features/viewport/StudioViewport.tsx)）、`Workbench.tsx`（原 899 行，现已迁至 [CopilotPanel.tsx](../web/frontend/src/features/copilot/CopilotPanel.tsx)）、[Widgets.tsx](../web/frontend/src/mirror/Widgets.tsx)（870 行）、[agent3/api.py](../agent/backend/app/agent3/api.py)（863 行）、[wasmEngine.ts](../web/frontend/src/api/wasmEngine.ts)（827 行）、[agent3/store.py](../agent/backend/app/agent3/store.py)（789 行）、[index.css](../web/frontend/src/index.css)（781 行）、`WorkspacePanel.tsx`（原 711 行，现已迁至 [BranchFilesList.tsx](../web/frontend/src/features/outliner/BranchFilesList.tsx)）。
4. **脚本、文档与部署配置泛滥**：
   - `web/frontend/scripts/` 扁平堆放 **71 个文件**（构建脚本、18 个 Python 单元测试、浏览器冒烟测试、15+ 一次性审计/彩排脚本混在一起）。
   - `docs/trace-observability/` 堆放 **32 个文件**（历史实验报告、脚本化假 Provider、案例 JSON）；[agent/docs/concept-design-agent-review.zh-CN.md](trace-observability/README.md) 为 11-24 已大部分修复的历史审查快照。
   - `deploy/docker/` 混放生产文件与 5 个临时审计/实验 Compose 覆盖文件，且多个受追踪文件权限为异常的 `0600`。
   - [agent/backend/README.md](../agent/backend/README.md) 仍指引使用过时的 `../.venv/bin/python`；[deploy/docker/README.md](../deploy/docker/README.md) 夹杂大量 11-28/29 临时审计日志。
5. **工作区本地残留垃圾**：根目录 `agent-build-parameter.log`、`web/frontend/build-*.log`、残留空壳 `node_modules/` 与 `agent/backend/node_modules/`、重复的 `agent/.venv/` 与 `agent/backend/.venv/`、`web/frontend/public/wasm/vsp_p1_analysis.{js,wasm}`（11MB 已废弃产物）、`.smyw/`（25 个历史 UI 草稿目录）、受污染的 `__pycache__`。

---

## 二、架构决策（执行时按实际依赖核验）

2026-11-29：用户授权按本计划直接执行。采用推荐部署形态、保留数据和 GitHub Pages；删除范围以实际调用核验为准。执行状态、验证证据及调整见 [REFACTOR_PROGRESS.md](REFACTOR_PROGRESS.md)。

| 编号 | 决策点 | 推荐方案 | 备选方案 |
|---|---|---|---|
| **D1** | **遗留 Phase 0–2 后端代码**（[main.py](../agent/backend/app/api/main.py) 中 ~18 个旧端点、`app/skills/{concepts,design,geometry,requirements}/`、`app/tools/`） | **彻底删除**（仅保留 Agent3 仍在调用的 `units`/`sizing`/`performance` 计算模块和 `projects`/`artifacts`/`tasks` 持久化，迁移至 `app/engineering/`） | 保留旧 HTTP 端点仅做内部拆分（若有外部脚本依赖） |
| **D2** | **历史审计文档与一次性脚本**（`docs/trace-observability/` 32 个文件、`web/frontend/scripts/agent-*-trace-*.mjs`、`deploy/docker/compose.audit*.yaml`） | **精简删除历史流水账**，仅将 CI 仍在消费的回归夹具（如 `complex-cases.json` 与 3 个 `*.test.mjs`）迁入规范目录 `tests/evals/` | 整体移入 `archive/trace-observability/` 保留只读归档 |
| **D3** | **Docker 与发布目标定位** | **Docker Compose 作为主运行/部署方式**（支持源码全量构建 + 可选快编目标 + Linux/Docker Desktop 兼容），同时保留 `.github/workflows/pages.yml` 纯前端静态发布；升级时**平滑保留现有 `agent/.data/` 用户数据** | 废弃 GitHub Pages，或全新清空 `agent/.data/` 重建 |
| **D4** | **C++ / WASM 引擎 (`engine.cpp` 7,361 行) 重构深度** | **纳入本轮重构（Phase 5）**，按职责拆分为 6–7 个 `.cpp` 编译单元，并通过 Docker Emscripten 阶段验证编译与生产守卫矩阵 | 本轮冻结 C++，仅重构前端、后端、Docker 与文档 |

---

## 三、供下游 Agent 遵循的统一执行纪律

在把每个工作包交由其他 agent 执行时，请在 prompt 中固定附带以下守则：

1. **一包一提交（Atomic WP）**：每个 `WP-xx` 独立完成、独立验证、独立 commit；禁止顺手修改其他 WP 范围的代码或做全局格式化。
2. **上游边界红线**：禁止删除或破坏 `src/`、`Libraries/` 中 OpenVSP 上游桌面能力；`web/frontend/src/python/python/packages/`必须与 `src/python_api/packages/` 逐字节一致（由 `check-native-modules.mjs` 守卫）。
3. **生成文件禁手改**：修改 `VSP_Geom_API.h` 后必须运行 `python3 web/wasm/engine/gen_live_api.py` 和 `audit_live_api.py`，禁止手改 `live_api_table.{inc,py}`。
4. **先表征后删改**：任何行为重构前先补齐或跑通回归测试；迁移所有调用方后再删除旧代码。
5. **保护用户数据**：绝不在测试或清理脚本中直接覆盖/删除 `agent/.data/agent.db`；测试一律使用临时目录 `tmp_path` 或独立 Compose project + 临时数据目录。
6. **标准验证门禁（每完成一个 WP 必跑）**：
   - 前端改动：`cd web/frontend && npm run typecheck && npm run check:cycles && npm run lint && npm test`
   - 后端改动：`cd agent/backend && uv run --extra dev pytest -q`（引入 ruff 后加 `ruff check`）
   - Python 桥改动：`python3 web/wasm/engine/audit_live_api.py` + `cd web/frontend && npm run test:python-live`
   - Docker 改动：`docker compose config -q` + `docker compose build` + 端到端健康与同源冒烟验证

---

## 四、分阶段详细重构路线图（8 个阶段 / 24 个原子工作包）

```mermaid
flowchart TD
    P0["Phase 0: 工作区清理与规范 (WP-01~02)"] --> P1["Phase 1: 线上 Bug 与稳定性修复 (WP-03~07)"]
    P1 --> P2["Phase 2: 清理废弃/遗留代码与脚本 (WP-08~10)"]
    P2 --> P3["Phase 3: Frontend 结构重构 (WP-11~15)"]
    P2 --> P4["Phase 4: Backend 结构重构 (WP-16~18)"]
    P2 --> P5["Phase 5: WASM 引擎模块化 (WP-19, 按 D4)"]
    P3 --> P6["Phase 6: Docker 架构升级与实机部署 (WP-20~22)"]
    P4 --> P6
    P5 --> P6
    P6 --> P7["Phase 7: 文档体系重构与校对 (WP-23~24)"]
```

> **并行提示**：Phase 3（Frontend）、Phase 4（Backend）、Phase 5（WASM C++）在 Phase 2 完成后**路径互不重叠**，可派发 3 个 agent 并行推进！

---

### Phase 0：工作区卫生与运行环境归一化

#### `WP-01` 清理本地构建垃圾、重复环境与异常文件权限
- **目标**：消除本地目录污染、重复虚拟环境与受追踪文件的异常 `0600` 权限。
- **涉及范围**：
  - 清理未追踪本地垃圾：`/home/togo/WebVSP/agent-build-parameter.log`、`web/frontend/build-*.log`、根目录空壳 `node_modules/`、`agent/backend/node_modules/`、过时 `agent/.venv/`（统一保留 `agent/backend/.venv` 由 `uv` 管理）、废弃 `web/frontend/public/wasm/vsp_p1_analysis.{js,wasm}`（11MB）、`docs/trace-observability/__pycache__/`、`web/frontend/src/python/python/**/__pycache__/`。
  - 修复权限：将 `deploy/docker/` 中权限为 `0600` 的受追踪文件统一修正为 `0644`。
  - 补全 [.gitignore](../.gitignore) 与 [.dockerignore](../.dockerignore)（补充 `web/frontend/*.log`、`**/.vitest-cache/`）。
  - 清理本机 6 个已退出历史审计容器（`webvsp-scripted-audit-*`、`webvsp-prod-audit-*`、`webvsp-real-audit-*`），**保留**当前运行中的 `webvsp-local`。
- **验收**：`git status` 干净；无多余 `*.log`、重复 `.venv` 或 `0600` 源码文件；前后端基线测试全绿。

#### `WP-02` 修复 `builtin-skills` 磁盘目录泄漏
- **目标**：修复 [skill_registry.py](../agent/backend/app/agent3/skill_registry.py)（原 `skills.py:74-99`）每次版本更新只增不删导致 `agent/.data/builtin-skills/` 无限膨胀的问题。
- **改动细则**：
  - `ensure_builtin_skills()` 发布新版本后，扫描 `target_root`，删除既非当前激活 digest、也未被任何未结束 run/历史启用记录引用的旧 `<name>-<digest>` 目录（保留安全兜底，不误删自定义路径）。
  - 新增单测覆盖：技能内容变更重启后旧目录被回收，当前启用目录保留。
- **验收**：`pytest -q agent/backend/tests/test_agent3_skills.py` 通过。

---

### Phase 1：高优先级 Bug 与稳定性修复（只修缺陷，不做大规模搬移）

#### `WP-03` 修复 `write_work_file` 字段错配与 `/python` 忽略超时参数（G-17）
- **目标**：消除两个已确认的功能 Bug。
- **涉及文件**：
  - [agent/backend/app/agent3/tools_impl.py](../agent/backend/app/agent3/tools_impl.py)（约第 138 行）
  - [web/frontend/src/agent/bridge.ts](../web/frontend/src/agent/bridge.ts)（约第 120-123 行）
  - [agent/backend/app/api/main.py](../agent/backend/app/api/main.py)（约第 735-751 行）
  - `agent/backend/app/tools/registry.py`（已在本轮删除）
- **改动细则**：
  - 统一 `write_work_file` 协议字段（建议统一为 `base64` 或在消费端/生产端对齐并补端到端契约单测，同时校验路径必须在 `/work` 内，防止路径穿越）。
  - `run_python` 透传 `body.timeout_s` 到 `host.call("run_python", ..., timeout=body.timeout_s)`，补充超时透传单测。
- **验收**：前后端单测全绿，新增回归测试证明 `write_work_file` 可真实解码写入且 `timeout_s` 生效。

#### `WP-04` 修复后端 CORS 硬编码与配置化
- **目标**：消除 [main.py:676-682](../agent/backend/app/api/main.py:676-682) 中硬编码旧端口 `5191`/`4175` 的问题。
- **涉及文件**：[agent/backend/app/config.py](../agent/backend/app/config.py)、[agent/backend/app/api/main.py](../agent/backend/app/api/main.py)。
- **改动细则**：
  - 在 `config.py` 读取 `WEBVSP_AGENT_CORS_ORIGINS`（逗号分隔），默认允许本机常规开发端口 `http://127.0.0.1:5173,http://localhost:5173,http://127.0.0.1:4173,http://localhost:4173,http://127.0.0.1:8090,http://localhost:8090`。
  - 补充 `test_config.py` 与 FastAPI CORS 预检单测。
- **验收**：`pytest -q` 全绿。

#### `WP-05` 消除 SQLite 破坏性 `DROP TABLE` 并建立安全迁移机制（G-13）
- **目标**：彻底移除 [sqlite_store.py:216-222](../agent/backend/app/store/sqlite_store.py:216-222) 在版本号落后时直接删表的危险行为。
- **涉及文件**：[agent/backend/app/store/sqlite_store.py](../agent/backend/app/store/sqlite_store.py)、[agent/backend/app/agent3/store.py](../agent/backend/app/agent3/store.py)。
- **改动细则**：
  - 建立显式增量迁移表（`MIGRATIONS: dict[int, Callable]`）：仅对空库执行全量 `SCHEMA`；对已有旧版本库先自动备份为 `agent.db.bak-<timestamp>` 再顺序执行幂等迁移；对未知更高版本库报错拒绝启动（fail-closed，防止旧代码写坏新库）。
  - 为 `sqlite_store` 和 `agent3/store` 统一 SQLite 连接 pragma（`WAL`、`foreign_keys=ON`、`busy_timeout=10000`）。
  - 补充数据库升级/降级保护单测。
- **验收**：`pytest -q` 全绿，验证旧版本样例 DB 升级后数据零丢失。

#### `WP-06` 补齐后端 Lifespan 优雅停机与资源回收（G-12）
- **目标**：避免容器 `SIGTERM` 退出时 SQLite 锁残留、后台线程泄漏与断连异常。
- **涉及文件**：[agent/backend/app/api/main.py](../agent/backend/app/api/main.py)、[agent/backend/app/tasks/runner.py](../agent/backend/app/tasks/runner.py)、[agent/backend/app/agent3/runs.py](../agent/backend/app/agent3/runs.py)。
- **改动细则**：
  - 为 `AppState` 增加 `close()` 方法，在 FastAPI `lifespan` `yield` 之后依次：停止 `RunService` 接收新任务并通知取消、停止 `TaskRunner` 工作线程（带超时 join）、断开 `HostRegistry` 连接、关闭 `a3checkpointer` 持有的 SQLite 连接。
  - 增加启动→提交任务→关闭→重启恢复的生命周期集成测试。
- **验收**：`pytest -q` 全绿，无残留后台线程警告。

#### `WP-07` 对齐 Agent3 SSE 与历史事件契约 + 清理 Workspace 重复 Checkpoint（G-08, G-09）
- **目标**：收尾既有架构治理池中最关键的两个运行一致性问题。
- **涉及文件**：
  - [agent/backend/app/agent3/api.py](../agent/backend/app/agent3/api.py)、[agent/backend/app/agent3/models.py](../agent/backend/app/agent3/models.py)
  - [agentStore.ts](../web/frontend/src/domain/agent/agentStore.ts)、[projectConversationTurns.ts](../web/frontend/src/domain/projection/projectConversationTurns.ts)（历史 `Workbench.tsx` / `transcript.ts` 已在 Studio v4.1 迁移）
  - [web/frontend/src/api/workspaceFiles.ts](../web/frontend/src/api/workspaceFiles.ts)、[web/frontend/src/api/wasmEngine.ts](../web/frontend/src/api/wasmEngine.ts)
- **改动细则**：
  - 在共享契约中明确列出所有 SSE 事件类型，确保实时流、断线重连、刷新重放三者行为完全一致，且向后兼容旧数据库事件行。
  - 先编写表征测试覆盖 `engineDeletePath` 首次持久化失败的场景，明确 `deleteWorkspaceFile` 的持久化责任边界，消除无意义的二次 `persistWorkspaceNow()`。
- **验收**：前后端单测全绿，含 SSE 重连去重与首次 checkpoint 失败回归测试。

---

### Phase 2：删除无用、过时、冗余的代码、脚本与历史垃圾

#### `WP-08` 清理后端遗留 Phase 0–2 流程代码（受决策 **D1** 门控）
- **目标**：移除已无 UI 消费的旧代设计流程，让后端架构回归单一清晰主线（Agent 3.0）。
- **改动细则（按 D1 推荐方案）**：
  - 将 Agent3 仍在使用的纯工程计算模块迁移至 `agent/backend/app/engineering/`：
    - `app/skills/requirements/units.py` → `app/engineering/units.py`
    - `app/skills/sizing/sizing.py` → `app/engineering/sizing.py`
    - `app/skills/performance/performance.py` → `app/engineering/performance.py`
  - 删除无调用方的遗留模块：`app/skills/concepts/`、`app/skills/design/`、`app/skills/geometry/`、`app/skills/requirements/{analyze,extract,llm_extract}.py`、`app/tools/{registry,analysis}.py`（若 `/api/projects/{id}/python` 保留，改用轻量直接 host 调用）。
  - 从 `app/api/main.py` 删除已废弃的 Phase 0–2 路由与 `run_design`/`run_geometry_build`/`run_vspaero`/`run_performance`/`resume_design`/`constraint_summary` 方法（包括第 996 行重复的 `concept_id` 校验），同步清理对应的仅测遗留端点的旧测试文件（如 `test_phase0.py`、`test_phase1_requirements.py`、`test_phase2_sizing.py`、`test_concept_api.py`、`test_concepts.py`、`test_geometry.py`、`test_llm_requirements.py`、`test_tools.py`、`test_analysis_tools.py`，保留 `test_sizing` / `test_performance` / `test_constraints` 有效数学测试）。
  - 清理 [web/frontend/src/agent/bridge.ts](../web/frontend/src/agent/bridge.ts) 中 `PRELUDE` 不再被任何端调用的旧 RPC 分支（`set_wing_sections`、`set_xsec_size`、`set_named_parm`、`parm_index`、`set_parms_by_id`、`query_params`、`set_geom_parm`）。
- **验收**：全仓库 grep 确认零残留引用；前后端单测与类型检查全绿。

#### `WP-09` 统一前端 Agent HTTP 客户端并清理废弃类型（G-14）
- **目标**：消除 [agent/api.ts](../web/frontend/src/agent/api.ts) 与 [agent/workbench/api3.ts](../web/frontend/src/agent/workbench/api3.ts) 之间重复的 `request()`/错误解析逻辑，删去 175 行僵尸类型。
- **改动细则**：
  - 提取统一底层传输模块 `web/frontend/src/agent/httpClient.ts`（统一 JSON/FormData 请求、错误解包、结构化错误类型、`agentBase()` 解析）。
  - 删除 `agent/api.ts` 中所有无调用方的遗留接口（`Quantity`, `Requirements`, `Concept`, `Approval`, `ConstraintStatus`, `SizingResult`, `ConceptComparison`, `PerformanceResult`, `ConstraintRow`, `ConstraintSummary` 等），精简 `ProjectState` 仅保留当前 UI 使用字段。
  - 修复 `isolatedSweep.ts:72` 重复类型字面量 `'ghost_panel_redirect'`。
- **验收**：`npm run typecheck && npm run check:cycles && npm run lint && npm test` 全绿。

#### `WP-10` 整治 `web/frontend/scripts/`（71 个文件）与 `docs/trace-observability/`（32 个文件）（受决策 **D2** 门控）
- **目标**：把混乱堆放的脚本与历史审计材料按「构建 / CI 测试 / 浏览器检查 / 废弃清理」清晰分类。
- **改动细则（按 D2 推荐方案）**：
  - `web/frontend/scripts/` 按用途分层：
    - `web/frontend/scripts/build/`：`check-native-modules.mjs`、`copy-pyodide.mjs`、`check-module-cycles.mjs`（更新 `package.json`）。
    - `web/frontend/tests/python-live/`：移入全部 18 个 `test-live-*.py` 与 `test-native-*.py`，并在 `package.json` 新增 `test:python-live` 脚本。
    - `web/frontend/scripts/e2e/`：保留核心端到端浏览器检查脚本（`workspace-*.mjs`、`design-browser-check.mjs`、`geom-browser-check.mjs`、`isolated-sweep-browser-check.mjs`、`wing-parameter-browser-check.mjs`、`fea-default-browser-check.mjs`、`scripting-shims-browser-check.mjs`、`optional-packages-browser-check.mjs`、`run-examples.mjs`、`examples/`）。
    - 将 CI 仍在使用的评测单测（`agent-audit-evidence*.mjs`、`agent-complex-judge*.mjs`、`agent-real-preflight*.mjs`）与 `complex-cases.json` 统一迁至 `agent/evals/` 并同步更新 `.github/workflows/agent-regression.yml`。
    - 删除一次性历史实验/彩排脚本（`demo-rehearsal.mjs`、`simple-delta-prompt-check.mjs`、`manual-*.py`、`agent-ab/c/d-trace-check.mjs`、`agent-trace-save-pilot.mjs`、`agent-candidate-save-trace-check.mjs` 等）以及 `docs/trace-observability/` 下过时过程文档与假 Provider（若 D2 选归档，则统一移至 `docs/archive/trace-observability/`）。
- **验收**：`package.json` 所有脚本、`npm test`、Python live 测试与 CI workflow 路径全部通过。

---

### Phase 3：Frontend 结构重构（消除巨型文件与坏味道）

#### `WP-11` 重命名原型遗留目录 `dualWasmProbe/` → `python/`
- **目标**：消除最具误导性的原型命名，让目录结构名副其实。
- **涉及文件**：
  - `web/frontend/src/dualWasmProbe/` → `web/frontend/src/python/`
  - `syncProbe.ts` → `pythonBridge.ts`，`syncWorker.ts` → `pythonWorker.ts`
  - 同步更新：[gen_live_api.py](../web/wasm/engine/gen_live_api.py)、[gen_enums.py](../web/wasm/engine/gen_enums.py)、[audit_live_api.py](../web/wasm/engine/audit_live_api.py)、`check-native-modules.mjs`、所有 `test-live-*.py`、所有 TS 导入、`AGENTS.md`。
- **验收**：全仓库无生产导入 `dualWasmProbe` 残留（保留查询参数兼容别名）（除历史 changelog）；`audit_live_api.py` + `test-live-*.py` + `npm run build` + `npm test` 全绿。

#### `WP-12` 拆分巨型模块 `isolatedSweep.ts`（1,624 行）
- **目标**：按 5 种隔离作业职责清晰拆分为高内聚子模块。
- **目标目录结构**（`web/frontend/src/agent/isolated/`）：
  - `types.ts`：所有请求/响应/设计操作类型定义
  - `workerPool.ts`：隔离 Worker 生命周期、超时、取消、资产路径与消息编解码
  - `sweepRunner.ts`：VSPAERO 迎角扫描运行与残差/极曲线解析
  - `designRunner.ts`：候选几何编辑、参数回读、翼面平面测量与告警
  - `inspectRunner.ts`：几何/参数/分析设置批量检查
  - `previewRunner.ts`：候选网格预览与空白基线生成
  - `index.ts`：统一导出门面（保持外部调用签名兼容）
- **验收**：单文件不超过 ~350 行；`npm run typecheck && npm run check:cycles && npm run lint && npm test` 全绿。

#### `WP-13` 重构 `AgentWorkbench`（899 行）并消除 `any` 与状态膨胀
- **目标**：拆分原 `Workbench.tsx`（现由 [CopilotPanel.tsx](../web/frontend/src/features/copilot/CopilotPanel.tsx) 与 [agentStore.ts](../web/frontend/src/domain/agent/agentStore.ts) 承接），消除 ~25 个平铺 `useState` 与 `any[]` 类型漏洞。
- **目标结构**（`web/frontend/src/agent/workbench/`）：
  - `useAgentThread.ts`：封装线程切换、SSE 订阅、游标管理、发送幂等与重连逻辑
  - `ThreadHeader.tsx`：线程切换/重命名/删除/状态栏
  - `ChatPanel.tsx`：消息流、工具卡片、审批卡、问题轮播、底部滚动与输入框
  - `ResourcePanel.tsx`：知识库 / 技能 / 资产 / 记忆 / 模型配置标签页（全部替换为强类型接口，零 `any`）
  - `ActivityPanel.tsx`：事件筛选、校验报告与用量统计
  - `Workbench.tsx`：薄组合壳（< 200 行）
- **验收**：`Workbench.tsx` 无 `any`；`npm run typecheck && npm run check:cycles && npm run lint && npm test` 全绿。

#### `WP-14` 拆解核心大文件（`Viewport.tsx`、`wasmEngine.ts`、`Widgets.tsx`、`WorkspacePanel.tsx`）
- **目标**：把前端剩余 4 个 700–1,070 行巨型文件按单一职责拆分，不改变任何渲染与交互行为。
- **拆分方案**：
  - `viewport/`：`Viewport.tsx`（1,072 行）拆出 `GeomMesh.tsx`、`Overlay.tsx`、`MoveGizmo.tsx`、`GroundGrid.tsx`、`PaneCanvas.tsx`。
  - `api/wasmEngine/`：`wasmEngine.ts`（827 行）拆出 `moduleLoader.ts`、`requestBridge.ts`、`workspaceFs.ts`、`programRunner.ts`、`index.ts`（保留 `wasmEngine.ts` re-export 或统一迁移调用方）。
  - `mirror/widgets/`：`Widgets.tsx`（870 行）按控件族拆出 `Inputs.tsx`、`Selectors.tsx`、`Containers.tsx`、`ListsAndTables.tsx`、`index.tsx`。
  - `workspace/`：`WorkspacePanel.tsx`（711 行）拆出 `FileRow.tsx`、`ContextMenu.tsx`、`Breadcrumbs.tsx`、`useWorkspaceSelection.ts`。
- **验收**：无新增循环依赖（`npm run check:cycles`）；`npm run typecheck && npm run lint && npm test && npm run build` 全绿。

#### `WP-15` 梳理 CSS 所有权（G-15）
- **目标**：拆解 [src/index.css](../web/frontend/src/index.css)（781 行）中混杂的全局样式、FLTK 镜像控件样式、3D 视口样式与顶栏样式。
- **改动细则**：
  - 拆分为 `styles/tokens.css`、`styles/base.css`、`mirror/mirror.css`、`viewport/viewport.css`、`styles/topbar.css`，严格保留原有 FLTK 像素布局、主题变量与 `.m-image` 滤镜（确保 `AXIS_BACKGROUND` 匹配）。
- **验收**：生产构建 CSS 正常产出；样式类名零丢失；视觉对比无回归。

---

### Phase 4：Backend 结构重构与质量门禁升级

#### `WP-16` 拆分 `app/api/main.py` 并引入清晰组装层
- **目标**：将 [main.py](../agent/backend/app/api/main.py) 拆解为清晰的分层架构，单文件控制在 250 行以内。
- **目标结构**：
  - `app/bootstrap.py`：`AppState`（服务组装与 `close()` 生命周期管理）
  - `app/api/routers/health.py`：`/api/health`、`/api/agent/model`
  - `app/api/routers/host_ws.py`：`/ws/host`、`/api/host/call`、`/api/host/disconnect`
  - `app/api/routers/projects.py`：`/api/projects` CRUD 与任务查询
  - `app/api/routers/artifacts.py`：`/api/artifacts/{id}` 与 `/raw`
  - `app/api/main.py`：仅保留 `create_app()`、CORS、Lifespan 与路由注册（< 120 行）
- **验收**：`pytest -q` 全绿。

#### `WP-17` 拆解 `agent3/` 四个巨型模块
- **目标**：拆分 `design_tools.py`（1,504 行）、`engineering_tools.py`（1,240 行）、`agent3/api.py`（863 行）、`agent3/store.py`（789 行）。
- **拆分方案**：
  - `app/agent3/design/`：`schemas.py`、`operations.py`、`comparison.py`、`tools.py`（原 `design_tools.py` 保留薄兼容导入或全部迁移）。
  - `app/agent3/engineering/` 包含检查与报告，原生分析位于 `app/agent3/design/analysis_tool.py`。
  - `app/agent3/routes/`：`threads.py`（会话/轮次/SSE/审批/问题）、`resources.py`（知识库/技能/资产/记忆/上传）、`provider.py`（模型配置/用量/校验/报告），由 `agent3/api.py` 聚合。
  - `app/agent3/persistence/`：按聚合拆出 `threads_repo.py`、`resources_repo.py`、`audit_repo.py`，统一复用 `store.py` 的连接与事务管理。
- **验收**：`pytest -q` 全绿，且静态检查确认 backend 保持 0 循环依赖。

#### `WP-18` 引入 Python 静态检查（Ruff）并补全 CI 门禁
- **目标**：统一后端代码规范，并将此前漏跑的 Python 桥主机测试与审计脚本正式纳入 CI。
- **涉及文件**：[agent/backend/pyproject.toml](../agent/backend/pyproject.toml)、[.github/workflows/agent-regression.yml](../.github/workflows/agent-regression.yml)。
- **改动细则**：
  - 在 `pyproject.toml` 配置 `[tool.ruff]` 规则并加入 `dev` 依赖；修复现有 ruff 告警。
  - 在 `.github/workflows/agent-regression.yml` 中增加：
    1. `uv run --locked --extra dev ruff check app tests`
    2. `python3 web/wasm/engine/audit_live_api.py`
    3. 全部 `test-live-*.py` / `test-native-*.py` 主机单测
    4. `docker compose config -q` 配置语法校验
- **验收**：本地模拟运行 CI 全部步骤零错误通过。

---

### Phase 5：WASM C++ 引擎模块化（受决策 **D4** 门控）

#### `WP-19` 拆分 7,361 行单体 `web/wasm/engine/engine.cpp`
- **目标**：将单体 `engine.cpp` 拆解为清晰可维护的 C++ 模块，不改变任何导出的 Emscripten ABI、VSPM 二进制格式或守卫语义。
- **目标结构**（`web/wasm/engine/`）：
  - `engine_state.h`：共享互斥锁、任务队列、状态声明
  - `mesh_vspm.cpp`：网格提取、TagSurfaces 与 VSPM 二进制打包
  - `model_watcher.cpp`：指纹计算、变更监听与 `model_changed` 推送
  - `live_api_bridge.cpp`：`live_api_table.inc` 分发与 JSON 编解码
  - `modeling_ops.cpp`：guarded 写操作、几何查询、参数批量读写
  - `test_hooks.cpp`：非生产构建才启用的测试注入桩（受 `WEBVSP_PRODUCTION_BUILD` 守卫）
  - `engine.cpp`：`main()` 线程循环、调度路由与 Emscripten `EMSCRIPTEN_BINDINGS`
  - 更新 [web/wasm/engine/CMakeLists.txt](../web/wasm/engine/CMakeLists.txt) 与 [web/wasm/tests/production_guard/](../web/wasm/tests/production_guard/)。
- **验收**：
  - 运行 `cmake -DCMAKE_CXX_COMPILER=c++ -P web/wasm/tests/production_guard/run.cmake` 全部通过；
  - 通过 Docker `engine` 阶段（或本机 emsdk）完整编译 `vsp_wasm`, `vspaero`, `vsploads` 并运行 `smoke` 测试通过。

---

### Phase 6：Docker 架构重构、生产加固与本机部署上线

#### `WP-20` 重构 `Dockerfile` 与 `deploy/docker/agent.Dockerfile`（缓存优化 + 锁文件 + 安全）
- **目标**：彻底解决构建缓慢、缓存频繁失效、依赖未锁定问题。
- **改动细则**：
  - **优化 [Dockerfile](../Dockerfile)**：
    1. 拆细 COPY 顺序：先仅 `COPY Libraries/ Libraries/`、`COPY src/cmake/VSP_Version.cmake src/cmake/`、`COPY web/wasm/toolchain.cmake web/wasm/build_wasm.ps1 web/wasm/`、`COPY web/wasm/fltk/ web/wasm/fltk/`，执行 `-Stage libs` 与 `-Stage fltk`；**之后**再 `COPY src/ src/` 和 `web/wasm/engine/` 执行 `-Stage vsp` → 改动 OpenVSP/引擎 C++ 时 `libs` 与 `fltk` 层 100% 命中缓存！
    2. `frontend` 阶段改为先 `npm ci` + `COPY` 代码与 Python 源码 + 校验全部 6 个 WASM 文件后构建。
    3. 可选增加 `runtime-prebuilt` target（替代孤立的 `prebuilt-web.Dockerfile`，按构建参数/target 复用同一份镜像定义与检查逻辑）。
  - **优化 [deploy/docker/agent.Dockerfile](../deploy/docker/agent.Dockerfile)**：
    1. 使用官方 `uv` 镜像拷贝 `uv` 二进制，先仅 `COPY agent/backend/pyproject.toml agent/backend/uv.lock ./` 并 `uv sync --frozen --no-dev --no-install-project`（带 BuildKit cache mount），**再** `COPY agent/backend/app/` 与 `agent/skills/` 并安装项目本身 → 改动业务 Python 代码重构镜像仅需 **2–3 秒**，且依赖与 `uv.lock` 100% 一致！
    2. 正确设置权限与非 root 默认运行支持，保留健壮 `HEALTHCHECK`。
- **验收**：分别验证 `docker build --target runtime`（全量/增量）与 `docker build -f deploy/docker/agent.Dockerfile` 成功，并实测修改 1 行 Python / 1 行 TS 的增量构建耗时。

#### `WP-21` 重构 `compose.yaml`、`nginx.conf` 与环境配置模板
- **目标**：修复环境变量覆盖 Bug、补齐 Linux Docker 宿主机连通性、优化 Nginx 缓存与长连接超时、清理杂乱的覆盖文件。
- **改动细则**：
  - **重构 [compose.yaml](../compose.yaml)**：
    1. 修复 `env_file` 优先级 Bug：不再在 `environment:` 中用 `${VAR:-硬编码默认值}` 强行覆盖 `agent/.env` 中的 `WEBVSP_AGENT_LLM_BASE_URL`、`WEBVSP_EMBED_BASE_URL`、`WEBVSP_AGENT_REASONING_EFFORT`；仅透传明确指定的宿主变量或容器路径变量（`WEBVSP_AGENT_HOME=/data`），默认值归口到应用 `config.py` 与示例 env 文件。
    2. 添加 `extra_hosts: ["host.docker.internal:host-gateway"]`，原生 Linux Docker 与 Docker Desktop 均可无缝访问宿主机 Ollama。
    3. 配置结构化日志轮转（`logging: json-file`, `max-size: 10m`, `max-file: 3`）、合理的 `stop_grace_period: 20s`（配合 `WP-06` 优雅停机）。
    4. 新增仓库根目录 `.env.example` 与 `agent/.env.example`（仅含占位符，无任何密钥）。
    5. 清理 `deploy/docker/` 中已废弃的临时实验覆盖文件（`compose.audit-c.yaml`、`compose.audit-d.yaml`、`langsmith-audit.yaml` 等；保留规范化的可选 profile 或 `compose.dev.yaml`）。
  - **重构 [deploy/docker/nginx.conf](../deploy/docker/nginx.conf)**：
    1. 精细化缓存策略：`index.html` 与 `coi-sw.js` 保持 `no-cache`；Vite 内容哈希目录 `/assets/` 设置 `public, max-age=31536000, immutable`；`/wasm/` 与 `/pyodide/` 设置 `public, max-age=3600, must-revalidate`（所有 location 块继承或显式携带 COOP/COEP/CORP 隔离头，避免 Nginx `add_header` 继承陷阱！）。
    2. 对齐超时：`/ws/host` 设置 `proxy_read_timeout 960s`、`proxy_send_timeout 960s`（大于 Uvicorn `--ws-ping-timeout 900`）；`/api/` 保留 `proxy_buffering off`（保障 SSE 流式输出）及合理超时。
    3. 补充 `X-Frame-Options: SAMEORIGIN`、`Referrer-Policy: no-referrer` 等基础安全头。
- **验收**：`docker compose config -q` 通过；验证所有响应（`/`, `/assets/*`, `/wasm/vsp.wasm`, `/api/health`, `/ws/host`）均携带完整 COOP/COEP/CORP 头。

#### `WP-22` Docker 实机构建、部署切换与端到端冒烟验证
- **目标**：将重构后的代码在当前机器通过 Docker Compose 正式构建、启动并完整验证。
- **执行步骤**：
  1. 备份当前 `agent/.data/agent.db` 到宿主机安全备份路径（如 `~/.local/state/webvsp/backups/`）。
  2. 停止旧的 `webvsp-local` 容器（避免双写 SQLite）。
  3. 执行 `docker compose build` 与 `docker compose up -d --wait`。
  4. 新增可复用的自动化部署冒烟脚本 `deploy/docker/smoke.sh`，验证：
     - `GET /healthz` → `200 ok`
     - `GET /api/health` → `200 {"status":"ok",...}`
     - `HEAD /wasm/vsp.wasm` / `vspaero.wasm` / `vsploads.wasm` → `application/wasm` + COOP/COEP/CORP 头齐全
     - `HEAD /assets/*.js` → 命中 `immutable` 缓存且 COOP/COEP/CORP 头不丢失
     - 无头浏览器（或 Playwright）打开 `http://127.0.0.1:8090`，确认 `crossOriginIsolated === true`、OpenVSP 引擎就绪、`/ws/host` 连接后 `/api/health` 返回 `host: true`、Python 控制台可执行 `vsp.AddGeom('WING')`、Agent 线程接口可用。
- **验收**：`docker compose ps` 双服务 `healthy`，`deploy/docker/smoke.sh` 全部通过，容器日志无报错。

---

### Phase 7：文档彻底整理与去重

#### `WP-23` 重写并同步 6 份核心权威文档
- **目标**：每类主题只保留一份权威文档，所有路径、命令、变量名、架构图与重构后代码 100% 一致。
- **更新清单**：
  1. [README.md](../README.md)：清晰项目定位、功能清单、Docker 一键启动指南、文档导航索引。
  2. [AGENTS.md](../AGENTS.md)：精简并更新目录树（反映 `python/`、`agent/isolated/`、拆分后的前后端结构）、补充 Linux/Docker 开发与测试命令、删除过时描述。
  3. [deploy/docker/README.md](../deploy/docker/README.md)：重写为干净的运维部署手册（环境变量表、`.env.example` 说明、Ollama 连通配置、升级/回滚/备份、冒烟验证），移除 11-28/29 临时审计流水账。
  4. [agent/backend/README.md](../agent/backend/README.md)：修正 `../.venv` → `uv sync --extra dev`、`uv run pytest`、`ruff check`，同步当前架构与 API 概览。
  5. [web/README.md](../web/README.md) & `web/frontend/src/python/README.md`：更新目录结构、脚本路径与测试入口。
  6. [agent/docs/agent3.md](../agent/docs/agent3.md)：同步重构后的模块路径与工具/事件契约。
- **验收**：人工通读校验 + 链接检查无死链。

#### `WP-24` 清理过时文档与治理收尾
- **目标**：移除不再反映现状的冗余/临时文档，建立文档防漂移机制。
- **改动细则**：
  - 关闭或更新 [docs/architecture/](../docs/architecture/README.md) 中已完成的 `G-01` ~ `G-17` 任务池；合并精简 `map.md` / `decisions.md`，避免与 `AGENTS.md` 双头维护。
  - 删除或归档过时的历史审查快照 [agent/docs/concept-design-agent-review.zh-CN.md](trace-observability/README.md)，梳理 [web/MODELING_API.md](../web/MODELING_API.md) 与 `src/modeling/*.md` 的重复内容。
  - 增加轻量 Markdown 站内链接校验脚本（接入 CI），防止后续重构再引入死链。
- **验收**：所有受追踪 Markdown 文件站内链接 100% 可达；全仓库 CI 检查全绿。

---

## 五、工作包总览与派发顺序表

| 阶段 | WP | 核心主题 | 预估风险 | 可否并行 | 依赖 |
|---|---|---|---|---|---|
| Phase 0 | `WP-01` | 清理本地垃圾、重复 venv/node_modules、文件权限 | 低 | 独立 | 无 |
| Phase 0 | `WP-02` | 修复 `builtin-skills` 磁盘目录泄漏 | 低 | 与 WP-01 并行 | 无 |
| Phase 1 | `WP-03` | 修复 `write_work_file` 协议错配 & `/python` 超时忽略 | 低 | 独立 | 无 |
| Phase 1 | `WP-04` | 修复后端 CORS 硬编码并环境变量化 | 低 | 与 WP-03 并行 | 无 |
| Phase 1 | `WP-05` | 替换破坏性 `DROP TABLE` 为安全备份+增量迁移 | 中 | 与 WP-03 并行 | 无 |
| Phase 1 | `WP-06` | 补齐 FastAPI Lifespan 优雅停机与连接/线程回收 | 中 | 建议在 WP-05 后 | WP-05 |
| Phase 1 | `WP-07` | 对齐 Agent3 SSE/历史事件 + 清理 Workspace 重复 checkpoint | 中 | 独立 | 无 |
| Phase 2 | `WP-08` | 删除遗留 Phase 0–2 后端代码与旧 RPC（**需 D1**） | 中 | 独立 | WP-03, WP-06 |
| Phase 2 | `WP-09` | 统一前端 Agent HTTP 客户端、删废弃类型 | 低 | 与 WP-08 并行 | WP-07 |
| Phase 2 | `WP-10` | 整理 `scripts/`（71 个）与 `trace-observability/`（**需 D2**） | 低 | 与 WP-08 并行 | 无 |
| Phase 3 | `WP-11` | 重命名 `dualWasmProbe/` → `python/` | 中 | Frontend 主线 | WP-10 |
| Phase 3 | `WP-12` | 拆分 `isolatedSweep.ts`（1,624 行） | 中 | 与 WP-13 并行 | WP-09 |
| Phase 3 | `WP-13` | 拆分 `Workbench.tsx`（899 行）并去 `any` | 中 | 与 WP-12 并行 | WP-07, WP-09 |
| Phase 3 | `WP-14` | 拆分 `Viewport`/`wasmEngine`/`Widgets`/`WorkspacePanel` | 中高 | 建议子包顺序做 | WP-11 |
| Phase 3 | `WP-15` | 拆分 `index.css`（781 行）按模块就近归属 | 低 | 与 WP-12~14 后置 | WP-14 |
| Phase 4 | `WP-16` | 拆分 `app/api/main.py` 为多路由 + `bootstrap.py` | 中 | 与 Phase 3 并行 | WP-08 |
| Phase 4 | `WP-17` | 拆分 `agent3/` 四个巨型模块 | 中高 | 与 Phase 3 并行 | WP-16 |
| Phase 4 | `WP-18` | 引入 `ruff` + 将 Python live tests/audit 接入 CI | 低 | Phase 4 收尾 | WP-10, WP-17 |
| Phase 5 | `WP-19` | 拆分 `engine.cpp`（7,361 行）（**需 D4**） | 高 | 与 Phase 3/4 并行 | WP-11 |
| Phase 6 | `WP-20` | 重构 `Dockerfile` & `agent.Dockerfile`（分层缓存+uv.lock） | 中 | Docker 主线 | WP-11, WP-18 |
| Phase 6 | `WP-21` | 修复 `compose.yaml` 环境变量优先级与 `nginx.conf`（**需 D3**） | 中 | 与 WP-20 衔接 | WP-20 |
| Phase 6 | `WP-22` | 实机 Docker 构建、部署切换与 `smoke.sh` 端到端验证 | 中 | Phase 6 验收 | WP-21 |
| Phase 7 | `WP-23` | 重写并同步 6 份核心权威文档 | 低 | 文档主线 | WP-22 |
| Phase 7 | `WP-24` | 清理历史过时文档 + 接入站内死链检查 | 低 | 最终收尾 | WP-23 |
