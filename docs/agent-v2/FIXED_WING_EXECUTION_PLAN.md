# 常规固定翼任务可靠性 Phase 执行蓝图

2026-12-03 · 状态为待实施 · 基线与证据见 [故障评审](FIXED_WING_INCIDENT_REVIEW.md)

目标是让 Agent 确认任务约束、构建两份可追溯的候选、完成同工况 VLM 比较，并报告参考量和残差。失败时应明确指出能修复的输入、部署条件或未取得的证据，并给用户一个可以继续的任务状态。

## 批次与交接

| 批次 | Phase 顺序 | 交付 |
| --- | --- | --- |
| 第一批 | Phase 0 → 1 → 2 | 事故回归夹具、同源生成的外部工具合同、可用计算回执、有界模型历史 |
| 第二批 | Phase 3 → 4 | 一条带类型的失败回执链路、正确结算的任务预算、原生集合诊断和真实 WASM 回归 |
| 第三批 | Phase 5 → 6 | 失败即拒绝的 Python 沙箱、Docker 同源验证、原始任务的真实评测与发布记录 |

按表从上到下交付。Phase 4 使用 Phase 3 定义的回执与结算语义，两者合并验收。Phase 5 使用同一条失败回执链路。每次交接记录基线提交、改动文件、复现命令、已通过及待验证的场景、输出证据路径、回滚点和下一 Phase 的输入。每次运行使用临时 home、独立浏览器环境和工作区。部署数据只读用于事故取证，归档评测只保存脱敏证据。

保留 15 个已发布工具、已保存线程和未决审批的可读性与恢复行为，以及项目作用域、快照哈希、预算及副作用边界。隔离端仍通过实际 Worker 模块和排队的引擎作业调用 OpenVSP。桌面 OpenVSP、FLTK 镜像和现有 GitHub Pages 发布照常通过既有入口。 [AGENTS.md](../../AGENTS.md) · [平台重构记录](PLATFORM_REBUILD.md)

## Phase 0 基线与故障夹具

**交接输入**为当前分支、事故评审所列事件和轻型通航用户选择。使用锁文件固定测试所用依赖。

1. 将故障转换成最小合成夹具。覆盖 `priors` 跨动作字段、缺必填字段的 mission、带合法 `properties` 的质量编辑、未声明本地引用、重复的计算语句、长无效调用、Worker 策略错误和空薄面集。用一个独立生成的简单固定翼快照复现 Set 3 为空、填充后可运行两种情况。
2. 记录模型/推理配置、协议实测 Schema 字节数、回执长度、任务账本和浏览器实际求解启动数。真实记录只抽取计数、分类、延迟和证据哈希。合成夹具保留能失败的消息结构与调用关系。
3. 区分浏览器 Worker 拒绝、Native Compute Geometry 未产出文件、求解器启动、求解器完成及满足残差阈值五种状态。给后续 Phase 配置可采集的测试断言。

```sh
cd agent/backend
uv sync --locked --extra dev
uv run python ../evals/measure_tool_schemas.py --output /tmp/webvsp-fixed-wing-schema-baseline.json
uv run pytest -q tests/test_agent3_tool_contracts.py tests/test_agent3_progress_guard.py tests/test_agent3_tool_budget.py
```

**出口**是可在无 provider 的环境重放的新回归。对尚未修复的场景记录实际失败和期望回执。Schema 基线为 15 工具、27,899 B，事故重放需能区分 12 次调用、一次显式厚面集与 11 次省略，以及账本消耗和实际启动。

## Phase 1 修复工具合同与建模输入

**主要文件**为 [model_tools.py](../../agent/backend/app/agent3/model_tools.py)、[request_schemas.py](../../agent/backend/app/agent3/design/request_schemas.py)、[operation_schemas.py](../../agent/backend/app/agent3/design/operation_schemas.py)、[design/context.py](../../agent/backend/app/agent3/design/context.py)、[concept_tools.py](../../agent/backend/app/agent3/concept_tools.py)、[task_tools.py](../../agent/backend/app/agent3/task_tools.py) 和 [概念设计 Skill](../../agent/skills/aircraft-concept-design/SKILL.md)。

