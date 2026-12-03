# 常规固定翼 Batch 1 交接

代码基线和回滚参考为 `3d08806c`。本批覆盖 Phase 0 → 1 → 2，后续阶段见 [执行蓝图](FIXED_WING_EXECUTION_PLAN.md)，故障来源见 [事故评审](FIXED_WING_INCIDENT_REVIEW.md)。

## 变更与验证

- Phase 0 将八类事故场景写入离线夹具。12 次空 Set 3 请求中，首次显式传入 `GeomSet=-1`，随后 11 次省略。夹具保留原错误，实际求解启动数标为未知，供 Phase 3/4 关联原生证据。 [事故回归](../../agent/backend/tests/test_agent3_fixed_wing_incident.py)
- Phase 1 校验创建和编辑的同批本地引用，并保留原生质量字段。浏览器桥接夹具核对 `PointMass=120.0` 的派发参数与读回。公开合同校验 priors、mission、constraints 和常用设计操作的必填字段，Skill 中的任务和约束配方通过同一合同并完成实算。参数错误附带当前动作字段，冻结引用给出正确的查询动作，任务更新的显式版本冲突会被拒绝。 [发布合同](../../agent/backend/app/agent3/model_tools.py) · [建模回归](../../agent/backend/tests/test_agent3_design_tools.py) · [Skill 配方](../../agent/skills/aircraft-concept-design/references/recipes.md)
- Phase 2 的计算回执优先保留具名赋值和最终值，受 3,500 B UTF-8 限制。长无效参数在完整流结束时被识别，本批夹具验证下一次 OpenAI 格式请求、摘要及新检查点中的有界结果，并验证旧检查点原始字节保持一致。同批合法调用、DSML 参数校验、权限、审批和用量均走实际中间件。仅含无效调用的回放在四次 no-progress 模型调用后停止，工具用量为零。 [回执投影](../../agent/backend/app/agent3/tool_output.py) · [有界恢复](../../agent/backend/app/agent3/malformed_calls.py) · [回归夹具](../../agent/backend/tests/test_agent3_fixed_wing_incident.py)

## 复现与证据

从仓库根目录进入后端并执行 Batch 1 指定的 13 个测试文件，或运行全量后端测试。下例在独立临时 home 运行全量门禁。

```sh
cd agent/backend
bench_home=$(mktemp -d /tmp/webvsp-fixed-wing.XXXXXX)
trap 'rm -rf -- "$bench_home"' EXIT
export WEBVSP_AGENT_HOME="$bench_home"
export WEBVSP_DISABLE_AUTO_MEMORY=1 WEBVSP_DISABLE_HOUSEKEEPING=1
uv sync --locked --extra dev
uv run ruff check app tests
uv run python ../evals/measure_tool_schemas.py --output /tmp/webvsp-fixed-wing-schema-phase1.json
uv run pytest -q
```

Schema 的两个本机报告位于 `/tmp/webvsp-fixed-wing-schema-baseline.json` 与 `/tmp/webvsp-fixed-wing-schema-phase1.json`。15 个工具的紧凑请求由 27,899 B 降至 27,770 B。指定门禁输出位于 `/tmp/webvsp-fixed-wing-batch1-gate.txt`。

本次复验在 `3d08806c` 的临时 worktree 重测基线为 15 工具、27,899 B；当前工作树为 27,770 B。`uv sync --locked --extra dev`、`ruff check app tests`、指定的 13 个测试文件（266 passed）和全量后端测试（514 passed）均通过，文档链接与 Python 运行依赖环检查无错误。测试使用临时 `WEBVSP_AGENT_HOME`，未写入 `agent/.data`。

## 后续验证

输出上限默认为 provider 默认值。部署可通过 `WEBVSP_AGENT_MAX_OUTPUT_TOKENS` 设置正整数，通过 `WEBVSP_AGENT_OUTPUT_TOKEN_FIELD` 选择 `max_completion_tokens` 或 `max_tokens`。两种字段及默认省略在本地 OpenAI 适配器通过验证。真实 provider 配额、长请求表现和网络延迟留给隔离评测。当前实现于完整流结束后校验 JSON，未启用按重复片段提前终止。

Phase 3/4 可直接复用空 Set 3 的请求和回执夹具，补充冻结快照的原生成员、真实启动计数、分析与 solver 账本变化。原生集合诊断、真实 WASM 求解及生产端验证在后续阶段执行。
