"""Check the configured model end to end.

Run from agent/backend:

    ../.venv/bin/python scripts/check_llm.py

It loads agent/.env, prints the non-secret configuration, then asks the model to
answer "pong" and to route two sample turns. Exit code 1 on any failure.
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.agent.router import route_with_llm  # noqa: E402
from app.config import load_env_file  # noqa: E402
from app.models.client import ChatClient, LLMError, load_llm_config  # noqa: E402


def main() -> int:
    load_env_file()
    config = load_llm_config()
    print("config:", config.public())
    if not config.configured:
        print("no WEBVSP_AGENT_LLM_API_KEY configured")
        return 1
    client = ChatClient(config)
    try:
        reply = client.chat([{"role": "user", "content": "Reply with exactly: pong"}], max_tokens=200)
    except LLMError as error:
        print("chat failed:", error)
        return 1
    print("chat:", repr(reply["content"]), "| finish:", reply["finish_reason"])
    if reply["content"].strip().lower() != "pong":
        print("unexpected reply")
        return 1
    for text in ("当前飞机的重量是多少？", "设计一架 10 kg、续航 2 小时的电动固定翼无人机"):
        decision, source = route_with_llm(client, text)
        print(f"route[{source}]: {text} -> {decision.mode} ({decision.confidence:.2f})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
