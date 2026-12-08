# Docker 运行与维护

从仓库根目录执行。Compose 启动 Nginx 静态页面和 Agent 服务，页面中的 OpenVSP、
FLTK GUI、Python 和 VSPAERO 都在浏览器运行。Agent 保存会话、证据和报告，通过 WebSocket
调用打开的页面。数据目录沿用 `agent/.data`。

## 首次启动

```sh
cp .env.example .env
cp agent/.env.example agent/.env
mkdir -p agent/.data
# 修改 agent/.env 中的 provider、model 和 API key
# 非 1000 UID/GID 的主机用户须相应修改 .env，确保数据目录可写
docker compose build
docker compose up -d --wait
./deploy/docker/smoke.sh
```

打开 `http://127.0.0.1:8090`。本机端口默认只绑定回环地址；远程使用需自行配置可信的
HTTPS 反向代理，因为 SharedArrayBuffer 需要安全上下文和跨源隔离。
无需宿主机安装 Emscripten、PowerShell、Node 或 Python 来构建镜像；HTTP 冒烟脚本需要
curl 和 Python 3。浏览器冒烟入口是 [browser-smoke.mjs](browser-smoke.mjs)。

## 配置来源

| 文件 / 变量 | 用途 |
| --- | --- |
| [根 `.env.example`](../../.env.example) → `.env` | Compose 端口、镜像、UID/GID、数据目录和 env 文件位置 |
| [Agent `.env.example`](../../agent/.env.example) → `agent/.env` | 模型服务地址、模型、API key、嵌入配置与 CORS |
| `WEBVSP_PORT` | HTTP 端口，默认 8090 |
| `WEBVSP_BUILD_JOBS` | 引擎并行编译数，默认 `web=2` / `vsp-worker=4`（`.env.example` 设为 `4`）；按内存调整 |
| `WEBVSP_UID` / `WEBVSP_GID` | 容器运行用户，默认 1000:1000 |
| `WEBVSP_AGENT_DATA_DIR` | 持久数据，默认 `./agent/.data` |
| `WEBVSP_AGENT_ENV_FILE` | Agent 配置文件，默认 `./agent/.env` |
| `WEBVSP_WEB_IMAGE` / `WEBVSP_AGENT_IMAGE` / `WEBVSP_NATIVE_WORKER_IMAGE` | 可选择版本镜像以升级或回滚 |
| `WEBVSP_AGENT_LLM_BASE_URL` / `LLM_MODEL` / `LLM_API_KEY` | 后两项同样带 `WEBVSP_AGENT_` 前缀；OpenAI-compatible provider |
| `WEBVSP_AGENT_REASONING_EFFORT` | 由所选模型支持的 reasoning 档位；未设置时后端默认为 `none`，`agent/.env.example` 模板设为 `low` |
| `WEBVSP_EMBED_PROVIDER` | `lexical` 不需要外部服务；其他实现见 Agent 配置 |
| `WEBVSP_EMBED_BASE_URL` | Docker 中的本机 Ollama 地址可设为 `http://host.docker.internal:11434` |
| `WEBVSP_AGENT_CORS_ORIGINS` | 逗号分隔来源；同源生产部署不依赖 CORS 放行 |
| `WEBVSP_ENGINE_EXECUTOR` | 引擎执行路由：默认 `auto`（优先多核 Native Sidecar，不可用时自动回退浏览器 WASM）、`browser` 或 `native` |
| `WEBVSP_NATIVE_WORKER_URL` | Native OpenMP + STEPCode Sidecar 地址，默认 `http://vsp-worker:8099` |
| `WEBVSP_NATIVE_NCPU` | Native Sidecar OpenMP 线程数，默认 `8` |
| `WEBVSP_NATIVE_MAX_CONCURRENCY` | Native Sidecar 最大并发作业数，默认 `2`（防 OpenMP 线程与内存超卖） |
| `WEBVSP_NATIVE_CACHE_MAX_BYTES` | Native Sidecar `/tmp/vsp-worker-cache` LRU 容量上限（字节），默认 `1073741824`（1 GiB） |

### 默认多核 Native OpenMP + STEPCode Sidecar（`vsp-worker`）

默认 `docker compose up -d --wait` 会同时启动 `web`、`agent` 和 `vsp-worker`，开箱支持 **STEP AP203（`.stp` 曲面及裁剪缝合实体）导出**、多核 OpenMP VSPAERO 及大文件离线分析/导出。容器内部已启用并发信号量、进程组超时强杀（防孤儿 `vspaero`）、1 GiB 默认 LRU 缓存淘汰及 `/app`/`/opt` 只读隔离。

若需关闭 Sidecar 仅以纯浏览器 WASM 运行，可设置 `WEBVSP_ENGINE_EXECUTOR=browser` 或停止 `vsp-worker`：`agent` 将自动检测并回退浏览器 WASM 执行端（IGES/STL/DegenGeom 照常导出，STEP 导出会明确提示需启动 `vsp-worker`）。

