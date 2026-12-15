"""Single-input pacing. Fold durable events into the existing task checkpoint."""

from __future__ import annotations

import hashlib
import json
import re
import time
from datetime import datetime
from uuid import uuid4

from app.agent3 import models
from app.agent3.design.python_tool import ParameterChange
from app.agent3.design.requirements import _DENY, _scoped_clauses
from app.agent3.effects import Effect, task_limits
from app.agent3.fs_tools import (
    _normalize_rel_work,
    _resolve_server_path,
    checked_candidate,
    server_work_root,
)
from app.agent3.tools import ToolError
from app.compute.host import Cancelled
from app.config import _int_env


class RequestWindow:
    """Cooperative deadline for one provider operation, never set the user stop flag."""

    def __init__(self, parent, seconds):
        self.parent = parent
        self.end = time.monotonic() + seconds

    def remaining(self):
        return max(0.0, self.end - time.monotonic())

    def is_set(self):
        return self.parent.is_set() or not self.remaining()

    def wait(self, timeout):
        return self.parent.wait(min(timeout, self.remaining())) or self.is_set()


def _parameter_summary(data):
    """Keep only a bounded, unambiguous readback of this exact edit."""
    rows = data.get("parm_diff")
    if (
        not rows or not isinstance(rows, list) or len(rows) > 64
        or data.get("parameter_readback_status") != "complete"
        or data.get("parameter_diff_rows_omitted")
        or data.get("serialized_result_sha256") != data.get("snapshot_sha256")
        or not data.get("script_base_ref") or not data.get("source_sha256")
        or data.get("parameter_diff_base") != {
            "ref": data["script_base_ref"], "sha256": data["source_sha256"]
        }
    ):
        return []
    try:
        changes = [ParameterChange.model_validate(row) for row in rows]
    except ValueError:
        return []
    if len({row.parm_id for row in changes}) != len(changes):
        return []
    lines = []
    for row in changes:
        if row.source == "unknown" or (row.source == "link_cascade" and not row.link):
            continue
        label = " ".join(f"{row.geom_name}.{row.parm}".split())
        source = "直接修改" if row.source == "direct" else "联动"
        lines.append(f"{label}（{source}）{row.old:.12g} → {row.val:.12g}")
        if len(lines) == 12:
            break
    return lines


def _fold(cp, b, kind, p):
    tool = p.get("tool")
    if kind == "model_step":
        b["model_used"] += 1
        b["prompt_tokens_used"] += int(p.get("prompt_tokens") or 0)
        cp["request_s"] = max(cp["request_s"], (p.get("duration_ms") or 0) / 1000)
    elif kind == "checkpoint" and p.get("kind") == "context_compacted":
        cp["summaries"] += 1
    elif kind == "tool_call":
        b["tool_used"] += 1
        if tool == "run_python":
            b["python_used"] += 1
        if (
            tool == "fs_write"
            and (p.get("args") or {}).get("action") == "save_candidate"
        ):
            cp["save_call"] = p.get("call_id")
            cp["save_path"] = canonical_path(p["args"].get("path"))
            cp["save_status"] = "pending"
    elif kind == "tool_result":
        d = p.get("data") or {}
        if not isinstance(d, dict):
            return
        if p.get("call_id") and p.get("call_id") == cp.get("save_call"):
            cp["save_status"] = str(p.get("error") or d.get("code") or "unverified")[:200]
            cp["save_error_code"] = d.get("code") if not p.get("ok") else None
            if d.get("effect_state") == "unknown" and cp.get("save_path"):
                cp.setdefault("unconfirmed_saves", {})[cp["save_path"]] = d.get("expected_sha256")
            if d.get("code") == "ALREADY_SAVED":
                cp["save_status"] = "previous_file_rechecked"
            if (
                p.get("ok")
                and d.get("durable_sha256")
                and d.get("expected_sha256") == d["durable_sha256"]
            ):
                cp["saved"] = {
                    "ref": d.get("candidate_ref"),
                    "sha": d["durable_sha256"],
                    "path": d.get("path"),
                }
                cp["save_status"] = "verified"
        if (
            p.get("ok")
            and tool == "run_python"
            and d.get("candidate_ref")
            and not d.get("snapshot_unchanged")
        ):
            candidate = {
                "ref": d["candidate_ref"],
                "sha": d.get("snapshot_sha256"),
                "parts": d.get("geometry_count"),
            }
            cp["parameter_summary"] = _parameter_summary(d)
            cp["latest"] = candidate
            cp["candidates"].append(candidate)
        if isinstance(d.get("solver_launches"), int):
            b["solver_used"] += max(0, d["solver_launches"])
        if tool == "vsp_analyze":
            b["analysis_used"] += int(
                d.get("analysis_launches", d.get("analysis_count")) or 0
            )
            cp["analysis_s"] = max(
                cp.get("analysis_s", 0), (d.get("wall_ms") or 0) / 1000
            )
            a = {
                "ref": d.get("snapshot_ref"),
                "sha": d.get("snapshot_sha256"),
                "receipts": {},
                "error": p.get("error"),
            }
            for item in d.get("batch") or [d]:
                digest = item.get("digest") or {}
                name = item.get("analysis")
                if (
                    not a["ref"]
                    or not a["sha"]
                    or digest.get("snapshot_sha256") != a["sha"]
                    or item.get("error")
                ):
                    continue
                if name == "vspaero_sweep":
                    conv = digest.get("convergence") or {}
                    a["sweep"] = conv.get("grade", "unknown")
                    if conv.get("acceptable") is not True or not conv.get(
                        "standard_converged"
                    ):
                        a["gap"] = (
                            "扫角未确认收敛，不能据此判定性能。检查网格、工况和残差后复算。"
                        )
                        continue
                if name and digest.get("artifact_ref"):
                    a["receipts"][name] = digest["artifact_ref"]
            cp["analysis"] = a
            if a["receipts"]:
                cp["evidence"] = a
            if d.get("partial"):
                a["error"] = "部分分析失败，请检查失败项。"
            if a["receipts"] and not a.get("gap") and not a["error"]:
                cp["failed_analyses"] = 0
            else:
                cp["failed_analyses"] = cp.get("failed_analyses", 0) + 1
        cp["stalls"] = 0 if p.get("ok") else cp["stalls"] + 1