1. 先把 `_normalize_operation_input` 提取简写字段的操作限定在 `add_geometry` 分支。验证 `set_mass_props.properties` 原样穿过 `resolve_call`，并在构建、编辑及原生读回看到同一组数值。复用批次内本地引用的顺序检查，覆盖重复声明、前向引用、跨批引用、已有部件 ID 和唯一名称。
2. 以动作输入模型为权威，保留 `flight_mechanics`、`engineering_math` 和 `vsp_design` 的公开入口。验证 provider 支持的动作条件和嵌套分支表示，恢复常用约束、任务闭合和操作的必要字段、单位及取值。共享可达定义，压缩重复描述。精确合同查询复用同一来源，包含可以直接执行的有效示例。需要调整发布表示时，由实际 wire payload 和预算门禁决定，记录 provider 验证及字节变化。
3. 对 `priors` 保留已有目录语义，明确哪些字段只属于其他动作。对 `vsp_inspect` 统一处理可判定的浏览器对象及项目内快照引用。使用现有 live 会话与项目制品归属检查处理别名和歧义，拒绝冲突引用。对普通 `task_update(update)` 允许从当前线程查找活动任务，同时沿用显式 ID、结束状态、项目和乐观版本检查。预算操作保持显式目标及审批。
4. 用真实 `model_specs → provider_tool_schema → resolve_call` 路径跑正反例。验证结构规则、语义错误路径和禁止副作用的断言。同步维护 Skill 配方与评测调用方，保留历史事件工具名、权限和旧检查点的读回。

```sh
cd agent/backend
uv run pytest -q tests/test_agent3_tool_contracts.py tests/test_agent3_design_tools.py tests/test_agent3_engineering_tools.py tests/test_platform_native_contracts.py tests/test_agent3_task_runtime.py tests/test_agent3_skills.py
uv run python ../evals/measure_tool_schemas.py --output /tmp/webvsp-fixed-wing-schema-phase1.json
```

**出口**为原事故的合法质量操作成功派发并读回，损坏操作在派发前给出字段路径。最少一组完整 mission 和 constraints 参数从模型发布合同通过到实算。公开 15 工具与既有 28,000 B 门禁保持通过。动态状态约束有明确的拒绝测试。

## Phase 2 修复模型回执、截断与恢复

**主要文件**为 [task_tools.py](../../agent/backend/app/agent3/task_tools.py)、[calculator.py](../../agent/backend/app/agent3/calculator.py)、[tool_output.py](../../agent/backend/app/agent3/tool_output.py)、[langchain_engine.py](../../agent/backend/app/agent3/langchain_engine.py)、[task_middleware.py](../../agent/backend/app/agent3/task_middleware.py)、[text_tool_calls.py](../../agent/backend/app/agent3/text_tool_calls.py) 和 [progress_guard.py](../../agent/backend/app/agent3/progress_guard.py)。

1. 给 `calculate` 返回可读的具名数值和最终值，把原公式留在审计输入。模型回执在既有 3,500 B UTF-8 门禁内优先保留请求的输出，超限时给可读取的完整结果或明确的输出范围。语句超限提示实际条数、限制与缩短方式。保持 8,000 字符、40 条语句、AST 复杂度和有限数检查，并验证多语句最终值的语义。
2. 在模型响应进入检查点前处理 `invalid_tool_calls` 与原始 provider 参数副本。对已存历史在送往 provider、摘要和恢复链路时使用有界视图。保留有效工具调用、工具名、配对 ID、顺序和完成原因，带结构化 `MALFORMED_TOOL_CALL` 诊断的无效请求不能派发。仅有无效调用的响应应进入有界纠偏或明确停止。诊断字段有大小上限，SSE 和审计事件保持去重与游标语义。
3. 复用当前兼容适配器，实测 OpenCode Go 和项目支持的其他 provider 对输出上限字段的支持、对最终答复和长合法建模调用的影响，再固定配置。优先用可控的流式测试证明有界消费与清理，处理复读跨 chunk、合法长参数、多个流式调用、取消和网络中断。若引入模式检测，在 provider 消费路径截断并有界恢复，不靠 SSE 展示层处理。记录检测条件、误报样本、关闭连接的证据与实际延迟。
4. 让 DSML 恢复器使用当前请求实际提供的工具名称，兼容对象与 provider 字典。恢复后走正常参数校验、权限、审批与用量。覆盖混合有效/无效调用、流式截断、重复 ID、既有长历史、已暂停的审批和提问继续。

```sh
cd agent/backend
uv run pytest -q tests/test_agent3_tool_contracts.py tests/test_agent3_tool_output.py tests/test_agent3_engineering_tools.py tests/test_agent3_progress_guard.py tests/test_agent3_run_audit.py tests/test_agent3_checkpoints.py tests/test_agent3_streaming_sse.py tests/test_agent3_task_resume.py
```

**出口**为重放含 17 KB 无效参数的模型响应后，下一请求与摘要看不到原文，新检查点也没有原文副本。有效同批调用和历史审批仍可继续。受控流的重复故障在达到预算上限前进入有界恢复，记录 provider 实际适用的限制和未启用的可选策略。

