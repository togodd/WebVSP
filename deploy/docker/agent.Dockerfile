ARG UV_IMAGE=ghcr.io/astral-sh/uv:0.11.10
FROM ${UV_IMAGE} AS uv
FROM python:3.12-slim
COPY --from=uv /uv /usr/local/bin/uv
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never PATH="/app/.venv/bin:$PATH" WEBVSP_AGENT_HOME=/data MPLBACKEND=Agg
WORKDIR /app
COPY agent/backend/pyproject.toml agent/backend/uv.lock ./
RUN --mount=type=cache,target=/root/.cache/uv uv sync --frozen --no-dev --no-extra dev --no-install-project \
    && groupadd --gid 1000 webvsp && useradd --uid 1000 --gid webvsp --create-home webvsp \
    && mkdir /data && chown webvsp:webvsp /data
COPY --chown=webvsp:webvsp agent/backend/app/ ./app/
COPY --chown=webvsp:webvsp agent/skills/ /app/skills/
COPY --chown=webvsp:webvsp agent/packs/ /app/packs/
COPY --chown=webvsp:webvsp web/frontend/src/python/python/vspkit.py web/frontend/src/python/python/vspkit_components.py web/frontend/src/python/python/vspkit_configuration.py web/frontend/src/python/python/vspkit_studies.py web/frontend/src/python/python/openvsp_live.py web/frontend/src/python/python/live_api_table.py /app/app/agent3/design/python_surface/
RUN chmod -R a+rX /app/app /app/skills /app/packs
USER webvsp
EXPOSE 8765
HEALTHCHECK --interval=15s --timeout=5s --start-period=15s --retries=4 \
  CMD ["python", "-c", "from urllib.request import urlopen; urlopen('http://127.0.0.1:8765/api/health', timeout=3)"]
CMD ["uvicorn", "app.api.entry:app", "--host", "0.0.0.0", "--port", "8765", "--ws-ping-interval", "120", "--ws-ping-timeout", "900", "--ws-max-size", "67108864"]