def _editable(runtime, project_id, candidates):
    for c in reversed(candidates):
        if not c["sha"] or not c["parts"]:
            continue
        try:
            item, _ = checked_candidate(runtime, project_id, c["ref"])
            if item.type != "design_candidate_vsp3" or item.content_hash != c["sha"]:
                continue
            data = runtime.state.artifacts.read_bytes(item.content_hash)
            if hashlib.sha256(data).hexdigest() == c["sha"]:
                return c
        except (ToolError, OSError, ValueError):
            continue
    return None


def checkpoint(runtime, thread, run):
    tasks = runtime.tasks
    task = tasks.current(thread.id)
    if not task or task["status"] != "active":
        return None
    old = task["checkpoint"] or {}
    before = json.dumps(old.get("delivery"))
    cp = old.get("delivery", {})
    b = task["budget"]
    with tasks._connection() as db:
        turn = db.execute(
            "SELECT seq,created_at,payload FROM a3_events WHERE thread_id=? AND type='user_message' ORDER BY seq DESC LIMIT 1",
            (thread.id,),
        ).fetchone()
        if not turn:
            return None
        if cp.get("input") != turn["seq"]:
            cp_before = cp.get("grant_start") == task["grant_start"]
            seconds = _int_env("WEBVSP_DELIVERY_SECONDS", 0, minimum=0)
            cp = dict(
                grant_start=task["grant_start"],
                input=turn["seq"],
                cursor=turn["seq"],
                start=turn["created_at"],
                limit=seconds,
                request_s=30,
                summaries=0,
                stalls=0,
                latest=None,
                candidates=[],
            )
            prior = db.execute(
                "SELECT data FROM a3_engineering_tasks WHERE thread_id=? AND id<>? ORDER BY seq DESC LIMIT 1",
                (thread.id, task["id"]),
            ).fetchone()
            if prior or cp_before:
                prev = task if cp_before else json.loads(prior["data"])
                if (
                    prev.get("grant_start") == task["grant_start"]
                    and task["grant_start"]
                ):
                    history = (prev.get("checkpoint") or {}).get("delivery", {})
                    cp["previous"] = {
                        key: source[key]
                        for source in (history.get("previous") or {}, history)
                        for key in ("editable", "analysis", "saved", "evidence")
                        if source.get(key)
                    }
                    cp["unconfirmed_saves"] = dict(history.get("unconfirmed_saves") or {})
        if "requested_file" not in cp:
            limits = task_limits(tasks.store, thread.id)
            text = json.loads(turn["payload"]).get("text") or ""
            cp["requested_file"] = (
                None if limits.get(Effect.SAVE) is False else requested_path(text)
            )
        for row in db.execute(
            "SELECT seq,type,payload FROM a3_events WHERE thread_id=? AND seq>? AND type IN ('model_step','tool_call','tool_result','checkpoint') ORDER BY seq",
            (thread.id, cp["cursor"]),
        ):
            _fold(cp, b, row["type"], json.loads(row["payload"]))
            cp["cursor"] = row["seq"]
    cp["editable"] = _editable(runtime, thread.project_id, cp["candidates"])
    target = cp["requested_file"]
    if cp.get("save_error_code") == "USER_DENIED":
        cp["pending"] = "save declined, do not retry it, report the available result"
    elif target and not cp.get("save_call") and target not in cp.get("unconfirmed_saves", {}):
        cp["pending"] = f"verify requested file delivery to {target} under existing approvals and report gaps"
    else:
        cp["pending"] = "report requested results and evidence gaps, include the verified candidate reference if relevant"
    elapsed = (models.utcnow() - datetime.fromisoformat(cp["start"])).total_seconds()
    cp["remaining_s"] = max(0, int(cp["limit"] - elapsed)) if cp["limit"] else None
    cp["left"] = {
        k[:-6]: v - b[k[:-6] + "_used"]
        for k, v in b.items()
        if k.endswith("_limit") and k != "prompt_token_limit"
    }
    cp["left"]["prompt"] = b["prompt_token_limit"] - b["prompt_tokens_used"]
    if before == json.dumps(cp):
        return cp
    with tasks._connection(write=True) as db:
        current = tasks._current(db, thread.id)
        if (
            not current
            or current["id"] != task["id"]
            or current["status"] != "active"
            or not db.execute(
                "SELECT 1 FROM a3_runs WHERE id=? AND status='running'", (run.id,)
            ).fetchone()
        ):
            raise Cancelled("inactive delivery")
        for key, value in b.items():
            if key.endswith("_used"):
                current["budget"][key] = value
        current["checkpoint"] = {**(current["checkpoint"] or {}), "delivery": cp}
        current["version"] += 1
        current["updated_at"] = models.utcnow().isoformat()
        tasks._save_task(db, current)
    return cp


