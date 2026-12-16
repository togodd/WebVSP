# All-in-one WebVSP image (FastAPI + Chrome-109-safe SPA + OpenVSP WASM + vendored Pyodide).
# Works offline out of the box with zero required env vars: expose port 8000 and mount /data.
ARG NODE_BASE_IMAGE=node:22-bookworm-slim
ARG PYTHON_BASE_IMAGE=python:3.12-slim-bookworm
ARG UV_BASE_IMAGE=ghcr.io/astral-sh/uv:0.8.22

# Build static frontend natively on the build host architecture (avoids slow QEMU Node builds).
FROM --platform=$BUILDPLATFORM ${NODE_BASE_IMAGE} AS web-builder
ARG HTTP_PROXY
ARG HTTPS_PROXY
ARG NO_PROXY

WORKDIR /web
COPY web/frontend/package.json web/frontend/package-lock.json ./
RUN --mount=type=cache,target=/root/.npm npm ci --ignore-scripts --no-audit --no-fund

COPY web/frontend/ ./
COPY src/geom_api/APIDefines.h /api-source/
COPY src/python_api/packages/openvsp/openvsp/ /python-source/openvsp/openvsp/
COPY src/python_api/packages/degen_geom/degen_geom/ /python-source/degen_geom/degen_geom/
COPY src/python_api/packages/utilities/utilities/ /python-source/utilities/utilities/
COPY examples/scripts/python_scripts/Constants.py /python-source/examples/scripts/python_scripts/Constants.py

ENV VSP_API_DIR=/api-source \
    VSP_PYTHON_PACKAGES_DIR=/python-source \
    VSP_EXAMPLES_DIR=/python-source/examples

RUN set -eu; \
    for f in vsp vsp_worker vspaero vsploads; do \
        test -s "public/wasm/$f.js" || { echo "Missing prebuilt public/wasm/$f.js"; exit 1; }; \
        test -s "public/wasm/$f.wasm" || { echo "Missing prebuilt public/wasm/$f.wasm"; exit 1; }; \
    done; \
    SAME_ORIGIN=1 VITE_WEBVSP_AGENT_SAME_ORIGIN=1 npm run build; \
    test -s dist/pyodide/pyodide.mjs

FROM ${UV_BASE_IMAGE} AS uv

# Build locked Python environment for target architecture and prune non-runtime bloat.
FROM ${PYTHON_BASE_IMAGE} AS py-builder
ARG HTTP_PROXY
ARG HTTPS_PROXY
ARG NO_PROXY

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_PROJECT_ENVIRONMENT=/app/.venv

COPY --from=uv /uv /usr/local/bin/uv
WORKDIR /app
COPY agent/backend/pyproject.toml agent/backend/uv.lock ./

RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --no-extra dev --no-install-project \
    && find /app/.venv -type d \( -name '__pycache__' -o -name 'tests' -o -name 'sample_data' \) -prune -exec rm -rf {} + \
    && find /app/.venv -type f \( -name '*.pyc' -o -name '*.pyo' -o -name '*.a' -o -name '*.c' -o -name '*.cpp' -o -name '*.h' -o -name '*.hpp' -o -name '*.pxd' -o -name '*.pyx' \) -delete \
    && /app/.venv/bin/python -c "import fastapi, uvicorn, openai, httpx, pypdf, sqlite_vec, numpy, scipy, aerosandbox, casadi, ambiance, pint, PIL; print('Backend runtime imports OK')"

FROM ${PYTHON_BASE_IMAGE} AS runtime
ARG HTTP_PROXY
ARG HTTPS_PROXY
ARG NO_PROXY

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    MPLBACKEND=Agg \
    PATH="/app/.venv/bin:${PATH}" \
    WEBVSP_AGENT_HOME=/data \
    WEBVSP_STATIC_DIR=/app/static \
    WEBVSP_EMBED_PROVIDER=lexical

RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd --system --gid 10001 app \
    && useradd --system --uid 10001 --gid app --home-dir /app --shell /usr/sbin/nologin app \
    && mkdir -p /app /data \
    && chown app:app /app /data

WORKDIR /app
COPY --from=py-builder --chown=app:app /app/.venv /app/.venv
COPY --chown=app:app agent/backend/app/ /app/app/
COPY --chown=app:app agent/skills/ /app/skills/
COPY --chown=app:app \
    web/frontend/src/python/python/vspkit*.py \
    web/frontend/src/python/python/openvsp_live.py \
    web/frontend/src/python/python/live_api_table.py \
    web/frontend/src/python/python/enum_table.py \
    /app/app/agent3/design/python_surface/
COPY --from=web-builder --chown=app:app /web/dist /app/static
COPY --chown=app:app LICENSE /app/static/LICENSE
COPY --chown=app:app deploy/docker/SOURCE.txt /app/static/SOURCE.txt
COPY deploy/docker/entrypoint.sh /app/entrypoint.sh
RUN sed -i 's/\r$//' /app/entrypoint.sh && chmod 755 /app/entrypoint.sh && chmod -R a+rX /app/app /app/skills /app/static

USER app
EXPOSE 8000
VOLUME ["/data"]
HEALTHCHECK --interval=20s --timeout=5s --start-period=15s --retries=4 \
    CMD ["python", "-c", "from urllib.request import urlopen; urlopen('http://127.0.0.1:8000/api/health', timeout=3)"]

ENTRYPOINT ["/app/entrypoint.sh"]
