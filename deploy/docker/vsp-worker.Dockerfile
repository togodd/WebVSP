# Optional Linux native headless OpenVSP 3.55.0 + OpenMP multi-core VSPAERO Sidecar.
# Implements the isolated compute backend for NativeOpenVspExecutor (EngineExecutor Port).

FROM python:3.12-slim AS builder

ARG BUILD_JOBS=8
ARG HTTP_PROXY
ARG HTTPS_PROXY
ARG NO_PROXY

ENV DEBIAN_FRONTEND=noninteractive \
    CMAKE_BUILD_PARALLEL_LEVEL=${BUILD_JOBS} \
    CCACHE_DIR=/root/.cache/ccache \
    CCACHE_MAXSIZE=2G

RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        build-essential cmake ninja-build swig ccache \
        libgomp1 libxml2-dev python3-dev python3-numpy \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /src
COPY Libraries/ Libraries/
COPY src/cmake/VSP_Version.cmake src/cmake/

RUN --mount=type=cache,target=/root/.cache/ccache \
    cmake -S Libraries -B /build/libs -G Ninja \
        -DCMAKE_BUILD_TYPE=Release \
        -DCMAKE_C_COMPILER_LAUNCHER=ccache \
        -DCMAKE_CXX_COMPILER_LAUNCHER=ccache \
        -DVSP_NO_GRAPHICS=ON \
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
        -DVSP_NO_VSPAERO=OFF \
        -DVSP_NO_VSPAERO_OPT=ON \
        -DVSP_NO_API_WRAPPERS=ON \
        -DVSP_NO_HELP=ON \
        -DVSP_NO_DOC=ON \
        -DVSP_COPY_API=ON \
        -DWEBVSP_PRODUCTION_BUILD=ON \
    && cmake --build /build/vsp --target copy_api vspaero vsploads -j ${BUILD_JOBS}

# Build the native Python 3.12 openvsp extension (_vsp.so + vsp.py) via SWIG against the exact same libraries.
RUN --mount=type=cache,target=/root/.cache/ccache \
    set -eu; \
    pip install --no-cache-dir numpy; \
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
        -DVSP_NO_GRAPHICS -DWEBVSP_PRODUCTION_BUILD \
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
    printf 'from .vsp import *\nfrom . import vsp as _vsp_mod\n' > /opt/openvsp/openvsp/__init__.py; \
    cp /build/vsp/vsp_aero/Solver/vspaero /usr/local/bin/vspaero; \
    cp /build/vsp/vsp_aero/Adb2Load/vsploads /usr/local/bin/vsploads; \
    chmod 0755 /usr/local/bin/vspaero /usr/local/bin/vsploads; \
    ldd /usr/local/bin/vspaero | grep -i gomp; \
    PYTHONPATH=/opt/openvsp python3 -c 'import openvsp as vsp; print("OpenVSP native:", vsp.GetVSPVersion())'

FROM python:3.12-slim AS runtime

ARG HTTP_PROXY
ARG HTTPS_PROXY
ARG NO_PROXY

ENV DEBIAN_FRONTEND=noninteractive \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/opt/openvsp:/opt/vspkit:/app \
    WEBVSP_NATIVE_WORKER_PORT=8099 \
    WEBVSP_NATIVE_CACHE_DIR=/tmp/vsp-worker-cache

RUN apt-get update \
    && apt-get install -y --no-install-recommends libgomp1 libxml2 \
    && rm -rf /var/lib/apt/lists/* \
    && pip install --no-cache-dir fastapi uvicorn pydantic numpy \
    && groupadd --gid 1000 webvsp \
    && useradd --uid 1000 --gid 1000 --no-create-home --shell /usr/sbin/nologin webvsp

COPY --from=builder /usr/local/bin/vspaero /usr/local/bin/vspaero
COPY --from=builder /usr/local/bin/vsploads /usr/local/bin/vsploads
COPY --from=builder /opt/openvsp /opt/openvsp

WORKDIR /app
COPY --chown=webvsp:webvsp web/frontend/src/python/python/ /opt/vspkit/
COPY --chown=webvsp:webvsp examples/scripts/python_scripts/Constants.py /opt/vspkit/Constants.py
COPY --chown=webvsp:webvsp agent/native_worker/ /app/native_worker/

RUN mkdir -p /tmp/vsp-worker-cache \
    && chown -R webvsp:webvsp /tmp/vsp-worker-cache /app /opt/openvsp /opt/vspkit \
    && chmod -R a+rX /app /opt/openvsp /opt/vspkit

USER webvsp
EXPOSE 8099

HEALTHCHECK --interval=10s --timeout=5s --start-period=5s --retries=3 \
    CMD python3 -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8099/healthz', timeout=3)"

CMD ["uvicorn", "native_worker.server:app", "--host", "0.0.0.0", "--port", "8099"]
