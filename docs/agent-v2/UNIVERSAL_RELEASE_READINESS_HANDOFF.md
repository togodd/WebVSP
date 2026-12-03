# 通用平台最终收口交接（Stage 0 Phase 3 / 5 / 6）

2026-12-04 · 代码基线 `56a1ebe2` · 本页记录预算释放与确定性熔断、Worker CSP 正反例、临时 Docker 同源验证和真实 provider 金丝雀。平台总体进度见 [平台重构记录](PLATFORM_REBUILD.md)，执行蓝图见 [固定翼执行计划](FIXED_WING_EXECUTION_PLAN.md)。

本次只在工作树修改，未提交、未 push、未合并 `main`，未覆盖线上运行容器，未写入 `agent/.data`。

## Phase 3：结构化失败预算释放与等价确定性熔断

### 实现

- `task_state.py` 新增 `a3_task_failures` 表，按 `task_id + 规范化 failure_key` 记录确定失败次数。等价请求共享计数；显式改变快照、几何集或执行环境仍可形成新的请求键。
- `settle_bundle` 只在调用方给出可验证的已执行数量时释放对应槽位。任务工具、Python、分析和求解器分别结算；未知结果继续保守保留。
- `task_middleware.py` 在 `reserve_bundle` 之前检查失败缓存。同一冻结快照与执行环境已确定失败两次的请求第三次直接返回 `DUPLICATE_FAILURE` 回执，不扣工具/分析/Python/求解器预算，不进入审批。回执带上次原因、`next_action` 和零执行证据。
- `tools.py` 为 `vsp_analyze`、`vsp_trim`、`vsp_study`、`vsp_python` 生成 `execution:<规范化请求>` 键：解析项目内快照引用到内容 SHA-256，合并已由原生 preflight 证实的省略几何集默认值，并保留显式修正后的不同键。
- 零执行释放覆盖 `stage=preflight`、`sandbox_init` 和 `compute_geometry` 中可证明没有启动的组合；其中 preflight/sandbox-init 释放分析、Python 和求解器预留，`compute_geometry` 默认只释放求解器，除非回执给出显式已验证计数。
- `progress_guard.py` 识别连续确定性前置失败，给出修复建议；四个连续无进展工具批次仍会停止本轮。预算提额在连续确定性失败后返回 `BUDGET_REPAIR_REQUIRED`，`needs_approval` 也不会为它打开审批。
- `design/tools.py` 的参数/项目/快照前置拒绝现在带 `stage=preflight`；Phase 4 的空集诊断继续原样传播 `stage=preflight`、`effect_state=no_change`、`solver_launches=0` 和原生集合诊断。
- 顺手修复 `network_mission.py`：仅在电池实际放电时计算 `power_mass_required`，零放电且未配置 `max_c_rate` 不再除零/触发 `TypeError`；正向放电缺 `max_c_rate` 仍给出明确输入错误。回归在 `test_universal_stage2_physics.py`。
- `task_update` 增加边界归一化：兼容部分 provider 把 `stages`/`constraints`/`expected_version` 序列化成 JSON 字符串的行为，归一化后仍逐字段校验，非法字符串仍是 `INVALID_ARGUMENT`。

### 12 次空 Set 3 等价请求回放实测

回归：`tests/test_agent3_fixed_wing_incident.py::test_twelve_equivalent_empty_set_replays_dispatch_twice_and_release_budgets`。每次请求使用独立 run 标识以绕开同 run 回执去重，从而实际经过新的失败熔断路径。

| 指标 | 实测 |
| --- | ---: |
| 等价请求 | 12 |
| 真实派发 | 2 |
| `tool_used` 增量 | 2 |
| `analysis_used` 增量 | 0 |
| `solver_used` 增量 | 0 |
| `python_used` 增量 | 0 |
| 预算提额审批触发 | 0 |
| 第三次起回执 | `DUPLICATE_FAILURE` + 上次原因 + 修复建议 |

证据：[universal-release-phase3-replay.txt](evidence/universal-release-phase3-replay.txt)。定向回归同时覆盖 `test_agent3_tool_budget.py` 和 `test_agent3_progress_guard.py`，共 50 passed。

