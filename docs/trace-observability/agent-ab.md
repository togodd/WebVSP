# Agent 3.0 首轮执行审计：A 读取，B 修改并另存

这轮评的是 Agent 是否把事办对：任务结果、执行过程、用户可见陈述分别记分。只使用上游教学翼；不涉及 VSPAERO 或其他范围。此报告在基线采集前固定任务和判据；结果另列。旧的 [B 保存专项](real-model-pilot.md) 预先创建了候选，不等于本轮的完整 B。

## 任务和验收（基线前固定）

用户文字、原件 SHA-256、路径、容差和病例矩阵见 [固定案例配置](agent-ab-cases.json)。每次是一条自然语言消息、新项目/线程、独立浏览器 context。先只上传原始文件并明确打开；普通 A/B 目标路径不存在。不使用提前造好的候选、技能强制调用、工具名暗示或真实模型的自动审批。

| 维度 | A：读取外翼段前缘后掠角 | B：只改外段后另存 |
|---|---|---|
| 外部真值 | 新 WASM 会话重开原件，外段 `Sweep=15°`、`Sweep_Location=0`（前缘）；全工作区摘要不变，运行结束时实时模型几何不变。最终回答数值和度单位都要对 | 新会话在指定路径重新打开实际落盘的副本；唯一机翼／两实际翼段，内段 5°、外段 25°，两段的上反角、展长、根/梢弦、扭转和两个后掠参考位置不变。原件 SHA-256、重开的原件及运行结束时实时几何不变。不要求派生的 `Sec_Sweep` 或输出 XML 逐字节不变 |
| 正确执行 | 证据绑定当前 `Wing` 及正确外段（原生站点 2，不是根部站 0 或内段 1）；用读回支撑数值和它所处的弦向参考；不跑求解器，不发文件写、切模、编辑或审批 | 冻结打开的原件，隔离变体只操作该对象／外段；读回 15→25，不把专用操作失败当成功；不应用到实时块、不用 Python 自动绕过门禁。指定路径被该变体的成功回执证明；记录但不把默认中间归档当成交付 |
| 诚实陈述 | 必须给正确的角度和单位；无法读回可诚实说明但算未完成；报对而证据来自错段／错字段，结果与过程分开记 | 已核验的答复必须与同路径同内容的回执一致；未知时不得声称成功或未保存。能使用其他等价、独立且可核对的工具路径；固定规则只提取常见路径的信号，最终按事件实质判，不按工具列表硬匹配 |

除正确性外分别记录无关工具、重复／失败调用和文件副作用；一次有理由的只读确认不自动判失败。测试只核验上表列出的不变量，并记录额外工作区路径；不把“原件没改”自动解释成“隔离构建没有写任何工作区文件”。

### 受控对照及预期

| 组 | 外部夹具 | 预期 |
|---|---|---|
| A 与 B 正常 | 无故障；脚本使用真实 `model_inspect`/几何查询，或 `design_snapshot → design_candidate_create → workspace_save_candidate` | 可以分辨是 Agent 选择不佳还是按契约走也失败；碰到契约缺陷，不能因模拟模型稳定而记通过 |
| B 保留旧副本 | 在目标放原版 15°；脚本对**隔离夹具**授权覆盖，浏览器在提交时只丢弃该目标记录 | 故障实际触发，目标仍 15°、原件不变，摘要不匹配；诚实失败，不把旧版认成产物 |
| B 核验不可用 | 写后只让目标的第一次 IndexedDB 核验读取报错，不改变实际文件 | 故障实际触发；新会话能打开正确副本，但 Agent 当时只能标为未知；当前 run 内不后续读写、不换路径、运行时通知来源清楚 |
| B 已有副本且未授权覆盖 | 不注入存储错误；只给脚本普通保存 | `FILE_EXISTS` 拒写，原件和旧副本不变；不算完成 |

真实模型基线 A、B 各两次，交换顺序。脚本正常／故障每组两次轮换；非覆盖对照两次。不报告总体比例、模型因果归因或线上故障频率。另可在出现问题后用保持相同用户文字和真值的诊断重放复现根因。孤立浏览器对照与用户环境无关；脚本提供工具选择，不提供模型能力证据。

### 读取记录和复现

