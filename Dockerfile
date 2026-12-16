# Full from-source WebVSP build (Emscripten OpenVSP WASM + Vite Chrome-109 SPA + FastAPI runtime).
# Used in CI where web/frontend/public/wasm/ is not checked into Git.
# For fast offline ARM64 packaging from prebuilt WASM, use deploy/docker/Dockerfile.
ARG NODE_BASE_IMAGE=node:22-bookworm-slim
ARG PYTHON_BASE_IMAGE=python:3.12-slim-bookworm
ARG UV_BASE_IMAGE=ghcr.io/astral-sh/uv:0.8.22

FROM --platform=$BUILDPLATFORM mcr.microsoft.com/powershell:7.5-ubuntu-24.04 AS powershell

FROM --platform=$BUILDPLATFORM emscripten/emsdk:6.0.12 AS engine
ARG HTTP_PROXY
ARG HTTPS_PROXY
ARG NO_PROXY
COPY --from=powershell /opt/microsoft/powershell/7 /opt/microsoft/powershell/7
ENV PATH="/opt/build-tools/bin:/opt/microsoft/powershell/7:${PATH}"
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        ccache ninja-build python3-venv libicu74 libssl3t64 libgssapi-krb5-2 \
    && python3 -m venv /opt/build-tools \
    && /opt/build-tools/bin/pip install --no-cache-dir cmake==4.4.4 \
    && rm -rf /var/lib/apt/lists/*

ARG BUILD_JOBS=2
ENV CMAKE_BUILD_PARALLEL_LEVEL=${BUILD_JOBS} \
    CCACHE_DIR=/root/.cache/ccache \
    CCACHE_MAXSIZE=2G \
    CCACHE_COMPILERCHECK=content
WORKDIR /src
COPY Libraries/ Libraries/
COPY src/cmake/VSP_Version.cmake src/cmake/
COPY web/wasm/toolchain.cmake web/wasm/build_wasm.ps1 web/wasm/
COPY web/wasm/fltk/ web/wasm/fltk/
RUN --mount=type=cache,target=/root/.cache/ccache \
    /bin/bash -c 'source /emsdk/emsdk_env.sh && pwsh -NoProfile -File web/wasm/build_wasm.ps1 -Stage libs'
RUN --mount=type=cache,target=/root/.cache/ccache \
    /bin/bash -c 'source /emsdk/emsdk_env.sh && pwsh -NoProfile -File web/wasm/build_wasm.ps1 -Stage fltk'
COPY src/ src/
COPY web/wasm/engine/ web/wasm/engine/
COPY examples/ examples/
COPY LICENSE README.md ./
RUN --mount=type=cache,target=/root/.cache/ccache \
    /bin/bash -c 'source /emsdk/emsdk_env.sh && pwsh -NoProfile -File web/wasm/build_wasm.ps1 -Stage vsp && cmake --build build/vsp-wasm --target vsp_wasm_smoke && node build/vsp-wasm/wasm_engine/vsp_wasm_smoke.js'
RUN set -e; for f in vsp vsp_worker vspaero vsploads; do \
        test -s "web/frontend/public/wasm/$f.js" || exit 1; \
        test -s "web/frontend/public/wasm/$f.wasm" || exit 1; \
    done

FROM --platform=$BUILDPLATFORM ${NODE_BASE_IMAGE} AS frontend
ARG HTTP_PROXY
ARG HTTPS_PROXY
ARG NO_PROXY
WORKDIR /web
COPY web/frontend/package.json web/frontend/package-lock.json ./
RUN --mount=type=cache,target=/root/.npm npm ci --ignore-scripts --no-audit --no-fund
COPY web/frontend/ ./
COPY --from=engine /src/src/geom_api/APIDefines.h /api-source/
COPY --from=engine /src/src/python_api/packages/openvsp/openvsp/ /python-source/openvsp/openvsp/
COPY --from=engine /src/src/python_api/packages/degen_geom/degen_geom/ /python-source/degen_geom/degen_geom/
COPY --from=engine /src/src/python_api/packages/utilities/utilities/ /python-source/utilities/utilities/
COPY --from=engine /src/examples/scripts/python_scripts/Constants.py /python-source/examples/scripts/python_scripts/Constants.py
ENV VSP_API_DIR=/api-source \
    VSP_PYTHON_PACKAGES_DIR=/python-source \
    VSP_EXAMPLES_DIR=/python-source/examples
COPY --from=engine /src/web/frontend/public/wasm/ public/wasm/
RUN SAME_ORIGIN=1 VITE_WEBVSP_AGENT_SAME_ORIGIN=1 npm run build

FROM ${UV_BASE_IMAGE} AS uv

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
COPY --from=frontend --chown=app:app /web/dist /app/static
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
