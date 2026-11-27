FROM python:3.12-slim
# Optional mirror for flaky networks; unset keeps the default PyPI index.
ARG PIP_INDEX_URL=
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_PROGRESS_BAR=off PIP_DISABLE_PIP_VERSION_CHECK=1
WORKDIR /app
COPY agent/backend/pyproject.toml ./
COPY agent/backend/app/ ./app/
COPY agent/skills/ /app/skills/
# Repo files can be owner-only; the runtime user must still be able to read them.
RUN chmod -R a+rX /app && pip install --no-cache-dir --retries 10 --timeout 120 ${PIP_INDEX_URL:+--index-url $PIP_INDEX_URL} .
EXPOSE 8765
HEALTHCHECK --interval=15s --timeout=5s --start-period=15s --retries=4 \
  CMD ["python", "-c", "from urllib.request import urlopen; urlopen('http://127.0.0.1:8765/api/health', timeout=3)"]
# The page runs Pyodide on its main thread; a long python_run can block it past the
# default websocket ping timeout, which used to look like "host disconnected".
CMD ["uvicorn", "app.api.entry:app", "--host", "0.0.0.0", "--port", "8765", "--ws-ping-interval", "120", "--ws-ping-timeout", "900"]