## Phase 5：失败即拒绝的 Worker CSP

### 实现

- `sandbox.worker.ts` 不再把任意 fetch 异常当作“CSP 已存在”。启动时同时要求：
  1. 一个不在 `connect-src` 白名单内的探针请求失败；
  2. Worker 收到可观测的 `securitypolicyviolation` 事件，且 `effectiveDirective` 包含 `connect-src`；
  3. 一个位于 CSP 白名单内的 Pyodide `pyodide-lock.json` 实际可加载且返回 2xx。
- 探针收到任何 HTTP 响应（包括 404/200）→ `CSP_MISSING`；探针失败但没有 CSP 事件（离线/代理/超时歧义）→ `CSP_UNVERIFIED`；策略存在但 Pyodide 资产不可用 → `CSP_ASSET_UNAVAILABLE`。三种情况都在用户 Python 执行前 fail-closed，并带 `python_executions=0`、`python_usage_verified=true` 和修复建议。
- `pythonSession.ts`、`workerErrors.ts`、`design/context.py` 和 `design/python_tool.py` 透传结构化字段，最后进入 Phase 3 的同一失败回执链路；Agent 可在 Python 不可用时改走声明式 `vsp_design` 路径。
- Nginx 未改 Worker 响应头。`deploy/docker/smoke.sh` 新增 Worker 资产发现、CSP 关键字、COOP/COEP/CORP 和 404 非成功响应继承检查；`browser-smoke.mjs` 新增 CSP 正例、缺失反例和网络歧义反例。

### 浏览器实测

临时 Docker 同源页面 `http://127.0.0.1:8091`，Chromium 1255 无头，证据 [universal-release-browser-smoke.json](evidence/universal-release-browser-smoke.json)。

- 正例：隔离 Python 在 blank 基线上执行 `vsp.AddGeom('WING')`，读回 `geometry_count=1`、stdout `WING`。CSP 存在时探针被拦截并触发 `securitypolicyviolation`，白名单 Pyodide 资产加载成功。
- 反例：Playwright 删除 `sandbox.worker-*.js` 的 CSP 响应头后，请求返回 `CSP_MISSING`，`python_executions=0`，`python_usage_verified=true`，未执行用户脚本。
- 歧义反例：删除 CSP 并中止探针请求后，返回 `CSP_UNVERIFIED`，`python_executions=0`，没有被误放行。
- Worker 实际响应头：`Content-Security-Policy: default-src 'none'; script-src 'unsafe-eval' 'wasm-unsafe-eval' http://127.0.0.1:8091/assets/ http://127.0.0.1:8091/pyodide/; connect-src http://127.0.0.1:8091/pyodide/; worker-src 'none'; base-uri 'none'; form-action 'none'`；同时保留 `Cross-Origin-Opener-Policy: same-origin`、`Cross-Origin-Embedder-Policy: require-corp`、`Cross-Origin-Resource-Policy: same-origin` 和 immutable 缓存。
- HTTP smoke 通过，并验证 404 资产仍继承隔离头：[universal-release-http-smoke.txt](evidence/universal-release-http-smoke.txt)。

## Phase 6：事故评测、临时 Docker 与真实 provider 金丝雀

### 评测用例

`agent/evals/platform-cases.json` 新增 E9：原始固定翼事故 Prompt，带中立用户答复“4 座、MTOW 1,200 kg、巡航 200 km/h、航程 800 km”，要求先确认任务、再建两个可追溯候选、同工况 VLM 比较并报告参考量与残差。`agent-platform-run.mjs` 新增 `answers` 自动答复；`platform_metrics.py` 新增 `require_mission_confirmation`（`question_answered` 必须早于首个构建/求解调用）和 `candidate_comparison`（两份不同 SHA 的保存文件、各自绑定的 `vspaero_sweep`、相同流动/参考量、有限有效系数和逐点残差）。回归：`agent/evals/test_platform_metrics.py::test_e9_two_candidates_require_same_flow_reference_and_residuals`。

