# Docker Desktop Deployment

在 Windows Docker Desktop 的 **Linux containers** 模式下运行。项目可放在
WSL 的 `~/WebVSP`，从该目录执行命令即可；宿主机无需安装 Emscripten、PowerShell 或 Node。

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
  **不会**打包进镜像；`.dockerignore` 已排除 `.env` 与 `agent/.data`。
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
- 模型参数写入、报告下载鉴权、多用户账号仍未实现；VSPAERO 为单线程。
- 容器不保存浏览器工作区文件；工作区在浏览器内，关闭标签页前请下载副本。