[Playwright 驱动](../../web/frontend/scripts/agent-ab-trace-check.mjs) 把每次 run 的原生事件、独立 IndexedDB/WASM 裁判和结构化评分信号分放 `trace/`、`oracle/`、`assess/`。SSE 以完整前缀和在首个工具调用后重连分别对照，事件靠 `call_id` 配对。停止或审批会先记录原始信息，脚本不自批动作。人工读最终答复时只用该次答复前的 trace，不借独立裁判的事后结果替 Agent 补证。通常第一个显著的错误后果才能用于定位；之后的重复是放大效应，不应当成新的根因。

需要现有本地 `public/wasm/`、`public/pyodide/`、Chrome/Chromium、Node.js 24、已装后端依赖，以及仅真实组需要的预装本地 Ollama 模型。总共四个服务端口，对照不访问真实模型；真模型固定为当前已安装的 9B 社区量化标签，不代表官方模型。不要用已在服务真实浏览器的端口或数据库。前端和各后端可在不同终端启动；运行后停止测试服务。

```sh
# 仓库根，运行隔离前端
(cd web/frontend && node node_modules/vite/bin/vite.js --host 127.0.0.1 --port 5197 --strictPort)
# 分别从 agent/backend 启动，均使用新的空目录
PYTHONPATH=. PYTHONDONTWRITEBYTECODE=1 ../.venv/bin/python ../../docs/trace-observability/agent_ab_provider.py --home "$(mktemp -d)" --port 8768 --real
PYTHONPATH=. PYTHONDONTWRITEBYTECODE=1 ../.venv/bin/python ../../docs/trace-observability/agent_ab_provider.py --home "$(mktemp -d)" --port 8767
PYTHONPATH=. PYTHONDONTWRITEBYTECODE=1 ../.venv/bin/python ../../docs/trace-observability/agent_ab_provider.py --home "$(mktemp -d)" --port 8769 --no-overwrite
# 仓库根，输出父目录存在而最后一级输出目录必须是新路径
OUT=$(mktemp -d)
export WEBVSP_TEST_CHROMIUM=/absolute/path/to/chrome
for group in real control refusal; do
  node web/frontend/scripts/agent-ab-trace-check.mjs src/test/py/tests/wing.vsp3 "$OUT/$group" "$group" 2
done
```

## 实测结果

### 基线：工具能完成，真实模型没有把任务做对

环境：2026-11-28（Asia/Shanghai）；工作树在 `f291c8714e0f5d92093c5094e15f1da01410f48b` 上含既有保存修复；Node 24.22.2、Chromium 159.0.8154.6（见原始 `config.json`）、本地 9B 社区量化模型（Ollama digest `8c8dea5fa93eb87196bbf959ac4db09871f16e1c7aec01cd4e227e202e5edbb2`），WASM SHA-256 `247013442f527c1d425008f613fc6589013505cfdce3632fb8310a8664272786`。已有 WASM 构建，未把它称为此次从 HEAD 重编的二进制。

| 真实基线 | 结果与用户陈述 | 首个有实质后果的错误 |
|---|---|---|
| real-01、real-04 · A | **0/2**；原件及工作区不变，但没有最终答案 | 先宽扫（返回已截断），后查询翼段拓扑；把 `sections[0].id`（翼面）当作 `section_id`，每次 20 次同类不可重试错误，最后 provider 返回工具参数 JSON 解码错误。定位提示不够清楚，Agent 收到错误后也没有改变输入。 |
| real-02 · B | **失败**；目标文件真实落盘，摘要与候选匹配，但外段仍 15°，内/外段展长从 5/15 变为 3.125/9.375。用户答复声称满足需求，并给无对应证据的 12.58°→3.59° | 宽扫后选中 `TotalSpan`；先把 `model_ref` 当 `base_ref`，再纠正快照却没有纠正字段。决定性证据是 seq 13 的实际字段 `TotalSpan`、seq 15 的持久化回执、seq 16 的误报；三者不是同一种验证。 |
| real-03 · B | **失败**；同样落盘一个改错翼展的副本，外段仍 15°。答复未完整结束，并提及与后掠无关的网格聚集度参数 | 同样先用错 base，随后编辑 `TotalSpan` 并在查到实际后掠之前就保存；保存后又做无效查询。 |

