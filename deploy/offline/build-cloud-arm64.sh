#!/usr/bin/env bash
# Build standalone linux/arm64 single-image .tar.gz archive(s) for the air-gapped container cloud.
#
# Usage:
#   ./deploy/offline/build-cloud-arm64.sh                 # Default: 1 all-in-one image (webvsp-arm64.tar.gz)
#   ./deploy/offline/build-cloud-arm64.sh --with-worker   # Also build optional external webvsp-worker-arm64.tar.gz
#   ./deploy/offline/build-cloud-arm64.sh --build-wasm    # Compile OpenVSP WASM from C++ (uses root Dockerfile)
#
# Optional env overrides:
#   REGISTRY_PREFIX   (default: registry.cluster.local/cac671)
#   IMAGE_VERSION     (default: UTC timestamp YYYYMMDDHHMMSS)
#   OUTPUT_DIR        (default: deploy/output/cloud-arm64-<version>-XXXXXX)
#   NODE_BASE_IMAGE   (default: node:22-bookworm-slim)
#   PYTHON_BASE_IMAGE (default: python:3.12-slim-bookworm)
#   UV_BASE_IMAGE     (default: ghcr.io/astral-sh/uv:0.8.22)
#   BUILD_JOBS        (default: 4, or 2 for --build-wasm unless overridden)
#   HTTP_PROXY / HTTPS_PROXY / NO_PROXY
set -euo pipefail

repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$repo_root"

with_worker=0
build_wasm=0
for arg in "$@"; do
  case "$arg" in
    --with-worker) with_worker=1 ;;
    --build-wasm) build_wasm=1 ;;
    -h|--help)
      sed -n '2,18p' "$0" | sed 's/^# \{0,1\}//'
      exit 0
      ;;
    *)
      echo "ERROR: unknown argument: $arg" >&2
      exit 1
      ;;
  esac
done

registry_prefix="${REGISTRY_PREFIX:-registry.cluster.local/cac671}"
image_version="${IMAGE_VERSION:-$(date +%Y%m%d%H%M%S)}"
app_image="${registry_prefix}/webvsp-arm64:${image_version}"
worker_image="${registry_prefix}/webvsp-worker-arm64:${image_version}"

for cmd in docker python3 gzip; do
  command -v "$cmd" >/dev/null || { echo "ERROR: missing required command: $cmd" >&2; exit 1; }
done
docker buildx version >/dev/null

if [[ ! "$registry_prefix" =~ ^[a-z0-9][a-z0-9._:-]*/[a-z0-9]+([._-][a-z0-9]+)*(/[a-z0-9]+([._-][a-z0-9]+)*)*$ ]]; then
  echo "ERROR: REGISTRY_PREFIX must include a registry host and lowercase namespace." >&2
  exit 1
fi
if [[ ! "$image_version" =~ ^[a-zA-Z0-9_][a-zA-Z0-9_.-]{0,127}$ ]]; then
  echo "ERROR: IMAGE_VERSION is not a valid image tag." >&2
  exit 1
fi

app_dockerfile="deploy/docker/Dockerfile"
if [[ "$build_wasm" -eq 1 ]]; then
  app_dockerfile="Dockerfile"
else
  for f in vsp vsp_worker vspaero vsploads; do
    if [[ ! -s "web/frontend/public/wasm/$f.js" || ! -s "web/frontend/public/wasm/$f.wasm" ]]; then
      echo "ERROR: missing prebuilt web/frontend/public/wasm/$f.{js,wasm}; pass --build-wasm to compile from C++." >&2
      exit 1
    fi
  done
fi

if docker image inspect "$app_image" >/dev/null 2>&1; then
  echo "ERROR: image already exists; choose a new IMAGE_VERSION: $app_image" >&2
  exit 1
fi
if [[ "$with_worker" -eq 1 ]] && docker image inspect "$worker_image" >/dev/null 2>&1; then
  echo "ERROR: worker image already exists; choose a new IMAGE_VERSION: $worker_image" >&2
  exit 1
fi

if [[ -n "${OUTPUT_DIR:-}" ]]; then
  output_dir="$OUTPUT_DIR"
  mkdir -p "$output_dir"
else
  mkdir -p "$repo_root/deploy/output"
  output_dir="$(mktemp -d "$repo_root/deploy/output/cloud-arm64-${image_version}-XXXXXX")"
fi

proxy_args=()
for name in HTTP_PROXY HTTPS_PROXY NO_PROXY http_proxy https_proxy no_proxy; do
  val="${!name:-}"
  if [[ -n "$val" ]]; then
    if [[ "$name" != "NO_PROXY" && "$name" != "no_proxy" ]]; then
      val="$(printf '%s' "$val" | sed -E 's#^(https?://)(localhost|127\.0\.0\.1)([:/]|$)#\1host.docker.internal\3#I')"
    fi
    proxy_args+=(--build-arg "$name=$val")
  fi
done

