# Deployment guide

WebVSP packages into one all-in-one container image (`webvsp-arm64.tar.gz`) that includes FastAPI, the Chrome-109-safe static frontend, OpenVSP WASM, vendored Pyodide wheels, built-in COOP/COEP/CORP and sandbox worker CSP headers, and embedded native headless OpenVSP 3.55.0 (OpenMP VSPAERO, STEP AP203 export, and native view rendering). Windows Docker Desktop and the air-gapped `linux/arm64` container cloud share the exact same [Dockerfile](Dockerfile), [entrypoint.sh](entrypoint.sh), [supervisor.py](supervisor.py), and single-container runtime contract with zero required environment variables, one exposed port (`8000`), one volume (`/data`), and no Docker Compose required.

By default, [supervisor.py](supervisor.py) starts the embedded `native_worker` on `127.0.0.1:8099` before starting FastAPI on port `8000`. You do not need a separate sidecar image for OpenMP VSPAERO or STEP AP203 export. Build the optional standalone worker image (`webvsp-worker-arm64.tar.gz`, port `8099`) when you need OS/filesystem isolation from `/data` for untrusted scripts or multi-node scaling.

## Unified runtime contract

| Item | Windows Docker Desktop | Air-gapped `linux/arm64` container cloud |
| --- | --- | --- |
| Dockerfile and flags | `deploy/docker/Dockerfile` + `buildx --provenance=false --sbom=false --load` | Same |
| Orchestration | Single `docker run` container (no Compose, no `.env`) | Single workload, 1 replica (no Compose) |
| Architecture | Default `linux/amd64`; pass `-Archive` to rehearse `linux/arm64` directly | `linux/arm64` |
| Container port | `8000` (mapped to `8090:8000` by default) | `8000` |
| Persistent volume | Named volume `webvsp-data:/data` (UID/GID `10001`) | Persistent volume `/data` writable by UID/GID `10001` |
| Required env vars | None | None |
| Health and entry | `GET /healthz`, `GET /api/health`, `GET /` | Same |

> **Fresh database note**: mount an **empty** `/data` volume on initial deployment. If `/data` is not writable by UID/GID `10001` or contains an incompatible database, `entrypoint.sh` exits immediately with an explicit remediation hint.

## 1. Windows Docker Desktop (local run and pre-intranet rehearsal)

Runs on Windows 10/11 Docker Desktop (Linux containers mode) with PowerShell 5.1+ and zero `.env` setup:

```powershell
# Mode A: build and start the single container locally (default linux/amd64, port 8090)
powershell -ExecutionPolicy Bypass -File deploy\windows-docker\start.ps1
# Custom port:
powershell -ExecutionPolicy Bypass -File deploy\windows-docker\start.ps1 -Port 9090

# Mode B (recommended before copying into the intranet): load and rehearse the final linux/arm64 archive
powershell -ExecutionPolicy Bypass -File deploy\windows-docker\start.ps1 -Archive deploy\output\<dir>\webvsp-arm64.tar.gz
```

Open `http://localhost:8090/`.

- Stop and keep data: `powershell -ExecutionPolicy Bypass -File deploy\windows-docker\stop.ps1`
- Stop and delete the data volume: `powershell -ExecutionPolicy Bypass -File deploy\windows-docker\stop.ps1 -RemoveVolumes`
- Consistent volume backup: `powershell -ExecutionPolicy Bypass -File deploy\windows-docker\backup.ps1`

## 2. Air-gapped `linux/arm64` container cloud

### Step 1: Build standalone `.tar.gz` archive(s) on an online build host

Prerequisites: Docker, Docker Buildx (with ARM64 binfmt/QEMU), Python 3.10+, and `gzip`.

```sh
# Default: builds 1 all-in-one archive (webvsp-arm64.tar.gz) with embedded native OpenVSP 3.55.0 from prebuilt public/wasm/
IMAGE_VERSION=v1 ./deploy/offline/build-cloud-arm64.sh

# Optional: also build a separate native worker archive for OS isolation or multi-node scaling:
IMAGE_VERSION=v1 ./deploy/offline/build-cloud-arm64.sh --with-worker
```

`build-cloud-arm64.sh` builds the frontend natively on `$BUILDPLATFORM` (`target: 'chrome109'`, `cssTarget: 'chrome109'`, `base: './'`), forwards proxies (mapping `localhost`/`127.0.0.1` to `host.docker.internal`), passes `--platform linux/arm64 --provenance=false --sbom=false --load`, exports one image per `.tar.gz`, and verifies `manifest.json`, `index.json`, `oci-layout`, `linux/arm64`, and layer completeness.

### Step 2 (recommended): Rehearse the exact ARM64 archive locally

```powershell
powershell -ExecutionPolicy Bypass -File deploy\windows-docker\start.ps1 -Archive deploy\output\<dir>\webvsp-arm64.tar.gz
```

### Step 3: Deploy on the container cloud

1. Import `webvsp-arm64.tar.gz` into the company container cloud image registry.
2. Create one workload:
   - Container port: `8000`
   - Replicas: `1` (SQLite allows one writer)
   - Persistent volume: mount an empty volume to `/data` writable by UID/GID `10001` (`fsGroup: 10001` or `chown 10001:10001`)
   - Required environment variables: **none**
3. Point the company intranet Nginx gateway to `webvsp:8000` (see [nginx.conf](nginx.conf) for the reference template with `pid /tmp/nginx.pid`, `/tmp/*_temp_path`, `aio off;`, `absolute_redirect off;`, `proxy_buffering off;`, `client_max_body_size 128m;`, `960s` timeouts, and WebSocket `/ws/host` upgrade).
   - For sub-path mounting (for example `/webvsp/`), also pass `proxy_set_header X-Forwarded-Prefix /webvsp;`.

