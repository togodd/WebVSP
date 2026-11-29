# Docker Desktop Deployment

在 Linux Docker 或 Windows Docker Desktop 的 **Linux containers** 模式下运行。项目可放在
WSL 的 `~/WebVSP`，从仓库根目录执行命令；完整镜像构建无需在宿主机安装 Emscripten、PowerShell 或 Node。

现在由两个服务组成：

| 服务 | 内容 | 端口 |
|---|---|---|
| `web` | Nginx + 前端 + WebAssembly 引擎（vsp / vspaero / vsploads） | 发布到 `127.0.0.1:8090` |
| `agent` | Agent 后端：LangChain、事件流、工作区工具、隔离式 VSPAERO 作业 | 仅集群内 `8765`，由 Nginx 反向代理 `/api/`、`/ws/host` |

前端以同源方式访问 `/api/...` 和 `/ws/host`（构建参数 `VITE_WEBVSP_AGENT_SAME_ORIGIN=1`），
因此浏览器不需要跨域配置，Agent 也不需单独发布端口。

## Build and start

```bash
cd ~/WebVSP
docker compose up -d --build
docker compose ps
```

在 **Windows 浏览器**打开 <http://localhost:8090>。首次构建会下载工具链并编译完整
OpenVSP/VSPAERO，耗时取决于网络与机器性能；之后只重建变化层。

构建代理（仅构建阶段需要）：

```bash
docker compose build \
  --build-arg HTTP_PROXY=http://host.docker.internal:10808 \
  --build-arg HTTPS_PROXY=http://host.docker.internal:10808
```

## Agent 配置与数据

- LLM 凭据来自 `agent/.env`（`WEBVSP_AGENT_LLM_*`），通过 compose `env_file` 注入，
  **不会**打包进镜像；`.dockerignore` 已排除 `.env` 与 `agent/.data`。用
  `WEBVSP_AGENT_ENV_FILE` 指向其他文件，避免隔离测试使用已有凭据。Compose 层的模型 URL
  用宿主环境变量 `WEBVSP_AGENT_LLM_BASE_URL`（或 Compose 的 `.env`）设置。
- Agent 数据目录默认绑定挂载宿主机的 `./agent/.data` 到容器 `/data`：
  `agent.db`、`checkpoints.db`、`artifacts/`、`skills`、知识库索引都在宿主机上，
  重建镜像或删除容器不会丢失。可用 `WEBVSP_AGENT_DATA_DIR` 指向其他目录。
- 容器以宿主机当前用户（默认 `1000:1000`）运行，避免在数据目录留下 root 文件；
  如宿主机 UID 不同，设置 `WEBVSP_UID`、`WEBVSP_GID`。
- 知识库嵌入默认使用宿主机 Ollama：`WEBVSP_EMBED_BASE_URL` 调整为
  `http://host.docker.internal:11434`，并让 Ollama 监听可被 Docker 访问的地址
  （配置见下）。嵌入服务临时不可用时，检索回退到全文检索，**不会**删除已有的
  向量表；恢复服务后在 Agent 的「资源 → 知识库」执行「重建索引」即可。

### 让容器访问宿主机 Ollama

```bash
# WSL 中，以 WSL 网卡地址监听（Docker Desktop 容器可经宿主机路由访问）
OLLAMA_HOST=0.0.0.0:11434 ollama serve
# Windows 防火墙如拦截，放行该端口一次即可
```

验证：

```bash
docker compose exec agent python -c "import os,urllib.request;print(urllib.request.urlopen(os.environ['WEBVSP_EMBED_BASE_URL']+'/api/tags',timeout=5).status)"
```

## 本机 Ollama 独立部署

如果 `host.docker.internal` 已能访问本机 Ollama，不需要改变 Ollama 的监听地址。
仓库不保存本机模型或云端密钥的 env 文件；请自己创建权限为 0600 的私有文件（放在仓库和镜像之外），
按需填入模型端点、模型名和 key。单独的数据目录不会碰仓库里的原有 Agent 数据和技能。

```bash
export WEBVSP_AGENT_DATA_DIR="${XDG_STATE_HOME:-$HOME/.local/state}/webvsp/docker-local"
mkdir -p -m 700 "$WEBVSP_AGENT_DATA_DIR"
export WEBVSP_AGENT_ENV_FILE=/absolute/private/path/webvsp-local.env
export WEBVSP_DOCKER_EMBED_BASE_URL=http://host.docker.internal:11434
export WEBVSP_UID="$(id -u)" WEBVSP_GID="$(id -g)"
docker compose -p webvsp-local up -d --build --wait
curl -fsS http://127.0.0.1:8090/api/health
```

`WEBVSP_DOCKER_EMBED_BASE_URL` 是 Compose 的宿主侧变量；容器内实际使用
`WEBVSP_EMBED_BASE_URL`。没有可达的嵌入服务时使用 `WEBVSP_EMBED_PROVIDER=lexical`，不要假设
UI 的重新索引会重新探测 Ollama。

前端只发布到本机回环；应用没有多用户鉴权，不要直接公开部署。若 Linux Docker 不提供
`host.docker.internal` 或不能访问宿主只监听回环的模型，使用可达的私有模型网关，而不是直接将 Ollama 暴露到公网。Docker Desktop 如报 WSL 的凭证助手 `exec format error`，可以为这里用到的公开镜像单独使用临时、空的 `DOCKER_CONFIG`；不用改现有 Docker 登录配置。