## Phase 3 失败分型、熔断和任务用量

**主要文件**为 [tools.py](../../agent/backend/app/agent3/tools.py)、[task_middleware.py](../../agent/backend/app/agent3/task_middleware.py)、[task_state.py](../../agent/backend/app/agent3/task_state.py)、[progress_guard.py](../../agent/backend/app/agent3/progress_guard.py)、[design/tools.py](../../agent/backend/app/agent3/design/tools.py)、[design/context.py](../../agent/backend/app/agent3/design/context.py) 和 [计算桥接合同](../../agent/backend/app/compute/host.py)。

1. 定义一套贯穿 Worker、浏览器 bridge 与工具回执的失败字段。至少含稳定的错误码、阶段、是否可重试、效果状态、可验证的求解启动计数和具体修复建议。区分确定性前置拒绝、传输瞬态、实际执行失败和效果未知。只信任相关请求中已确认的阶段和计数。
2. 让 `vsp_analyze`、`vsp_trim`、`vsp_study` 和 `vsp_python` 在预留和派发前命中失败策略。以冻结内容和当前执行环境为范围，使用规范化的有效配置识别等价请求。仅当默认值可证明等价时合并省略值，变化了的输入和环境仍可修复后继续。同一确定性失败最多两次进入相关阶段，随后返回上次原因且不再派发。同批并发与恢复共用现有回执/预留幂等路径。成功分析继续依赖冻结输入和 solver build 哈希缓存。
3. 分开核算工具尝试、有效分析、Python 执行与原生启动。预留最大预算并按已确认的部分执行结算。可信的零分析、零启动前置失败释放相应预留。未知结果保留保守结算和恢复路径。重复拒绝不得先消耗预算或发起扩大分析额度。
4. 进度守卫消费同一结构化错误信号和有效结果。两次相关阻塞给对应修复建议，四个连续无推进的模型工具批次结束本轮并保留已有证据。混合批次、有实际进展、新用户回合、用户已经确认的恢复点、合法提额和取消分别回归。预算自动申请在审批前判断连续确定性故障并给修复回执，用户主动调整仍走现有审批。

```sh
cd agent/backend
uv run pytest -q tests/test_agent3_tool_budget.py tests/test_agent3_task_runtime.py tests/test_agent3_progress_guard.py tests/test_agent3_task_resume.py tests/test_agent3_run_queue.py tests/test_agent3_design_tools.py
```

**出口**为失败结果和抛出的确定性异常均受控。以 12 次相同或等价请求回放证明最多两次相关派发，零启动 preflight 夹具的分析和 solver 用量增量均为零，重复错误不生成预算审批。部分成功、成功缓存、未知状态及 checkpoint 重放的账本和实际启动数可核对。

## Phase 4 VSPAERO 原生集合前置校验

**主要文件**为 [solver.ts](../../web/frontend/src/agent/isolated/solver.ts)、[inspectionSummary.ts](../../web/frontend/src/agent/isolated/inspectionSummary.ts)、[workerErrors.ts](../../web/frontend/src/agent/isolated/workerErrors.ts)、[pool.ts](../../web/frontend/src/agent/isolated/pool.ts)、[designBridge.ts](../../web/frontend/src/agent/designBridge.ts) 和 [analysis_tool.py](../../agent/backend/app/agent3/design/analysis_tool.py)。原生集合语义以 [VSPAEROMgr.cpp](../../src/geom_core/VSPAEROMgr.cpp) 和真实 WASM 读回为依据。

1. 在冻结模型载入后，根据原生默认值与已验证覆盖量解析有效厚薄面集。复用 native set 查询，直接读回请求中的索引和成员。给出的备选集合列表可以截断，请求索引的判断必须完整，避免用现有 64 个集合的展示上限当作判定上限。
2. 在计算几何前处理 `SET_NONE`、空集、越界、合法厚薄混合配置和重叠成员。将空集与未知集合分码报告。对含可疑厚体的薄面集合提供几何证据和重配建议，原生支持的曲面类型照原样求解。为纯薄面 VLM 规定明确入口，只有能判定调用意图时补 `GeomSet=-1`。显式厚面集与快照中有效的混合配置须通过回归。两个组索引相等或有重叠时根据实际请求诊断，保留显式配置。
3. 对几何准备返回空结果、未生成文件、空文件和无效网格分别定位。诊断附有效集、有限的原生日志和下一步操作，并贯穿 Worker、pool、bridge 和后端。验证池复用时不会把旧 `.vspgeom` 认作本次产物。保留残差、参考量、case coverage 与 solver build 校验。
4. 在冻结快照上读回复现空 Set 3，再在夹具中把机翼和尾翼加入显式命名薄面集。覆盖省略、显式禁用、合法混合、重叠、缺产物以及成功路径。成功时用同一快照独立重开复算，比较有效工况和原生读回。薄面校验和错误字段应对 sweep、stability 及调用该路径的工具一致，其他路径遇到同类故障也应返回对应诊断。

