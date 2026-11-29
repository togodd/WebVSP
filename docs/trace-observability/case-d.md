# Case D：隔离 VSPAERO 结果归属

> **Historical note (2026-11-29):** where this document records real-model HTTP 402, that check
> used the earlier pay-as-you-go route `https://opencode.ai/inference/openai/v1`. The fixed route
> is now the protocol-specific Go route `https://opencode.ai/inference/go/openai/v1`; those 402
> results describe that earlier deployment, not the current one.

**结果：隔离 Docker 两轮均通过。** 使用真实浏览器 WASM 求解器；模型输出由脚本控制，不能据此判断生成模型的自主决策。每轮先扫 `[-2, 0, 2]°`，以相同快照、工况再次提交，复用同一作业；然后改为 `[-3, 0, 3]°`，启动第二个作业。两次启动通过浏览器 RPC 审计独立计数；同工况的重提没有发起浏览器求解。

每轮只允许产生两项已完成作业与两个归属明确的气动产物。评分器从项目任务与产物接口分别取回记录，读取实际产物字节并核对摘要、尺寸、作业绑定、求解器退出状态、网格摘要、工况和样本；再比对 Agent 读到的结果。判官从当前测试上下文的新 WASM 会话打开原件，独立核对 IndexedDB 原始文件哈希及重开记录。SSE 以完整回放和中间游标回放分别与线程记录比较。没有另一个求解器对照，因此这证明的是**产物归属与回报一致性**，不是系数的物理精度。

教学机翼配置使用 VLM：厚集合为空、薄集合为全选，参考量为 10 / 8 / 1.25，Mach 0.15，Re 1,000,000。初次探路发现 Model Analysis 输入编辑不会随 `.vsp3` 保存；用原生 VSPAEROSettings 参数写入并持久化后，避免厚薄集合重叠。两轮首扫皆未达到残差阈值（0° 处最终 log10 残差约 −0.225；阈值 −3），因此只回报趋势与残差，不把进程成功说成数值收敛。已归档证据亦做了离线负对照：把第一作业的产物复制到第二作业证据槽、从审计移除第二次求解起止对，分别必须触发归属和启动次数错误。负对照不篡改服务端数据。

## 复跑

使用已构建的测试镜像、空数据目录、空闲端口与本地 Chromium。此命令不能指向 8090；不需要读取任何真实模型密钥。

```bash
export WEBVSP_AGENT_DATA_DIR=$(mktemp -d) WEBVSP_PORT=18113 WEBVSP_AGENT_ENV_FILE=/dev/null
export WEBVSP_WEB_IMAGE=webvsp:agent-depth WEBVSP_AGENT_IMAGE=webvsp-agent:agent-depth
export WEBVSP_TEST_DEPLOYED_ORIGIN=http://127.0.0.1:18113 WEBVSP_TEST_REQUIRE_AUDIT=1
export WEBVSP_TEST_CHROMIUM=/absolute/path/to/chrome
OUT=$(mktemp -d)/case-d
compose=(docker compose -p webvsp-depth-d-proof -f compose.yaml -f deploy/docker/compose.audit.yaml -f deploy/docker/compose.audit-d.yaml)
trap '"${compose[@]}" down' EXIT
"${compose[@]}" up -d --no-build --wait
node web/frontend/scripts/agent-d-trace-check.mjs "$OUT" 2
node web/frontend/scripts/agent-d-trace-check.mjs --rescore "$OUT"
```

若要验收带后台求解采集事件的新版本，指定新 Agent 镜像，并额外设置 `WEBVSP_TEST_REQUIRE_SOLVER_AUDIT=1`。判官会核对每次求解启动的 `call_id`／`attempt_id` 对应一个采集区间，且结束事件的 `task_id`／`artifact_id` 必须能在独立任务和产物记录中找到。`artifact_stored` 表示已存产物，不等于任务最终状态，也不等于数值收敛。轮询只计数，不逐次采集请求或结果正文；后台任务可在聊天轮次结束之后补写审计。

后台审计复验：隔离 Docker 使用 `webvsp-agent:solver-audit` 通过 1/1，两个作业分别完成 18／17 次状态查询，且各关联一个三点产物。同一工况复用未产生额外后台采集；离线篡改结束事件的产物 ID 会触发归属报错。后台失败、取消、审计不可写等受控分支由 [后端回归](../../agent/backend/tests/test_agent3_isolated_jobs.py) 验证。该镜像已替换本机 8090 的 Agent 后端，保持原数据挂载和固定模型配置。

入口：[Case D 判官](../../web/frontend/scripts/agent-d-trace-check.mjs)、[脚本模型](agent_d_provider.py)。真实模型复查仍为 HTTP 402（余额不足）；未调用其他模型。