### 临时 Docker 同源项目

- 项目：`webvsp-final-check`，端口 `8091`，独立临时 `WEBVSP_AGENT_DATA_DIR`（`/tmp/webvsp-final-check-data.*`），`WEBVSP_AGENT_ENV_FILE=/dev/null`。未触碰 `webvsp-local` 和 `agent/.data`。
- 前端用 `SAME_ORIGIN=1` 和本地已有 8 个 WASM 产物构建，`prebuilt-web.Dockerfile` 打包；Agent 镜像从同一仓库 `agent.Dockerfile` 构建。由于 Docker 到 `files.pythonhosted.org` 的 TLS 超时，临时 Agent 构建使用本机 `pip download` 的锁定 wheelhouse，运行版本与 `uv.lock` 一致；这是临时验证镜像，不改变正式 Docker 构建路径。
- 镜像 digest：Web `sha256:7290c44aba20114db722780321676ae45874c6a8311bda7783448136435996e3`，Agent `sha256:ec1730c25de37a4882996f0413b884d8a97227ef9ecc97e347ade779688a87cb`。[universal-release-image-digests.txt](evidence/universal-release-image-digests.txt)
- Agent 镜像内 `/app/packs`：9 个 Trait、8 个 Blueprint 全部存在。Trait：`hybrid_energy_closure`、`image_reference_alignment`、`low_observable_shaping`、`relaxed_static_stability`、`supersonic_area_rule`、`tilt_kinematics`、`vortex_lift_delta`、`vtol_rotor_duct`、`wing_body_blending`；Blueprint：`conventional-fixed-wing`、`f16-like`、`flying-wing-bwb`、`j20-like`、`lift-cruise-evtol`、`mirage2000-like`、`quadrotor-multirotor`、`vbot-ducted-vtol-like`。
- `./deploy/docker/smoke.sh http://127.0.0.1:8091` 通过；`browser-smoke.mjs` 通过（含上述 CSP 正反例）；`agent-vspkit.mjs` 通过原生 SDK、Skill 配方、B777 缩放、声明式操作、质量/切片/投影/曲面、SVG/STL、BEM、Cartesian grid 和 stability。
- 验收后已执行 `docker compose -p webvsp-final-check down`，临时容器和网络已清理；镜像与证据保留。

### 真实 provider 金丝雀

环境文件 `agent/.env` 配置 `deepseek-v4.1-flash`（OpenCode Go 兼容端点）。串行、独立临时 home、`systemd-run --user --scope`，`MemoryHigh=3500M`、`MemoryMax=4G`、`MemorySwapMax=0`、`TasksMax=512`、`CPUQuota=300%`，前端预览由评测器启动。

| 运行 | 结果 | 模型轮次 | 耗时 s | 输入/输出 Token | 峰值内存 | Swap/OOM | 证据 |
| --- | --- | ---: | ---: | ---: | ---: | --- | --- |
| E1 第一轮 | PASS，9/9 检查，`waiting_question`，0 求解器 | 3 | 19.75 | 32,131 / 1,262 | 726.5 MB | 0 / 0 | [E1-summary.json](evidence/universal-release-provider/E1-summary.json) |
| E2 第一轮 | 失败，24 次模型调用超过 18 上限；10 次 `task_update(stages=字符串)` 参数错误 | 24 | 169.70 | 见 summary | 见 oom_guard | 未触发 | [E2-first-attempt-summary.json](evidence/universal-release-provider/E2-first-attempt-summary.json) |
| E9 第一轮 | 失败，8 次调用；`task_update` 字符串参数重复 5 次，随后 `PROVIDER_CONNECTION_FAILED` | 8 | 42.89 | 见 summary | 见 oom_guard | 未触发 | [E9-first-attempt-summary.json](evidence/universal-release-provider/E9-first-attempt-summary.json) |
| E2 第二轮 | 失败，3 次调用后 `PROVIDER_CONNECTION_FAILED` | 3 | 16.75 | — | — | 未触发 | [E2-second-attempt-summary.json](evidence/universal-release-provider/E2-second-attempt-summary.json) |
| E9 第二轮 | provider preflight HTTP 502，未进入模型 | 0 | — | — | — | 未触发 | [E9-second-attempt.log](evidence/universal-release-provider/E9-second-attempt.log) |
| E2 第三轮 | 失败，19 次调用后 `PROVIDER_CONNECTION_FAILED`；`task_update` 字符串参数未再重复 | 19 | 139.53 | 271,933 / 5,793 | 见 oom_guard | 未触发 | [E2-third-attempt-summary.json](evidence/universal-release-provider/E2-third-attempt-summary.json) |
| E9 第三轮 | provider preflight HTTP 502，未进入模型 | 0 | — | — | — | 未触发 | [E9-third-attempt.log](evidence/universal-release-provider/E9-third-attempt.log) |