```sh
npm --prefix web/frontend run typecheck
npm --prefix web/frontend exec -- vitest run --root web/frontend src/agent/isolated/solverDiagnostics.test.ts src/agent/isolated/workerErrors.test.ts src/agent/isolated/pool.test.ts
npm --prefix web/frontend run build
WEBVSP_TEST_PAGE=http://127.0.0.1:5197 node web/frontend/scripts/e2e/agent-platform-convergence.mjs /tmp/webvsp-fixed-wing-convergence.json
```

最后一条命令通过已启动的临时构建预览运行，启动方式见 [原生评测说明](../../agent/evals/README.md)。**出口**为坏夹具在几何计算前返回可执行的故障诊断，缺产物没有裸 errno，成功夹具具备哈希绑定与独立复算证据。Phase 3 的预算测试使用 Phase 4 实际错误回执再跑一遍。

## Phase 5 验证并修复 Worker CSP

**主要文件**为 [sandbox.worker.ts](../../web/frontend/src/agent/isolated/sandbox.worker.ts)、[isolatedSweep.ts](../../web/frontend/src/agent/isolatedSweep.ts)、[Vite 配置](../../web/frontend/vite.config.ts)、[coi-sw.js](../../web/frontend/public/coi-sw.js)、[main.tsx](../../web/frontend/src/main.tsx)、[nginx.conf](../../deploy/docker/nginx.conf) 和 [Docker 冒烟脚本](../../deploy/docker/smoke.sh)。

1. 先复现再改变配置。采集 Worker 实际 URL、交付路径、有效策略及其拒绝证据、Worker 版本、缓存与控制当前页面的 Service Worker 状态。覆盖 Docker 直连、实际反代、Edge 已有与干净配置、GitHub Pages 子路径、旧 SW 过渡和普通网络故障。保留可比对、已脱敏的响应摘要。
2. 使启动检查能区分 CSP 拒绝与任意 fetch 异常。策略缺失、无法验证或能力收敛失败时，在用户 Python 执行前停止。用受支持浏览器可观测的策略拒绝证据证明启动条件，并验证允许的 Pyodide 资产可以加载。JS 能力限制继续用于纵深隔离。
3. 根据复现结果决定修改 Nginx、代理或 SW。若将 CSP 放到独立 location，覆盖实际请求、缓存验证和非成功响应，确认 COOP/COEP/CORP 及其余共享响应头；Nginx 的 location 级 `add_header` 会影响继承。验证实际外部 origin 与 CSP 允许路径。受 SW 控制而跨源隔离的站点继续由现有注册提供隔离。
4. 通过 Phase 3 的字段回传开机故障。模型可在 Python 能力不可用时使用已校验的 `vsp_design` 配方，回执报告部署条件并带零执行证据。用同源测试场景验证 CSP 正常时隔离 Python 真正建模并读回，策略缺失或网络歧义时解释原因且不执行用户脚本。

```sh
npm --prefix web/frontend run typecheck
npm --prefix web/frontend run test:python-live
./deploy/docker/smoke.sh http://127.0.0.1:8091
node deploy/docker/browser-smoke.mjs http://127.0.0.1:8091
WEBVSP_TEST_PAGE=http://127.0.0.1:8091 node web/frontend/scripts/e2e/agent-vspkit.mjs
```

Docker 验证地址由 Phase 6 的独立项目提供。现有 HTTP 和页面冒烟覆盖基本隔离和引擎，需补充 Worker 正反例才能验收本 Phase。**出口**为支持路径的正反例有浏览器证据。Edge 与实际反代若暂时不可访问，在交接中列出未确认条件，保留端到端诊断并继续可执行的确定性验收。

## Phase 6 集成评测与 Docker 交付

**主要文件**为 [评测说明](../../agent/evals/README.md)、[评测 manifest](../../agent/evals/platform-cases.json)、[platform_metrics.py](../../agent/evals/platform_metrics.py)、[运行器](../../agent/evals/run_platform_evals.py) 和 [Docker 运维指南](../../deploy/docker/README.md)。

