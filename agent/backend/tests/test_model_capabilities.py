from app.models.capabilities import capabilities


def test_unknown_unsupported_supported_and_override(monkeypatch):
    monkeypatch.delenv('WEBVSP_AGENT_VISION',raising=False)
    monkeypatch.delenv('WEBVSP_AGENT_MODEL_CAPABILITIES',raising=False)
    assert capabilities('unknown')=={'vision':False}
    monkeypatch.setenv('WEBVSP_AGENT_MODEL_CAPABILITIES','{"text":{"vision":false},"image":{"vision":true},"https://p|image":{"vision":false}}')
    assert not capabilities('text')['vision']
    assert capabilities('image')['vision']
    assert not capabilities('image','https://p/')['vision']
    monkeypatch.setenv('WEBVSP_AGENT_VISION','1')
    assert capabilities('unknown')['vision']
    monkeypatch.setenv('WEBVSP_AGENT_VISION','0')
    assert not capabilities('image')['vision']
    monkeypatch.setenv('WEBVSP_AGENT_MODEL_CAPABILITIES','invalid')
    assert not capabilities('image')['vision']