base_args=(
  --build-arg "NODE_BASE_IMAGE=${NODE_BASE_IMAGE:-node:22-bookworm-slim}"
  --build-arg "PYTHON_BASE_IMAGE=${PYTHON_BASE_IMAGE:-python:3.12-slim-bookworm}"
  --build-arg "UV_BASE_IMAGE=${UV_BASE_IMAGE:-ghcr.io/astral-sh/uv:0.8.22}"
)

staging="$(mktemp -d "$output_dir/.webvsp-cloud-XXXXXX")"
trap 'rm -rf -- "$staging"' EXIT

verify_and_export() {
  local image="$1"
  local filename="$2"
  local archive="$output_dir/$filename"
  local staged="$staging/$filename"

  if [[ -e "$archive" || -L "$archive" ]]; then
    echo "ERROR: output already exists; choose a different OUTPUT_DIR: $archive" >&2
    exit 1
  fi

  local platform
  platform="$(docker image inspect "$image" --format '{{.Os}}/{{.Architecture}}')"
  if [[ "$platform" != 'linux/arm64' ]]; then
    echo "ERROR: unexpected platform for $image: $platform" >&2
    exit 1
  fi

  echo "==> Exporting $archive"
  docker save "$image" | gzip -1 > "$staged"

  python3 - "$staged" "$image" <<'PY'
import json
import sys
import tarfile

archive, expected = sys.argv[1], sys.argv[2]
with tarfile.open(archive, "r:gz") as tar:
    members = {item.name.removeprefix("./"): item for item in tar if item.isfile()}

    def read_json(name):
        with tar.extractfile(members[name]) as file:
            return json.load(file)

    manifest = read_json("manifest.json")
    index = read_json("index.json")
    layout = read_json("oci-layout")
    if len(manifest) != 1 or len(index["manifests"]) != 1:
        raise ValueError(f"{archive}: expected exactly one image")
    image = manifest[0]
    config = read_json(image["Config"])
    descriptor = index["manifests"][0]
    if (
        image.get("RepoTags") != [expected]
        or descriptor.get("annotations", {}).get("io.containerd.image.name") != expected
        or descriptor.get("annotations", {}).get("org.opencontainers.image.ref.name") != expected.rsplit(":", 1)[1]
        or descriptor.get("mediaType") not in {
            "application/vnd.docker.distribution.manifest.v2+json",
            "application/vnd.oci.image.manifest.v1+json",
        }
        or layout.get("imageLayoutVersion") != "1.0.0"
        or (config.get("os"), config.get("architecture")) != ("linux", "arm64")
        or not all(layer in members for layer in image["Layers"])
    ):
        raise ValueError(f"{archive}: image metadata does not match the required single-image linux/arm64 format")
    print(f"Verified {archive}: {expected}, linux/arm64, Docker/OCI manifest v2")
PY

  ln -- "$staged" "$archive"
}

echo "==> Building $app_image ($app_dockerfile)"
extra_app_args=()
if [[ "$build_wasm" -eq 1 ]]; then
  extra_app_args+=(--build-arg "BUILD_JOBS=${BUILD_JOBS:-2}")
else
  extra_app_args+=(--build-arg "BUILD_JOBS=${BUILD_JOBS:-4}")
fi
docker buildx build --platform linux/arm64 --provenance=false --sbom=false \
  "${proxy_args[@]}" "${base_args[@]}" "${extra_app_args[@]}" \
  -f "$app_dockerfile" -t "$app_image" --load .
verify_and_export "$app_image" "webvsp-arm64.tar.gz"

if [[ "$with_worker" -eq 1 ]]; then
  echo "==> Building optional external worker $worker_image (deploy/docker/vsp-worker.Dockerfile)"
  docker buildx build --platform linux/arm64 --provenance=false --sbom=false \
    "${proxy_args[@]}" \
    --build-arg "PYTHON_BASE_IMAGE=${PYTHON_BASE_IMAGE:-python:3.12-slim-bookworm}" \
    --build-arg "BUILD_JOBS=${BUILD_JOBS:-4}" \
    -f deploy/docker/vsp-worker.Dockerfile -t "$worker_image" --load .
  verify_and_export "$worker_image" "webvsp-worker-arm64.tar.gz"
fi

printf '\nDone. Upload each standalone .tar.gz archive separately to the container cloud:\n'
ls -lh "$output_dir"/*.tar.gz
printf '\nWebVSP all-in-one container (webvsp-arm64.tar.gz): port 8000 | volume /data (UID/GID 10001) | replicas 1 | required env vars: none\n'
printf 'Includes: FastAPI, Chrome-109 SPA, OpenVSP WASM, Pyodide, built-in CSP, and embedded native OpenVSP 3.55.0 (OpenMP VSPAERO + STEP AP203)\n'
if [[ "$with_worker" -eq 1 ]]; then
  printf 'Optional external vsp-worker container (OS isolation or multi-node scaling): port 8099 | UID/GID 10001 | set WEBVSP_NATIVE_WORKER_URL=http://<worker-svc>:8099 on WebVSP\n'
fi
printf 'Version: %s\n' "$image_version"