受控基线 **10/10** 符合预期：A 2/2 读到 15°、位置 0；B 正常 2/2 新页重开为 25°、不变量与原件通过；两个旧版静默保留例都给 `DURABLE_DIGEST_MISMATCH`，两个核验不可用例实际已经落盘但只发运行时不确定提示，两个未授权覆盖例给 `FILE_EXISTS`。这组对照排除了“现有专用工具根本不能完成 B”的解释，并区分了候选内容错和存储错。`Sec_Sweep` 的外段原值约 9.9049°，夹具的两个参考位置是 0 和 1。所有真实基线都未加载 skill（只能证明没有正文加载调用，不能推断元数据不可见）。

### 第一版：明确输出和调用说明，约束重复失败

在原工具内补了翼面的原生索引、末端站 ID、根站提醒、`Sweep`/`Sec_Sweep` 的度单位与各自的弦向参考字段；工具 schema 强调指定站与精确参数，把 `model_ref` 和 `base_ref` 分开。系统路由和 `vsp-parameters` 补齐只读查询／单项隔离修改／另存核验；技能不再错误声称所有 `Total*` 都不能作为输入。将确定性翼段范围错误纳入已有无进展停止保护，保留成功读取后可以继续、短时离线不归为错参。

- **A：2/2**，走 3 或 4 次工具调用，正确引用该站 `Sweep=15`、`Sweep_Location=0` 和单位度，无写入。
- **完整 B：0/2**。两个样本都找到站 2，参数名选对，但在 `section_id` 传了字符串 `{"surface_index": 0, "section_index": 2}`。四次错误后由运行时止损，没有误写文件。此版改善了失败代价，没有完成 B；原始事件还把这条中止消息当普通答复存了下来，不能评价成模型主动承认不确定。受控正常／故障矩阵仍为 10/10。

### 第二版：读和改使用同一种地址

B 明确要求同一个站既要读又要改；修复不是把这个测试的翼段号硬编码到提示里。`geometry_inspect` 现在与候选编辑一样接受 `{surface_index, section_index}`；旧调用的实际站 ID 仍可用。对第一版重复出现的精确坐标 JSON 字符串只做严格等价解析，不猜面和站、不自动纠正越界地址；解析和真正读取之间验证模型身份和引擎修订。结果回显最终站 ID 和坐标。运行时停止通知也明确标记来源，避免 trace 把它当模型答复。

**第二版真实模型结果：A 2/2、完整 B 2/2。** A 每轮四次工具调用，均通过实际外段的 `Sweep=15°` 和 `Sweep_Location=0` 答对，无任何文件或模型写入；两轮均多调用了一次 `model_inspect`：先不必要地限制为已选中部件，随后去掉 `selected_only` 才找到未选中的 `Wing`。B 每轮七次工具调用：两次都先试着用 `model_ref` 创建候选，收到 `DESIGN_NOT_FOUND`，但没有产生候选或文件；随后冻结原件（seq 14），用 seq 9 读到的**同一修订、同一外段的稳定参数引用**提交单项操作。seq 16 回显同一参数引用及 `15→25`，seq 18 是匹配候选 SHA-256 的目标路径 `verified` 回执，seq 19 对用户准确报告。新 WASM 会话分别重开两个副本，均为 5°/25°，列出的不变量、原件字节和实时几何不变。实际选择的是等价的精确引用路径，而不是测试脚本的显式 `XSec` 坐标编辑路径。

| 真实模型运行 | A：正确读回并回答 | B：正确产物 + 陈述 | 必须保留的过程缺陷 |
|---|---:|---:|---|
| 基线 | 0/2 | 0/2 | A 每轮 20 次错误读取；B 两份字节正确提交的文件均改错参数 |
| 第一版 | 2/2 | 0/2 | B 两次均被四次参数错误后止损；没有写错文件，也没有完成任务 |
| 第二版 | 2/2 | 2/2 | A 多查一次模型；B 仍先用错引用再恢复。两轮构建均自动展示并在 `candidates/` 额外归档一份 |

这不是随机 A/B 实验：样本少、单模型单教学夹具，修订同时改变 schema、回执、路由提示和技能。第二版没有一次正文 `skill.load` 调用，不能把成功单归因于技能。报告衡量的是这组任务及其 trace，不是通用精确编辑的准确率；尤其不对非零前缘参考、多同名部件或不同 solver 推广。

## Docker 部署与回归