### Windows 7 + Chrome 109 intranet notes

- The frontend compiles with Vite `target: 'chrome109'`, `cssTarget: 'chrome109'`, TypeScript `es2022`, plain-HTTP fallbacks for UUID and SHA-256, and zero external CDN requests.
- OpenVSP WASM uses browser pthreads (`SharedArrayBuffer`), which Chrome 109 enables only on cross-origin isolated trustworthy origins:
  - **Recommended**: terminate HTTPS on the company intranet Nginx. WebVSP already sends `Cross-Origin-Opener-Policy: same-origin` and `Cross-Origin-Embedder-Policy: require-corp` on every HTTP and WebSocket response.
  - **Plain HTTP workaround**: open `chrome://flags/#unsafely-treat-insecure-origin-as-secure` in Win7 Chrome 109, add the WebVSP origin (for example `http://10.x.x.x:8080`), enable, and relaunch Chrome. WebVSP shows an explicit top banner when cross-origin isolation is missing.

### Configure company private LLM models (`DeepSeek V4`, `Qwen 3.8`)

Open WebVSP, open **Settings -> Model Providers**, and edit **公司内网大模型 (DeepSeek V4 / Qwen 3.8)** or click **+ 新增供应商**:

- **API Base URL**: company OpenAI-compatible gateway (for example `http://10.x.x.x:8000/v1` or `https://llm.corp.internal/v1`).
- **API Key**: enter the API key, or leave blank for unauthenticated intranet vLLM/SGLang gateways.
- **Models**: click **拉取模型列表** or enter model IDs (`deepseek-v4, qwen3.8`) and select the default model.
- **Thinking Mode**: defaults to **关闭思考** for company private gateways (sends `thinking: {"type": "disabled"}` for DeepSeek V4 and `enable_thinking: false` + `chat_template_kwargs` for Qwen 3.8 so tool calling remains reliable).
- **TLS / Timeout / Headers**: check **跳过自签名 HTTPS 证书校验 (`verify_tls=false`)** for self-signed HTTPS, tune timeout seconds, or add custom `Header-Name: value` lines.
- Click **测试连接**, then **保存并启用**.

### Optional external `vsp-worker` for OS isolation or multi-node scaling

The all-in-one image runs native OpenVSP 3.55.0 internally on `127.0.0.1:8099` under the same non-root UID (`10001`) as FastAPI, which is suited for single-tenant or trusted intranet deployments. When stronger OS/filesystem isolation from `/data` is required for untrusted Python scripts, or when scaling native compute on separate nodes, deploy the standalone `webvsp-worker-arm64.tar.gz` image (`deploy/docker/vsp-worker.Dockerfile`, port `8099`, no `/data` mount, `read_only: true`, `cap_drop: [ALL]`) and set `WEBVSP_NATIVE_WORKER_URL=http://<worker-service-name>:8099` on the `webvsp` workload. When `WEBVSP_NATIVE_WORKER_URL` points to a non-loopback host (or `WEBVSP_EMBEDDED_NATIVE_WORKER=0` is set for same-pod Kubernetes sidecars), [supervisor.py](supervisor.py) skips the embedded worker automatically.

## 3. Optional environment variables

| Variable | Default | Purpose |
| --- | --- | --- |
| `PORT` | `8000` | Container listen port |
| `WEBVSP_AGENT_HOME` | `/data` | Persistent SQLite, artifacts, knowledge, and project data directory |
| `WEBVSP_EMBED_PROVIDER` | `lexical` | Built-in offline lexical search (`lexical`, `ollama`, or `openai_compat`) |
| `WEBVSP_NATIVE_WORKER_URL` | `http://127.0.0.1:8099` | Embedded loopback native OpenVSP worker by default. Point to `http://vsp-worker:8099` for an external worker, or set empty to disable native worker. |
| `WEBVSP_EMBEDDED_NATIVE_WORKER` | `1` | Set `0` to skip launching the embedded loopback worker (for example, when using a sibling container on `127.0.0.1:8099` in the same Kubernetes pod) |
| `WEBVSP_NATIVE_READY_TIMEOUT_S` | `60` | Seconds [supervisor.py](supervisor.py) waits for embedded `native_worker` `/healthz` before aborting (useful to increase under slow QEMU emulation) |
| `WEBVSP_ENGINE_EXECUTOR` | `auto` | Set `browser` to disable the embedded native worker and force browser WASM execution |
| `WEBVSP_AGENT_LLM_BASE_URL` / `MODEL` / `API_KEY` | unset | Optional initial LLM defaults before saving providers in the UI |
| `WEBVSP_AGENT_LLM_VERIFY_TLS` | `1` | Set `0` to disable TLS verification globally for self-signed HTTPS LLM gateways |
| `WEBVSP_AGENT_LLM_TIMEOUT_S` | `180` | Global LLM request timeout in seconds |

## 4. Smoke verification

```sh
curl -fsS http://HOST:PORT/healthz
curl -fsS http://HOST:PORT/api/health
./deploy/docker/smoke.sh http://HOST:PORT
```

Linux/WSL Compose convenience entry point remains in root [compose.yaml](../../compose.yaml). Browser smoke entry point: [browser-smoke.mjs](browser-smoke.mjs). For Agent baseline architecture, see [agent-baseline.md](../../docs/architecture/agent-baseline.md).