# Reserve local closeout plus one observed high-water model response for reporting.
RESERVE = 25


def closing(cp, tool=None):
    if not cp:
        return False
    left = cp["left"]
    if tool:
        if left["tool"] <= 0 or (tool == "run_python" and left["python"] <= 0):
            return True
        if tool == "vsp_analyze" and min(left["solver"], left["analysis"]) <= 0:
            return True
    if not tool and min(left["model"], left["prompt"], left["tool"]) <= 0:
        return True
    if cp["remaining_s"] is None:
        return False
    if left["tool"] <= 1 and cp["editable"]:
        return True
    cost = cp["request_s"] if tool is None else 0
    if tool in ("vsp_analyze", "run_python"):
        cost = max(cp.get("analysis_s", 0), cp["request_s"])
    return (
        cp["remaining_s"] <= RESERVE + cost
        or cp["stalls"] >= 3
        or cp.get("failed_analyses", 0) >= 3
    )


def delivery_call(cp, text):
    c = cp["editable"]
    if (
        not c
        or cp.get("save_call")
        or cp.get("saved")
        or cp["left"]["tool"] <= 0
        or cp["remaining_s"] == 0
    ):
        return None
    path = requested_path(text)
    if not path or path != cp.get("requested_file", path) or path in cp.get("unconfirmed_saves", {}):
        return None
    return {
        "id": "draft_" + uuid4().hex,
        "name": "fs_write",
        "arguments": {
            "action": "save_candidate",
            "path": path,
            "candidate_ref": c["ref"],
            "overwrite": False,
        },
    }


def requested_path(text):
    # Propose only a single named destination. A proposal always needs an explicit approval.
    names = []
    destinations = []
    for part, intent in _scoped_clauses(text, True):
        files = re.findall(r"(?<![\w./-])(?:/work/)?([\w-]+\.vsp3)\b", part, re.I)
        save_intent = re.search(r"另存|保存|\bsave\b", part, re.I)
        if not save_intent and re.match(r"^(?:当前已打开|currently open(?:ed)?\b)", part, re.I):
            continue
        names.extend(files)
        if (
            files and save_intent and not intent and not _DENY.search(part)
            and not re.search(r"无需|不(?:另存|保存)|\b(?:not|never|don't)\b", part, re.I)
        ):
            destinations.extend(files)
    if len(names) == 1 and names == destinations:
        return "/work/" + names[0]
    return None