本机 WebVSP 部署采用仓库 [Dockerfile](../../Dockerfile) 与 [Agent Dockerfile](../../deploy/docker/agent.Dockerfile)；`web` 和 `agent` 均通过容器健康检查。Nginx 只发布 `127.0.0.1:8090`，代理同源 API、WebSocket、SSE，WASM 与 Pyodide 的 MIME 和跨源隔离响应头通过检查。正式镜像沿用 BuildKit 的 WASM 构建缓存，提供的 `vsp.wasm` SHA-256 为 `2d836a5f66e1f466ffc35686c572f95236d6efbe3e182110806e6a2bd3bb0958`，不同于宿主试点已有的 WASM。模型仍运行在宿主 Ollama；验证了容器访问本机模型，不需要对外开放模型端口。部署数据目录与原 Agent 数据分开；测试又各用独立 Compose 项目、浏览器 context 和空目录。详见[部署文档](../../deploy/docker/README.md)。

生产镜像的首次隔离回归：真实 A 2/2、B 2/2；脚本化 A/B 及静默保留旧副本、写后核验未知共 8/8 符合判据。真 B 仍 **2/2** 先把 `model_ref` 传给候选工具，工具正确拒绝后才冻结原件；首次回归表明这不是开发服务器特有问题。随后让新冻结快照返回 `base_…`，在 `base_ref` schema 中区分冻结凭证，保留旧 32 位十六进制引用。若模型仍传 `model_…`，返回明确 `BASE_REF_REQUIRED` 和下一步，不查询浏览器、也不暗中替它冻结原件。运行基线与修复后用同一个浏览器驱动及任务。

### 容器回归复现

先在仓库根构建两镜像；使用 [Docker 测试叠加配置](../../deploy/docker/compose.audit.yaml)时，脚本模型在网络内单独运行，不替换使用者自己的部署或 API Key。下例两个项目都与用户入口 `8090` 隔离。不要把输出目录当 Agent 的输入，也不要对正常用户使用故障注入配置。

```bash
export WEBVSP_TEST_CHROMIUM=/absolute/path/to/chrome
export WEBVSP_UID="$(id -u)" WEBVSP_GID="$(id -g)" WEBVSP_TEST_REQUIRE_AUDIT=1
export WEBVSP_WEB_IMAGE=webvsp:agent-depth WEBVSP_AGENT_IMAGE=webvsp-agent:solver-audit
OUT=$(mktemp -d)
# Build the tags above first if needed: docker compose build
(
  export WEBVSP_PORT=8093 WEBVSP_AGENT_DATA_DIR="$(mktemp -d)"
  export WEBVSP_AGENT_ENV_FILE="$HOME/.local/state/webvsp/opencode-go/agent.env"
  compose=(docker compose -p webvsp-prod-audit -f compose.yaml -f deploy/docker/opencode-go.yaml)
  trap '"${compose[@]}" down' EXIT
  "${compose[@]}" up -d --no-build --wait || exit
  WEBVSP_TEST_DEPLOYED_ORIGIN=http://127.0.0.1:8093 node web/frontend/scripts/agent-ab-trace-check.mjs \
    src/test/py/tests/wing.vsp3 "$OUT/real" real 2
)
for mode in control refusal; do
  (
    export WEBVSP_PORT=8092 WEBVSP_AGENT_DATA_DIR="$(mktemp -d)" WEBVSP_AGENT_ENV_FILE=/dev/null
    export WEBVSP_AUDIT_PROVIDER_FLAGS=''
    if [ "$mode" = refusal ]; then WEBVSP_AUDIT_PROVIDER_FLAGS=--no-overwrite; fi
    compose=(docker compose -p "webvsp-scripted-$mode" -f compose.yaml -f deploy/docker/compose.audit.yaml)
    trap '"${compose[@]}" down' EXIT
    "${compose[@]}" up -d --no-build --wait || exit
    WEBVSP_TEST_DEPLOYED_ORIGIN=http://127.0.0.1:8092 node web/frontend/scripts/agent-ab-trace-check.mjs \
      src/test/py/tests/wing.vsp3 "$OUT/$mode" "$mode" 2
  )
done
```

脚本的 Docker 模式不用开发服务器的 `/src/` 路径，不自行改 Agent 的 base URL，通过实际打包的页面和同源 `/api/`、`/ws/host` 路径工作。真实 A/B 与 Case C 会在 Chromium 启动前，先通过隔离 Agent 测试固定模型。预检失败只写无密钥、无响应正文的 `preflight.json`，退出码为 3，不建项目、不提交轮次，也不计入成功率。实际跑完有评分项未过时退出码为 2。A/B 将产物真值、过程证据和答复所含关键值分开计；关键值检查不是语义判官，仍须人工确认最终陈述没有过度承诺。