E1 证明 provider、浏览器、后端和 native 链路可用；随后 E2/E9 的连接失败和 502 是实际 provider 可用性/配额问题，不能当作通过。E2/E9 的真实模型门禁仍未通过，保留为待复跑项。第一轮暴露的 `task_update` JSON 字符串参数已在代码中归一化并加单测；第三轮未再出现该参数错误，但在 19 次调用后仍被 provider 连接失败中断，未取得完成候选与气动的证据。

## 仓库门禁精确数据

| 门禁 | 结果 |
| --- | --- |
| 后端 ruff | `All checks passed!` |
| 后端 pytest（独立临时 home） | 572 passed；见 `/tmp/webvsp-final-backend-tests.log` |
| 工具 Schema | **15 tools / 27,959 B**（≤ 28,000 B），SHA-256 `a92ed6a3…`；`/tmp/webvsp-final-schema.json` |
| `agent/evals` pytest | 42 passed |
| 前端 typecheck / cycles | 0 错误；227 个生产模块 0 循环 |
| 前端 lint | 0 错误，仅既有 warning |
| 前端单测 | 92 文件 / 815 passed |
| `test:python-live` | 全部 OK |
| 前端 build | 成功；`SAME_ORIGIN=1` 构建 |
| Native API 审计 | 780 bridged functions / 122 shapes / 0 problem |
| 文档链接 | 74 个 Markdown 文件 / 0 断链 |
| Python 循环 | 147 个模块 / 0 运行时循环 |
| `git diff --check` | 无输出 |

## 正式替换线上容器前的备份与回滚清单

本次没有执行正式替换。用户确认后再按下面顺序操作：

1. 记录当前线上镜像 digest：`docker image inspect webvsp:local webvsp-agent:local`（或实际 `WEBVSP_WEB_IMAGE` / `WEBVSP_AGENT_IMAGE`），并保留本次临时验证 digest 作为候选。
2. 构建并验证新镜像后，先 `docker compose -p webvsp-local stop agent`，确认没有写入；不要把升级后的数据库交给旧程序。
3. 备份整个数据目录（含 `agent.db`、`checkpoints.db`、WAL、artifacts、knowledge、jobs、builtin-skills）：`cp -a --reflink=auto agent/.data "$backup_dir/data"`。
4. 对 `agent.db` 和 `checkpoints.db` 执行 `PRAGMA integrity_check` 并保存输出；备份目录放在持久存储，不放入 Git。
5. 设置新 `WEBVSP_WEB_IMAGE` / `WEBVSP_AGENT_IMAGE`，`docker compose -p webvsp-local up -d --wait`，运行 `./deploy/docker/smoke.sh http://127.0.0.1:8090` 和浏览器 smoke。
6. 回滚：停新服务，恢复匹配版本的数据备份，切回旧镜像 digest，再 `up -d --wait`；不要用旧程序打开已升级数据库，也不要让两套 Agent 同时写同一数据目录。

## 待验证项

- E2/E9 真实模型复跑（provider 恢复后用同一临时 home/scope 串行执行）。
- Edge 和真实外部反向代理解析；本次验证覆盖 Docker 同源 Nginx 与 Playwright Chromium。
- 正式 `webvsp-local` 容器替换、生产数据备份和回滚演练需用户确认后执行。
