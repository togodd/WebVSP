"""The sole real provider for current WebVSP Agent regression suites."""
import os
from pathlib import Path

BASE_URL = 'https://opencode.ai/inference/go/openai/v1'
MODEL = 'deepseek-v4.1-flash'


def credentials():
    """Require the explicitly configured credential; never use agent/.env or Ollama."""
    key = os.environ.get('WEBVSP_AGENT_LLM_API_KEY', '').strip()
    if not key:
        name = os.environ.get('WEBVSP_TEST_MODEL_ENV_FILE')
        if name:
            path = Path(name).expanduser()
            if path.stat().st_mode & 0o077:
                raise ValueError('The test provider credential file must be private (mode 0600).')
            for row in path.read_text(encoding='utf-8').splitlines():
                if row.startswith('WEBVSP_AGENT_LLM_API_KEY='):
                    key = row.partition('=')[2].strip()
                    break
    if not key:
        raise ValueError('Provide WEBVSP_AGENT_LLM_API_KEY or WEBVSP_TEST_MODEL_ENV_FILE for the fixed OpenCode Go model.')
    return key


def serve_real(home, port, *, attach=None):
    from unittest.mock import patch

    import uvicorn
    from app.api import main as api
    from app.config import Settings

    home = home.resolve()
    if home.exists() and (not home.is_dir() or any(home.iterdir())):
        raise ValueError('--home must not contain existing state')
    allowed = {'HOME', 'PATH', 'LANG', 'LC_ALL', 'TZ', 'TMPDIR', 'PYTHONPATH', 'PYTHONDONTWRITEBYTECODE',
               'HTTPS_PROXY', 'https_proxy', 'NO_PROXY', 'no_proxy'}
    env = {key: os.environ[key] for key in allowed if key in os.environ}
    env.update(WEBVSP_AGENT_LLM_BASE_URL=BASE_URL, WEBVSP_AGENT_LLM_MODEL=MODEL,
               WEBVSP_AGENT_LLM_API_KEY=credentials(), WEBVSP_AGENT_REASONING_EFFORT='none',
               WEBVSP_EMBED_PROVIDER='lexical', LANGSMITH_TRACING='false', LANGCHAIN_TRACING_V2='false')
    with patch.dict(os.environ, env, clear=True), patch.object(api, 'load_env_file', lambda: None):
        app = api.create_app(Settings(home))
        if attach is not None:
            attach(app)
        uvicorn.run(app, host='127.0.0.1', port=port, log_level='warning')