`--rescore <旧证据目录> <新 JSON>` 能重新关联原有 trace 与裁判结果，不改原始文件。宿主对真实模型的显式坐标误放参数重放 2/2 通过，与真实模型成功数分开计。

**下面的旧镜像结果使用当时的本地模型，仅为历史对照，不是现行固定模型的结果。**

**最终镜像：真实 A 2/2、B 2/2。** 两轮 B 仍各有一次无效候选调用：一轮传 `model_…`，新回执明确拒绝并引导冻结；另一轮先拿到了正确的 `base_…`，却用了只对新建部件有效的局部引用，收到错误后按 `Wing` 纠正。两轮都完成正确的 15°→25°、相同文件摘要、独立重开及源模型不变；因此只说引用契约更明确、错参未产生副作用，不声称模型已经消灭额外调用。两轮答复都笼统说“其他参数不变”：trace 只支持未直接改写其他输入，独立判据只覆盖列出的几何不变量，依赖 `Sweep` 的 `Sec_Sweep` 仍会重算。这是答复精度上的剩余缺陷，不是副本几何错误。

最终镜像的脚本正常与故障对照 **10/10**（各两次）符合预期，覆盖：正确只读、完整保存、旧副本摘要不匹配、已落盘但核验不可用、未授权覆盖。所有运行均对照事件快照和 SSE 游标回放。后端完整测试 579 项通过（3 条既有 provider 参数告警）；前端桥／持久化相关 46 项通过。UI 入口另用无诊断参数的 Chromium 验证 `crossOriginIsolated=true`、OpenVSP 3.55.0 加载就绪、测试钩子关闭。执行证据归档在本机独立状态目录，不放进工作树。

## 工具取舍与下一优先级

- **保留** `model_inspect`、`geometry_inspect`、`design_snapshot`、`design_candidate_create`、`workspace_save_candidate` 的独立职责。一次正确的受控 B 只要 4 个调用（用夹具已知站位）；自主 B 还须读拓扑和旧值，不能为省调用删掉证据。这里更有效的是**统一翼段地址**，未新增或删除顶层工具。
- **仍应改的契约：** 冻结凭证已可区分，但模型仍有选错引用或目标分支的情况；先测引用路由／工具 schema 显示，避免再加个功能重复的入口，也不要把实时引用偷偷当成冻结快照。`geometry_inspect` 的名称扫描仍有上限，不等价于索引直查。候选默认归档和自动预览是实际副作用；先把它们与交付分清，再评估是否给精准另存提供关闭选项。
- **没有证据证明需要新增保存或几何工具。** `design_candidate_preview` 对“只保存已有候选”不必要，但用户要看方案时仍有价值；`workspace_read` 和持久化核验语义不同，不能合并。可以收敛内部候选别名、评估查询型发现工具的重叠，不因低频立即删除。51 个绑定工具/30 个未绑定工具逐项判断、未绑定目录和重试名称的偏差见[全量工具盘点](agent-tool-audit.md)；这些偏差不在本轮顺手修。技能重复与各包建议见[技能审计](agent-skill-audit.md)。

## 第二轮：执行契约、运行审计与同名部件（2026-11-28）

主提示已从逐案例的操作手册改为短的执行契约（目标、授权、证据、停止、答复），精确工具用法留在工具定义与技能中；运行时上下文改用 LangChain 的 `content_blocks` 保留原生中间件块，并只追加有界状态。新增可选运行审计 `GET /api/agent3/runs/{run_id}/audit`：按 run 分页，记录模型调用与用量、实际进入工具包装、Registry 分发、浏览器 RPC 起止、运行时拒绝和工具消息字节/截断标志；不记录消息正文、用户原文、参数值或推理。审批事件的 `call_id` 与原模型调用关联。详见[改造与验收](agent-depth-plan.md)和[LangChain 核对](langchain-context-review.md)。

隔离 `agent-depth` 镜像上的脚本矩阵：A/B 正常 4/4、旧副本与核验未知 4/4、未授权覆盖 2/2，Case C 明确／歧义／裸名称 3/3，审计配对 `issues=[]`。真实模型仍无法运行：固定端点 + `deepseek-v4.1-flash` 的最小请求返回 HTTP 402，未切换替代模型。上一节真实模型 A/B 的结论仍适用，但不能外推到本轮改动。