Compose 不再覆盖 env 文件中的 provider、reasoning 和 embedding 值。容器路径
`WEBVSP_AGENT_HOME=/data` 由 Compose 管理。Linux 宿主机映射通过 `host-gateway` 提供。
API key 不会打进镜像；不要把真实 env 文件、数据库或展开的 Compose 配置提交到仓库。

[opencode-go.yaml](opencode-go.yaml) 是显式的固定 provider 回归覆盖配置；普通部署无需使用。
当前已有部署如果使用此覆盖，升级时保留相同 `-p` 和 `-f` 参数，避免创建第二套服务。

## 构建方式

源码构建使用根 [Dockerfile](../../Dockerfile)：固定 Emscripten、CMake；第三方库及 FLTK
先构建，之后复制引擎 C++。修改 C++ 不再使库层失效。引擎阶段校验四套 JS/WASM（`vsp`、`vsp_worker`、`vspaero`、`vsploads`），并运行
原生模型 round-trip smoke。前端校验 vendored Python 源码和 Pyodide wheel 摘要。
Agent 通过 uv.lock frozen 安装，依赖先于业务代码复制，默认以普通用户启动。

仅当已有可信的同源生产 `dist` 时，可使用 [prebuilt-web.Dockerfile](prebuilt-web.Dockerfile)
打包。将 `dist/`、本目录的 `nginx.conf`、`SOURCE.txt` 和根 `LICENSE` 复制到临时构建上下文，
然后 `docker build -f deploy/docker/prebuilt-web.Dockerfile <临时上下文>`。
这不会编译或验证对应的 C++ 源码，不能替代源码构建。

## 升级、备份和回滚

先构建镜像，确认成功后停 Agent，确保 SQLite 无写入，再备份整个数据目录（包含
`agent.db`、`checkpoints.db`、WAL、artifacts、knowledge、jobs、builtin-skills），最后启动新版本。

```sh
docker compose build
docker compose stop
backup_dir="$HOME/.local/state/webvsp/backups/$(date -u +%Y%m%dT%H%M%SZ)"
mkdir -p "$backup_dir"
cp -a --reflink=auto agent/.data "$backup_dir/data"
docker compose up -d --wait
./deploy/docker/smoke.sh
```

Compose 不再向容器注入 embedding 默认值。升级前检查 `agent/.env`：若旧部署依赖宿主机
Ollama 而文件里没有地址，请补上
`WEBVSP_EMBED_BASE_URL=http://host.docker.internal:11434`（以及所需的
`WEBVSP_EMBED_PROVIDER` / `WEBVSP_EMBED_MODEL`）；否则容器会探测自身的
`127.0.0.1:11434`，失败后静默退化为 lexical 检索。显式使用 `lexical` 的部署不受影响。

数据库升级会在改动前以 SQLite backup API 留下版本备份；高于当前支持版本的数据库会拒绝
启动。这不能替代整个数据目录的运维备份。回滚需停服务、恢复匹配版本的数据备份并选择
旧镜像，再启动；不要用旧程序打开升级后的数据库，也不要让两套 Agent 写同一个目录。

Nginx 在所有路径发送 COOP/COEP/CORP；哈希 assets 长期 immutable，WASM/Pyodide 一小时
后重新验证，HTML 与 service worker 不缓存。WebSocket 代理超时 960 秒，日志轮转
10 MB × 3，Compose 停机宽限 20 秒。用 `docker compose logs --tail=100` 查看最近日志。

### Agent 观测与概念设计评估

生产仅在 `LANGSMITH_TRACING=true` 时发送追踪，显式 `false` 优先于历史
`LANGCHAIN_TRACING_V2`。密钥放在 `agent/.env`；不要放入镜像或 Git。
`WEBVSP_AGENT_TRACE_AUDIT=1` 保留本地操作审计，独立于远端追踪。
追踪包含 thread/session、WebVSP run、模型/版本与批次元数据；客户端对大附件、二进制和
凭据字段脱敏/限长。追踪故障不会重试原生写入。

模型获得固定 **10 个正交公开工具**（总 Schema ≤ 10,500 B：`vsp_inspect`、`vsp_edit`、`vsp_python`、`vsp_analyze`、`vsp_compare`、`vsp_render`、`workspace`、`design_ledger`、`knowledge`、`ask_user`）：`vsp_analyze` 支持同快照单次并行多模态批处理，`vsp_render` 提供四视图视觉自检，`design_ledger` 统一承载约束包线、NeuralFoil 2D→CST、Class II 重量/$V-n$、4 阶动态模态、IPOPT Pareto 与设计树血缘，`vsp_python` 在隔离候选中运行。
工程筛选或计算成功不自动证明任务可行、实际质量重心或动态稳定；缺失原生真值时严格阻断为 `unverified`。实时应用、覆盖/删除、实时 Python 与预算增加按动作审批；隔离 Python 不修改实时模型。

端到端验证收口为 4 条零重叠黄金 E2E（`web/frontend/scripts/e2e/e2e-*.mjs`），测试必须使用临时数据目录与独立端口；参见
[评估说明](../../agent/evals/README.md)、[当前平台规划](../../docs/agent-v2/OPENVSP_AGENT_PLATFORM_PLAN_V3.md)。