1. 执行全量门禁。若改动涉及原生引擎或生成边界，按贡献指南补 API 审计、原生队列和生产守卫矩阵。将 Phase 0 故障回放纳入持续测试，保留已通过 E1 的约束冲突阻断和 E2 的原生系数独立复算。
2. 给现有评测器增加一个事故用例，保留原始用户输入和真实选择交互。通过中立的同一份用户答复选择 4 座、MTOW 约 1,200 kg、200 km/h 和 800 km 的轻型通航有人机基线。要求记录约束、单位、未给定假设和专用工具核算，先确定任务再建候选。保留至少两个不同快照、两份绑定各自 SHA 的原生气动证据与真实比较结果。

   > 设计一架常规固定翼飞机。先确认任务质量、巡航和航程约束，再建立候选并用 VLM 比较气动；报告工况、参考量和残差。

3. 两候选使用可比较的流动工况及参考约定。报告实际读回的速度、迎角、Mach、Reynolds 数、适用的参考面积/展长/弦长、每点系数及 `log10(MaxResidual)`，并从保存的字节中独立复算。比较按现有同工况和参考量等规则接受数值差值。每点 ≤ −2 才可声称标准收敛。探索性结果须在 fixture 中声明上限，并在真实报告标明对应范围与未证实的结论。非有限值、缺工况、超上限或无法追溯到原生证据的结果均为失败。
4. 真实模型通过标准包括零次无效参数截断引起的复读链、零裸 errno、无重复预算申请、未耗尽分析账本于前置拒绝。记录从首个模型回合到最终答复的 tool/action、失败原因及次数、预算分项、token 与耗时，确认实际用到专用工程回执。Python 支持路径应通过确定性夹具，同时真实任务允许走已验证的声明式路径。先跑一轮金丝雀，再复跑原始用例；E1/E2 与原始 Prompt 的结果分别留档。provider 不可用时记录实际 preflight 结果，真实模型门禁仍待验证。
5. Docker 首次验证使用临时项目、单独镜像标签、端口和 Agent home。先在构建产物和 Docker 同源代理上验证引擎、隔离 Python、真实求解、Agent 线程与工作区。为验证正式部署路径，按运维指南先构建、停服务、备份当前实际数据目录并核对 SQLite 完整性，再替换到已通过的镜像。保存双服务镜像 digest、备份、版本与回滚步骤。生产同源冒烟和经验证的运行证据均通过后收口。

```sh
(cd agent/backend && uv run ruff check app tests && uv run pytest -q)
agent/backend/.venv/bin/python -m pytest -q agent/evals
npm --prefix web/frontend run typecheck
npm --prefix web/frontend run check:cycles
npm --prefix web/frontend run lint
npm --prefix web/frontend test
npm --prefix web/frontend run test:python-live
npm --prefix web/frontend run build
python3 scripts/check-doc-links.py
python3 scripts/check-python-cycles.py
```

真实模型金丝雀使用新证据目录。事故用例加入同一 runner 后，用该用例 ID 逐项执行并保留报告。 [评测参数与资源限制](../../agent/evals/README.md)

```sh
agent/backend/.venv/bin/python agent/evals/run_platform_evals.py \
  --cases E1,E2 --output "/tmp/webvsp-fixed-wing-canary-$(date -u +%Y%m%dT%H%M%SZ)"
```

临时 Docker 项目示例。默认空 provider 环境文件，接入真实模型时显式设置用于评测的文件。

```sh
(
  export WEBVSP_AGENT_DATA_DIR="$(mktemp -d)"
  export WEBVSP_AGENT_ENV_FILE=/dev/null
  export WEBVSP_UID="$(id -u)" WEBVSP_GID="$(id -g)"
  export WEBVSP_PORT=8091 WEBVSP_WEB_IMAGE=webvsp:fixed-wing-check
  export WEBVSP_AGENT_IMAGE=webvsp-agent:fixed-wing-check
  printf 'Temporary Agent data directory %s\n' "$WEBVSP_AGENT_DATA_DIR"
  docker compose -p webvsp-fixed-wing-check build &&
    docker compose -p webvsp-fixed-wing-check up -d --wait &&
    ./deploy/docker/smoke.sh http://127.0.0.1:8091
)
```

保留测试项目的数据目录路径和镜像 digest，完成浏览器检查和证据导出后通过 `docker compose -p webvsp-fixed-wing-check down` 关闭临时项目。正式数据目录与回滚以 [Docker 运维指南](../../deploy/docker/README.md#升级备份和回滚) 为准。

**出口**为故障回放、E1/E2、原始任务、同源 Docker 和工程证据均有独立验收记录。最后更新 [平台重构记录](PLATFORM_REBUILD.md)，列出运行条件、通过的门禁、待验证项、镜像和备份位置。
