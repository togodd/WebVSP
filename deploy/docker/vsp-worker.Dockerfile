# Linux native headless OpenVSP 3.55.0 + OpenMP multi-core VSPAERO + STEPCode Sidecar.
# Implements the isolated compute backend for NativeOpenVspExecutor and native CAD export.

FROM python:3.12-slim AS builder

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
        build-essential cmake ninja-build swig ccache \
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

# Build the native Python 3.12 openvsp extension (_vsp.so + vsp.py) via SWIG against the exact same libraries.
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

FROM python:3.12-slim AS runtime

ARG HTTP_PROXY
ARG HTTPS_PROXY
ARG NO_PROXY

ENV DEBIAN_FRONTEND=noninteractive \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/opt/openvsp:/opt/vspkit:/app \
    WEBVSP_NATIVE_CACHE_DIR=/tmp/vsp-worker-cache \
    WEBVSP_NATIVE_RUNS_DIR=/tmp/vsp-worker-runs \
    WEBVSP_NATIVE_MAX_CONCURRENCY=2 \
    WEBVSP_NATIVE_CACHE_MAX_BYTES=1073741824

COPY agent/native_worker/requirements.txt /tmp/native-worker-requirements.txt
RUN apt-get update \
    && apt-get install -y --no-install-recommends libgomp1 libxml2 \
    && rm -rf /var/lib/apt/lists/* \
    && pip install --no-cache-dir -r /tmp/native-worker-requirements.txt \
    && rm -f /tmp/native-worker-requirements.txt \
    && python3 -c "import importlib.util, pathlib; from PIL import Image, ImageFont; spec = importlib.util.find_spec('matplotlib'); ttf_dir = pathlib.Path(spec.origin).parent / 'mpl-data' / 'fonts' / 'ttf'; [ImageFont.truetype(str(ttf_dir / f), 12) for f in ('DejaVuSans.ttf', 'DejaVuSansMono.ttf')]" \
    && groupadd --gid 1000 webvsp \
    && useradd --uid 1000 --gid 1000 --no-create-home --shell /usr/sbin/nologin webvsp

COPY --from=builder /usr/local/bin/vspaero /usr/local/bin/vspaero
COPY --from=builder /usr/local/bin/vsploads /usr/local/bin/vsploads
COPY --from=builder /opt/openvsp /opt/openvsp

WORKDIR /app
COPY web/frontend/src/python/python/vspkit*.py /opt/vspkit/
COPY examples/scripts/python_scripts/Constants.py /opt/vspkit/Constants.py
COPY agent/native_worker/ /app/native_worker/

# Keep code/binaries root-owned and read-only for webvsp; only temp cache and per-job runs are writable.
RUN mkdir -p /tmp/vsp-worker-cache /tmp/vsp-worker-runs \
    && chown -R root:root /app /opt/openvsp /opt/vspkit \
    && chmod -R a+rX,go-w /app /opt/openvsp /opt/vspkit \
    && chown -R webvsp:webvsp /tmp/vsp-worker-cache /tmp/vsp-worker-runs \
    && chmod 0700 /tmp/vsp-worker-cache /tmp/vsp-worker-runs

USER webvsp
EXPOSE 8099

HEALTHCHECK --interval=10s --timeout=5s --start-period=5s --retries=3 \
    CMD python3 -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8099/healthz', timeout=3)"

CMD ["uvicorn", "native_worker.server:app", "--host", "0.0.0.0", "--port", "8099"]
