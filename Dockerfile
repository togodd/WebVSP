# Full from-source all-in-one WebVSP build (Emscripten OpenVSP WASM + Vite Chrome-109 SPA +
# FastAPI runtime + native headless OpenVSP 3.55.0 + OpenMP VSPAERO + STEPCode AP203 + native_worker).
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

# Build native headless OpenVSP 3.55.0 (_vsp.so + OpenMP vspaero/vsploads + STEPCode AP203).
FROM ${PYTHON_BASE_IMAGE} AS native-vsp-builder

ARG BUILD_JOBS=4
ARG HTTP_PROXY
ARG HTTPS_PROXY
ARG NO_PROXY
ARG STEPCODE_URL=https://github.com/OpenVSP/OpenVSP/raw/OpenVSP_3.55.0/Libraries/stepcode-4897d6118a9b.zip
ARG STEPCODE_SHA256=f0cb11641d5b6d6b4e277443449974698e58f673c48d9443885e13e7faf2088d

ENV DEBIAN_FRONTEND=noninteractive \
    CMAKE_BUILD_PARALLEL_LEVEL=${BUILD_JOBS} \
    CCACHE_DIR=/root/.cache/ccache \
    CCACHE_MAXSIZE=2G

RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        build-essential cmake ninja-build swig ccache binutils \
        libgomp1 libxml2-dev python3-dev python3-numpy \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /src
COPY Libraries/ Libraries/
COPY src/cmake/VSP_Version.cmake src/cmake/

# Fetch pinned upstream OpenVSP 3.55.0 STEPCode archive (AP203) with SHA-256 check.
RUN python3 -c "import hashlib, pathlib, urllib.request; \
dst = pathlib.Path('/src/Libraries/stepcode-4897d6118a9b.zip'); \
req = urllib.request.Request('${STEPCODE_URL}', headers={'User-Agent': 'WebVSP-Builder/1.0'}); \
data = urllib.request.urlopen(req, timeout=120).read(); \
got = hashlib.sha256(data).hexdigest(); \
assert got == '${STEPCODE_SHA256}', f'STEPCode SHA-256 mismatch: {got}'; \
dst.write_bytes(data); \
print('Verified STEPCode archive:', len(data), 'bytes')"

RUN --mount=type=cache,target=/root/.cache/ccache \
    cmake -S Libraries -B /build/libs -G Ninja \
        -DCMAKE_BUILD_TYPE=Release \
        -DCMAKE_C_COMPILER_LAUNCHER=ccache \
        -DCMAKE_CXX_COMPILER_LAUNCHER=ccache \
        -DVSP_NO_GRAPHICS=ON \
        -DVSP_NO_STEP=OFF \
        -DVSP_USE_SYSTEM_LIBXML2=ON \
    && cmake --build /build/libs -j ${BUILD_JOBS}

COPY src/ src/

RUN --mount=type=cache,target=/root/.cache/ccache \
    cmake -S src -B /build/vsp -G Ninja \
        -DCMAKE_BUILD_TYPE=Release \
        -DCMAKE_C_COMPILER_LAUNCHER=ccache \
        -DCMAKE_CXX_COMPILER_LAUNCHER=ccache \
        -DVSP_LIBRARY_PATH=/build/libs \
        -DVSP_NO_GRAPHICS=ON \
        -DVSP_NO_STEP=OFF \
        -DVSP_NO_VSPAERO=OFF \
        -DVSP_NO_VSPAERO_OPT=ON \
        -DVSP_NO_API_WRAPPERS=ON \
        -DVSP_NO_HELP=ON \
        -DVSP_NO_DOC=ON \
        -DVSP_COPY_API=ON \
        -DWEBVSP_PRODUCTION_BUILD=ON \
    && cmake --build /build/vsp --target copy_api vspaero vsploads -j ${BUILD_JOBS}

