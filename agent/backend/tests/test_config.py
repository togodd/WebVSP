import os

from app.config import Settings


def test_default_app_loads_agent_env_before_resolving_home(tmp_path, monkeypatch):
    from app.api import main

    home = tmp_path / "from-env"
    monkeypatch.delenv("WEBVSP_AGENT_HOME", raising=False)
    monkeypatch.setattr(main, "load_env_file", lambda: os.environ.setdefault(
        "WEBVSP_AGENT_HOME", str(home)))
    app = main.create_app()
    assert app.state.agent.settings.home == home


def test_explicit_settings_ignore_the_environment_home(tmp_path, monkeypatch):
    from app.api import main

    monkeypatch.setenv("WEBVSP_AGENT_HOME", str(tmp_path / "from-env"))
    explicit = Settings(tmp_path / "explicit").ensure()
    app = main.create_app(explicit)
    assert app.state.agent.settings.home == explicit.home