def canonical_path(path):
    if not isinstance(path, str):
        return None
    try:
        return "/work/" + _normalize_rel_work(path, allow_root=False)
    except ToolError:
        return None


def saved_file_status(runtime, project_id, saved):
    """Verify a historical receipt without doing any model writes."""
    try:
        rel = _normalize_rel_work(saved["path"], allow_root=False)
        target = _resolve_server_path(server_work_root(runtime.state, project_id), rel)
        if not target.is_file():
            return "missing" if not target.exists() else "changed"
        with target.open("rb") as handle:
            return "verified" if hashlib.file_digest(handle, "sha256").hexdigest() == saved["sha"] else "changed"
    except FileNotFoundError:
        return "missing"
    except (OSError, ToolError, KeyError, ValueError):
        return "unverified"


def report(cp, previous_status="unverified", *, brief=None):
    saved = cp.get("saved")
    previous = cp.get("previous") or {}
    previous_saved = previous.get("saved")
    c = cp["editable"] or previous.get("editable")
    a = cp.get("analysis")
    lines = ["本轮已停止，以下为目前可核对的结果。"]
    if saved:
        lines.append(
            f"草稿已保存并回读 {saved['path']}，候选 {saved['ref']}，SHA-256 {saved['sha']}。"
        )
    elif previous_saved:
        status = {
            "verified": "当前文件与历史回执一致",
            "missing": "当前文件缺失",
            "changed": "当前文件已变化",
            "unverified": "当前文件尚未核对",
        }[previous_status]
        lines.append(
            f"本轮未确认新文件。历史草稿 {previous_saved['path']}，候选 {previous_saved['ref']}，"
            f"SHA-256 {previous_saved['sha']}。{status}。"
        )
    else:
        lines.append("未确认草稿保存。" if cp.get("requested_file") or cp.get("save_call") else "本轮没有另存回执。")
    if not saved and cp.get("save_status") not in (None, "previous_file_rechecked"):
        lines.append(cp["save_status"])
    if cp.get("unconfirmed_saves"):
        lines.append("以下路径的保存结果待核对：" + "、".join(cp["unconfirmed_saves"]))
    current_file = saved or (previous_saved if previous_status == "verified" else None)
    if c and (not current_file or current_file["ref"] != c["ref"]):
        lines.append(f"可继续处理候选 {c['ref']}（{c['parts']} 件，SHA-256 {c['sha']}）。")
    if c and c == cp["latest"] == cp["editable"] and cp.get("parameter_summary"):
        lines.append(f"候选 {c['ref']} 相对上一步的参数变化摘录（原生模型单位）")
        lines.extend(cp["parameter_summary"])
    if cp["latest"] and cp["latest"] != cp["editable"]:
        lines.append("最新候选未通过保存前检查。")
    if a:
        lines.append(
            f"分析版本 {a['ref']}，同版回执 {', '.join(a['receipts']) or '缺失'}。"
            + (a.get("gap") or a.get("error") or "")
        )
    elif prior := previous.get("analysis"):
        lines.append(f"历史分析版本 {prior['ref']}，本轮需求变更后的适用性待核对。")
    inputs = (brief or {}).get("inputs") or []
    if any(re.search(r"任务能量|能量依据|mission energy", text, re.I) for text in inputs):
        rows = [row for row in brief.get("items", []) if not row.get("superseded_by")]
        duration = next((row for row in reversed(rows) if row.get("subject") == "duration"), None)
        if duration and isinstance(duration.get("value"), (int, float)) and duration.get("unit") == "min":
            lines.append(f"当前训练时长要求为 {duration['value']:g} 分钟。")
        receipts = (a or {}).get("receipts") or {}
        if not receipts.get("parasite_drag"):
            lines.append("寄生阻力缺少本轮有效回执。")
        if not receipts.get("vspaero_sweep"):
            lines.append("扫角收敛缺少本轮有效回执。")
        lines.append("任务分段能量与额外储备尚未在本交付回执中核验。")
    if a or previous.get("analysis"):
        lines.append("设计尚未验证达标，现有证据不足以判定整个设计方向不可行。")
    return "\n".join(lines)
