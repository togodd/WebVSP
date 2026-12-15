"""Task limits for the existing policy evaluator. No permission comes from a brief."""

from __future__ import annotations

import re
from enum import Enum

from .design.authority import COPY_ONLY, LIVE_APPLY, PREVIEW_ONLY, WITHDRAW
from .design.requirements import _scoped_clauses, starts_design


class Effect(str, Enum):
    READ = "read"
    FREEZE = "freeze"
    MODEL = "model"
    NEW_MODEL = "new_model"
    CANDIDATE = "candidate"
    PREVIEW = "preview"
    APPLY = "apply_live"
    OPEN = "open_model"
    WRITE = "workspace_write"
    SAVE = "save_candidate"
    OVERWRITE = "overwrite"
    ANALYZE = "analysis"


_MUTATIONS = set(Effect) - {Effect.READ}
_TARGETS = {
    Effect.APPLY: rf"替换|{LIVE_APPLY}|修改(?:当前|实时)?模型",
    Effect.OPEN: r"打开模型|替换|修改(?:当前|实时)?模型|open model",
    Effect.FREEZE: r"冻结|快照",
    Effect.SAVE: r"保存|另存|写入模型文件",
    Effect.OVERWRITE: r"覆盖|overwrite",
    Effect.WRITE: r"写.*(?:脚本|文件|工作区)",
    Effect.CANDIDATE: r"创建候选|生成候选",
    Effect.MODEL: r"建模|修改模型",
    Effect.ANALYZE: r"分析|仿真",
}


def task_limits(store, thread_id):
    """Replay original user decisions only, including turns preceding compaction."""
    limits = {}
    if not thread_id:
        return limits
    if hasattr(store, "instruction_windows"):
        prior, texts = store.instruction_windows(thread_id)
        _fold_limits(limits, prior)
        limits = {effect: value for effect, value in limits.items() if not value}
    elif hasattr(store, "task_instructions"):
        texts = store.task_instructions(thread_id)
    elif hasattr(store, "list_all_messages"):
        texts = [
            m["content"]
            for m in store.list_all_messages(thread_id)
            if m["role"] == "user"
        ]
    else:
        return limits
    _fold_limits(limits, texts)
    return limits


def _fold_limits(limits, texts):
    for message in texts:
        if not isinstance(message, str):
            continue
        # Legacy tasks without an offset and turns pending task initialization.
        if starts_design(message):
            limits.clear()
        for text, intent in _scoped_clauses(message.lower().replace("但", "，"), True):
            if intent in ("question", "hypothesis"):
                continue
            if re.search(r"只读|read[- ]only", text):
                limits.update(dict.fromkeys(_MUTATIONS, False))
                continue
            # Exclusive preview forbids application. A copy-only modeling scope
            # also ends any standing live grant without granting other effects.
            if re.search(PREVIEW_ONLY, text) or (
                limits.get(Effect.APPLY) and re.search(COPY_ONLY, text)
            ):
                limits[Effect.APPLY] = False
                # Preserve independent restrictions in the same clause.
                text = re.sub(PREVIEW_ONLY, "", re.sub(COPY_ONLY, "", text))
            denied = bool(
                re.search(
                    rf"{WITHDRAW}|禁止|不得|不许|不要|不再允许|不允许|不准|不(?=替换|修改|保存|另存|覆盖|写|创建|运行|应用|打开)|do not",
                    text,
                )
            )
            if not denied and not re.match(
                r"^(?:现在|重新|明确|确认|我)*(?:允许|授权|同意)", text
            ):
                continue
            for effect, pattern in _TARGETS.items():
                if re.search(pattern, text):
                    if denied:
                        if effect == Effect.MODEL and re.search(
                            r"从零|空白|重建", text
                        ):
                            limits[Effect.NEW_MODEL] = False
                            continue
                        limits[effect] = False
                    elif effect in (Effect.APPLY, Effect.OPEN) and not re.search(
                        r"当前|实时|live", text
                    ):
                        continue
                    elif (
                        effect == Effect.APPLY
                        and "替换" not in text
                        and "应用" not in text
                        and "同步" not in text
                        and "apply live" not in text
                    ):
                        continue
                    else:
                        limits[effect] = True


def effects_for(name, args):
    if name == "fs_write":
        action = args.get("action")
        if action == "apply_live":
            return {Effect.APPLY, Effect.FREEZE}
        if action == "open_model":
            return {Effect.OPEN}
        model = action == "save_candidate" or any(
            str(args.get(k)).strip().lower().endswith(".vsp3")
            for k in ("path", "new_path")
        )
        effects = {Effect.SAVE if model else Effect.WRITE}
        if model and (args.get("overwrite") or action in ("edit", "delete", "rename")):
            effects.add(Effect.OVERWRITE)
        return effects
    effects = {
        "run_python": {Effect.MODEL, Effect.CANDIDATE},
        "vsp_analyze": {Effect.ANALYZE},
        "vsp_render": {Effect.PREVIEW},
    }.get(name, {Effect.READ})
    if (
        name in ("run_python", "vsp_render", "vsp_analyze")
        and str(args.get("snapshot_ref")).strip() == "live"
    ):
        effects.add(Effect.FREEZE)
    if (
        name == "run_python"
        and args.get("runtime") != "engineering"
        and args.get("snapshot_ref", "blank") == "blank"
    ):
        effects.add(Effect.NEW_MODEL)
    return effects
