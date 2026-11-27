"""Disposable backend for the live browser workspace acceptance check."""
from pathlib import Path
from tempfile import TemporaryDirectory

import uvicorn
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatResult

from app.api.main import create_app
from app.config import Settings


class CleanupModel(BaseChatModel):
    @property
    def _llm_type(self):
        return "workspace-browser-test"

    def bind_tools(self, tools, **kwargs):
        return self

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        import json

        latest = messages[-1]
        if not isinstance(latest, ToolMessage):
            if "迎角" in str(latest.content):
                if "核验" in str(latest.content):
                    name, args = "evidence_verify", {"subject": {"kind": "analysis_run", "run_id": str(latest.content).split()[-1]},
                                                     "checks": [{"kind": "frozen_inputs"}, {"kind": "best_ld"}]}
                else:
                    name, args = "model_inspect", {}
            else:
                name, args = "workspace_list", {"recursive": True}
        else:
            result = json.loads(latest.content)
            data = result.get("data") or {}
            if not result["ok"]:
                return self.answer(AIMessage(content=f"测试工具失败 {result}"))
            if latest.name == "workspace_list":
                name, args = "workspace_plan_change", {"operation": "trash", "scope": {"kind": "all_files"},
                                                        "expected_revision": data["workspace_revision"]}
            elif latest.name == "workspace_plan_change":
                name, args = "workspace_apply_change", {"plan_id": data["plan_id"]}
            elif latest.name == "model_inspect":
                name, args = "analysis_submit", {"model_ref": data["model_ref"], "kind": "alpha_sweep",
                                                  "conditions": {"alpha_start_deg": -2, "alpha_end_deg": 4, "alpha_points": 3}}
            elif latest.name == "analysis_submit":
                return self.answer(AIMessage(content=f"扫描已提交，作业 {data['run_id']}。"))
            elif latest.name == "evidence_verify":
                verdicts = ','.join(check['verdict'] for check in data['checks'])
                return self.answer(AIMessage(content=f"核验结果 {verdicts}"))
            else:
                return self.answer(AIMessage(content=f"已移至回收站 {data['removed_count']} 个文件，剩余 {data['remaining_count']} 个。"))
        call = {"name": name, "args": args, "id": f"check_{name}"}
        return self.answer(AIMessage(content="", tool_calls=[call]))

    @staticmethod
    def answer(message):
        return ChatResult(generations=[ChatGeneration(message=message)])


if __name__ == "__main__":
    import sys

    with TemporaryDirectory(prefix="webvsp-agent-browser-") as home:
        app = create_app(Settings(Path(home)).ensure())
        app.state.agent.a3llm_override = CleanupModel()
        uvicorn.run(app, host="127.0.0.1", port=int(sys.argv[1]), log_level="warning")