# Build the native Python 3.12 openvsp extension (_vsp.so + vsp.py) via SWIG.
RUN --mount=type=cache,target=/root/.cache/ccache \
    set -eu; \
    pip install --no-cache-dir "numpy>=2.1,<3" "six>=1.16,<2"; \
    mkdir -p /build/py /opt/openvsp/openvsp; \
    PY_INC="$(python3 -c 'import sysconfig; print(sysconfig.get_path("include"))')"; \
    NP_INC="$(python3 -c 'import numpy; print(numpy.get_include())')"; \
    swig -python -c++ -outdir /build/py -o /build/py/vsp_wrap.cxx \
        -I/build/vsp/api/include \
        -I/src/src/geom_api \
        -I/src/src/util_api \
        -I/src/src/geom_core \
        -I/src/src/util \
        /src/src/geom_api/vsp_python.i; \
    LIBS="$(tr '\n' ' ' < /build/vsp/api/liblist.txt)"; \
    ccache g++ -O2 -std=c++17 -shared -fPIC \
        -DVSP_NO_GRAPHICS -DSC_STATIC -DWEBVSP_PRODUCTION_BUILD \
        -I"${PY_INC}" -I"${NP_INC}" \
        -I/build/vsp/api/include \
        -I/src/src/geom_api -I/src/src/util_api -I/src/src/geom_core -I/src/src/util \
        -I/build/libs/EIGEN-prefix/include/eigen3 \
        /build/py/vsp_wrap.cxx \
        -Wl,--start-group ${LIBS} -Wl,--end-group \
        -lxml2 -lpthread -lm -ldl \
        -o /opt/openvsp/openvsp/_vsp.so; \
    cp /build/py/vsp.py /opt/openvsp/openvsp/vsp.py; \
    cp /src/src/python_api/packages/openvsp/openvsp/*.py /opt/openvsp/openvsp/; \
    cp -r /src/src/python_api/packages/degen_geom/degen_geom /opt/openvsp/degen_geom; \
    cp -r /src/src/python_api/packages/utilities/utilities /opt/openvsp/utilities; \
    printf 'from .vsp import *\nfrom . import vsp as _vsp_mod\nfrom . import degen_geom_parse, surface_patches, utilities\nfrom .degen_geom_parse import parse_degen_geom\nfrom .surface_patches import Surface, SurfaceComponent, SurfacePatch, export_surface_patches\nfrom .utilities import get_wing_reference_quantities, parse_results_object\n' > /opt/openvsp/openvsp/__init__.py; \
    cp /build/vsp/vsp_aero/Solver/vspaero /usr/local/bin/vspaero; \
    cp /build/vsp/vsp_aero/Adb2Load/vsploads /usr/local/bin/vsploads; \
    chmod 0755 /usr/local/bin/vspaero /usr/local/bin/vsploads; \
    strip --strip-unneeded /opt/openvsp/openvsp/_vsp.so /usr/local/bin/vspaero /usr/local/bin/vsploads; \
    ldd /usr/local/bin/vspaero | grep -i gomp; \
    PYTHONPATH=/opt/openvsp python3 -c "import pathlib, openvsp as vsp, degen_geom, utilities; \
assert hasattr(vsp, 'parse_results_object') and hasattr(vsp, 'parse_degen_geom') and hasattr(vsp, 'get_wing_reference_quantities'); \
print('OpenVSP native:', vsp.GetVSPVersion()); \
vsp.AddGeom('WING'); vsp.Update(); \
p = pathlib.Path('/tmp/selftest.stp'); \
vsp.ExportFile(str(p), 0, vsp.EXPORT_STEP); \
txt = p.read_text(encoding='utf-8', errors='replace'); \
assert txt.startswith('ISO-10303-21;') and 'B_SPLINE_SURFACE_WITH_KNOTS' in txt and 'END-ISO-10303-21;' in txt, 'STEP self-test failed'; \
p.unlink(); \
pathlib.Path('/opt/openvsp/.step_enabled').write_text('ap203\n', encoding='utf-8'); \
print('Verified native STEP AP203 export:', len(txt), 'bytes')"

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
    && /app/.venv/bin/python -c "import fastapi, uvicorn, openai, httpx, pypdf, sqlite_vec, numpy, scipy, aerosandbox, casadi, ambiance, pint, PIL, six; print('Backend runtime imports OK')"

FROM ${PYTHON_BASE_IMAGE} AS runtime
ARG HTTP_PROXY
ARG HTTPS_PROXY
ARG NO_PROXY
ENV DEBIAN_FRONTEND=noninteractive \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    MPLBACKEND=Agg \
    PATH="/app/.venv/bin:${PATH}" \
    WEBVSP_AGENT_HOME=/data \
    WEBVSP_STATIC_DIR=/app/static \
    WEBVSP_EMBED_PROVIDER=lexical \
    WEBVSP_NATIVE_WORKER_URL=http://127.0.0.1:8099 \
    WEBVSP_NATIVE_CACHE_DIR=/tmp/vsp-worker-cache \
    WEBVSP_NATIVE_RUNS_DIR=/tmp/vsp-worker-runs \
    WEBVSP_NATIVE_MAX_CONCURRENCY=2 \
    WEBVSP_NATIVE_CACHE_MAX_BYTES=1073741824

RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates libgomp1 libxml2 fonts-dejavu-core \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd --system --gid 10001 app \
    && useradd --system --uid 10001 --gid app --home-dir /app --no-create-home --shell /usr/sbin/nologin app \
    && mkdir -p /app /data /tmp/vsp-worker-cache /tmp/vsp-worker-runs

WORKDIR /app
COPY --from=native-vsp-builder /usr/local/bin/vspaero /usr/local/bin/vspaero
COPY --from=native-vsp-builder /usr/local/bin/vsploads /usr/local/bin/vsploads
COPY --from=native-vsp-builder /opt/openvsp /opt/openvsp
COPY --from=py-builder /app/.venv /app/.venv
COPY agent/backend/app/ /app/app/
COPY agent/skills/ /app/skills/
COPY \
    web/frontend/src/python/python/vspkit*.py \
    web/frontend/src/python/python/openvsp_live.py \
    web/frontend/src/python/python/live_api_table.py \
    web/frontend/src/python/python/enum_table.py \
    /app/app/agent3/design/python_surface/
COPY web/frontend/src/python/python/vspkit*.py /opt/vspkit/
COPY examples/scripts/python_scripts/Constants.py /opt/vspkit/Constants.py
COPY agent/native_worker/ /app/native_worker/
COPY --from=frontend /web/dist /app/static
COPY LICENSE /app/static/LICENSE
COPY deploy/docker/SOURCE.txt /app/static/SOURCE.txt
COPY deploy/docker/supervisor.py /app/supervisor.py
COPY deploy/docker/entrypoint.sh /app/entrypoint.sh

# Verify fonts + native OpenVSP bindings under the unified venv, then lock down permissions.
RUN sed -i 's/\r$//' /app/entrypoint.sh /app/supervisor.py \
    && chmod 755 /app/entrypoint.sh /app/supervisor.py \
    && /app/.venv/bin/python -c "from pathlib import Path; from PIL import ImageFont; d = Path('/usr/share/fonts/truetype/dejavu'); [ImageFont.truetype(str(d / f), 12) for f in ('DejaVuSans.ttf', 'DejaVuSansMono.ttf')]" \
    && PYTHONPATH=/opt/openvsp:/opt/vspkit:/app /app/.venv/bin/python -c "import openvsp as vsp, degen_geom, utilities, vspkit, native_worker.server; assert (vsp.GetVSPVersion() or '').strip(); print('Embedded native_worker runtime imports OK:', vsp.GetVSPVersion())" \
    && chown -R root:root /app /opt/openvsp /opt/vspkit \
    && chmod -R a+rX,go-w /app /opt/openvsp /opt/vspkit \
    && chown -R app:app /data /tmp/vsp-worker-cache /tmp/vsp-worker-runs \
    && chmod 0700 /tmp/vsp-worker-cache /tmp/vsp-worker-runs

USER app
EXPOSE 8000
VOLUME ["/data"]
HEALTHCHECK --interval=20s --timeout=5s --start-period=45s --retries=4 \
    CMD ["python", "/app/supervisor.py", "--healthcheck"]

ENTRYPOINT ["/app/entrypoint.sh"]