有预构建 WASM 时可临时打包，不声称等同全源码编译：使用 `VITE_WEBVSP_AGENT_SAME_ORIGIN=1 npm run build` 生成前端，从仓库根将 `web/frontend/dist` 内容放入新构建目录的 `dist/`，同时复制 `deploy/docker/nginx.conf`、`deploy/docker/SOURCE.txt`、`LICENSE` 到这个构建目录根。用 [备用 Dockerfile](prebuilt-web.Dockerfile) 构建并设置 `WEBVSP_WEB_IMAGE`；普通 [Dockerfile](../../Dockerfile) 仍是正式构建路径。

## 端口与变量

```bash
WEBVSP_PORT=8091 docker compose up -d          # 修改发布端口
WEBVSP_BUILD_JOBS=2 docker compose up -d --build   # 降低并发，省内存
WEBVSP_AGENT_DATA_DIR=/mnt/data/webvsp docker compose up -d
```

也可在仓库根目录 `.env` 设置这些变量。

## Stop, upgrade, rollback

```bash
docker compose stop
docker compose logs --tail=100 web agent
docker compose up -d --build              # 升级
docker compose down                        # 删除容器与网络，保留镜像与 ./agent/.data
```

升级 Agent 前建议停止宿主机上同端口运行的开发后端，避免两个进程同时写同一个 SQLite 数据库。

回退镜像（升级前先保留旧版本）：

```bash
docker tag webvsp:local webvsp:rollback
docker compose up -d --build
# 需要回退时
docker tag webvsp:rollback webvsp:local && docker compose up -d web
```

## Validation

```bash
curl -fsS  http://127.0.0.1:8090/healthz
curl -fsS  http://127.0.0.1:8090/api/health
curl -fsSI http://127.0.0.1:8090/wasm/vsp.wasm | grep -iE 'content-type|cross-origin'
```

应分别返回 `ok`、`{"status":"ok",...,"host":false}`（页面连接后为 `true`）、
`application/wasm` 与 `Cross-Origin-Opener-Policy: same-origin` /
`Cross-Origin-Embedder-Policy: require-corp`。

浏览器需要 WebGL2、WebAssembly 和跨源隔离后的 SharedArrayBuffer；请用 `localhost`
访问，不要改成局域网 HTTP 地址。

## 已实现与限制

- 工作区清理为可撤销的回收站操作，回执保存在浏览器 IndexedDB；Agent 通过本轮浏览器
  会话读取同一工作区。
- Agent 可读取当前模型、提交隔离式迎角扫描（独立 Worker + 独立 VSPAERO 进程），
  结果带模型快照摘要与残差，并按作业 ID 查询。求解器不支持带地面效应的快照。
- Agent 可以编辑隔离候选，再将候选另存到浏览器工作区；`apply` 另有审批，不等于另存。报告下载鉴权、多用户账号未实现；VSPAERO 为单线程。
- 工作区保存在该浏览器和入口域名的 IndexedDB，不在 `/data`；清除站点数据或换浏览器不会带过去，需要时下载副本。
- [Agent A/B 端到端审计](../../docs/trace-observability/agent-ab.md)包括通过同源 Docker 服务做故障回归，不需发布后端端口。

## 固定模型测试与运行审计（2026-11-29 更新）

`opencode-go.yaml` 把 Agent 的模型和端点固定为 `deepseek-v4.1-flash` 与
`https://opencode.ai/inference/go/openai/v1`（`WEBVSP_AGENT_FIXED_PROVIDER=1`）。此时
`PUT /api/agent3/provider` 返回 409；`POST /api/agent3/provider/test` 只允许测试当前固定端点/模型，
测试不同的端点或模型才返回 409。数据库里保存过的旧 provider 设置也不会覆盖环境变量。密钥只从
`WEBVSP_AGENT_ENV_FILE` 指向的私有文件读取（保持 0600、位于仓库和镜像之外）。

固定模式使用 OpenCode Go 额度；PAYG 路线（`…/inference/openai/v1`）单独计费，余额不足时返回
**HTTP 402**。402 及其他上游失败会作为 `run.status=failed` 和结构化错误事件出现；上游 HTTP 状态
单独列为 `provider_http_status`，不会暴露供应商原始正文、重试 402 或静默回退到其他模型。连接测试
接口的外层状态为 502，使用 `detail` 中的结构化字段区分上游失败。2026-11-28 的审计记录保留了当时
PAYG 402 的证据，不能当作当前固定路线的状态。

`compose.audit.yaml` 另开可选的运行审计（`WEBVSP_AGENT_TRACE_AUDIT=1`），按 run 记录模型调用
及用量、工具包装进入/返回、Registry 分发、浏览器 RPC 起止与运行时拒绝，不含消息正文或推理。异步 VSPAERO 作业另记录后台采集开始／结束、轮询次数与已存产物 ID；结束事件可能晚于聊天轮次，且不代替作业状态或收敛检查。
读取：`GET /api/agent3/runs/{run_id}/audit?after=0&limit=100`，返回
`{run_id, recorded, items, next_after}`；`recorded=false` 表示该轮未开启采集或历史无数据。
测试镜像与证据归档目录：`webvsp:agent-depth` / `webvsp-agent:agent-depth`，
`~/.local/state/webvsp/agent-depth-2026-11-28/`。
