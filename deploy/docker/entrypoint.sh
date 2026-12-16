#!/bin/sh
set -eu

data_dir="${WEBVSP_AGENT_HOME:-/data}"
mkdir -p "$data_dir"

if [ ! -w "$data_dir" ]; then
  echo "ERROR: $data_dir is not writable by $(id) ($(ls -ld "$data_dir"))." >&2
  echo "Mount a volume writable by UID/GID 10001 (e.g. fsGroup: 10001 or chown 10001:10001)." >&2
  exit 1
fi

echo "Verifying SQLite schema in $data_dir..."
if ! python -c "from app.config import load_settings; from app.store.sqlite_store import Database; from app.agent3.store import AgentStore; s = load_settings().ensure(); Database(s.database_path).init(); AgentStore(s.database_path, init_domain_db=False)"; then
  echo "HINT: If $data_dir contains an incompatible or obsolete database, mount an empty /data volume or remove old $data_dir/agent.db* files." >&2
  exit 1
fi

echo "Starting WebVSP on 0.0.0.0:${PORT:-8000}..."
exec uvicorn app.api.entry:app \
  --host 0.0.0.0 \
  --port "${PORT:-8000}" \
  --proxy-headers \
  --forwarded-allow-ips='*' \
  --ws-ping-interval 120 \
  --ws-ping-timeout 900 \
  --ws-max-size 67108864
