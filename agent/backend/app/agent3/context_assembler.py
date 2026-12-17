"""KV-cache-friendly context assembly and two-level compaction for the native v5 Agent Loop.

Design principles:
  1. Immutable, concise SYSTEM_PROMPT (~3 KB) — byte-identical across turns for high KV cache hits.
  2. Append-only history from `a3_messages` (preserving DeepSeek `reasoning_content` on tool-call turns).
  3. Level-1 Non-Destructive Tool Result Clearing on wire projection (never mutates SQLite).
  4. Strict Chat Completions role hygiene: zero consecutive `user` messages (summaries merge into the
     following user turn, `<workspace_state>` precedes the active turn's request in one `user` message,
     and a trailing vision message is added ONLY when fresh post-edit render PNGs must be inspected).
  5. Level-2 Compaction: deterministic engineering checkpoint + bounded summary persisted as a
     `role='summary'` row in `a3_messages` when total estimated tokens > 65%.
"""
from __future__ import annotations

import json
import time
from typing import Any

from app.agent3.media import (
    AttachmentError,
    build_attachment_content_blocks,
    engineering_image_block,
)
from app.agent3.provider_client import complete_text
from app.agent3.provider_config import ContextBudget, resolve_context_budget
from app.compute.host import Cancelled
from app.config import render_context_keep_images
from app.models.capabilities import capabilities
from app.models.client import LLMConfig


class ContextBudgetExceededError(RuntimeError):
    """Raised when the assembled prompt + reserved output exceeds the model's context window."""

    code = "CONTEXT_WINDOW_EXCEEDED"


def _vision_enabled(state: Any, llm_config: LLMConfig | None = None) -> bool:
    """Respect per-model vision override, env override, and model capabilities."""
    try:
        cfg = llm_config
        if cfg is None:
            llm = getattr(state, "llm", None)
            cfg = getattr(llm, "config", None) if llm is not None else None
        if cfg is None:
            return False
        if hasattr(cfg, "vision_enabled"):
            return bool(cfg.vision_enabled)
        return bool(
            capabilities(
                str(getattr(cfg, "model", "") or ""),
                str(getattr(cfg, "base_url", "") or ""),
            ).get("vision")
        )
    except Exception:  # noqa: BLE001
        return False


def _to_openai_block(block: dict[str, Any]) -> dict[str, Any]:
    """Convert internal `{"type": "image", "base64", "mime_type"}` blocks into OpenAI `image_url` wire format."""
    if block.get("type") == "image" and isinstance(block.get("base64"), str):
        mime = str(block.get("mime_type") or "image/png")
        return {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{block['base64']}"}}
    return block


SYSTEM_PROMPT = """<role>
You are WebVSP's conceptual and detailed aircraft design assistant. Respond in the user's language and use SI units by default unless the user or model specifies otherwise.
</role>

<tools>
- `run_python`: Execute Python inline or from `/work/.../*.py`.
  - `runtime="vsp"` (`import openvsp as vsp; import vspkit as vk`): build or edit 3D OpenVSP geometry on a frozen snapshot (`snapshot_ref="blank"`, `"live"`, `/work/<file>.vsp3`, or a `candidate_ref`), optionally rendering immediately via `render`.
  - `runtime="engineering"` (`import aerolib as al`): run ISA atmosphere, 2D airfoil polars, constraint screening, Pareto sizing, Class II weights/V-n loads, 4-DOF dynamics, mission performance, native buildup, design ledger updates, and custom calculations.
- `vsp_analyze`: Run 1-6 native OpenVSP analyses in parallel on a frozen snapshot (`comp_mass`, `parasite_drag`, `vspaero_sweep`, `vspaero_stability`, `wave_drag`, `blade_element`, `export_cad`, etc.). Pass shared `flow` (SI) and `reference` (in the model's declared length unit).
- `vsp_render`: Render orthographic, detail, xray, section-sheet, blueprint-overlay, or custom-camera PNG views and geometry/interference audits on a frozen snapshot.
- `vsp_inspect` / `inspect_live`: Call `vsp_inspect(candidate_ref="live")` once (without `geometry_id`) to freeze a reusable `candidate_ref` and read top-level parts (up to `limit`, default 50 per page; if `next_offset` is non-null, call again with `offset=next_offset` until `null`) with each part's origin, full-symmetry bbox, wing panels/sections, fuselage station envelope, stored mass, named sets, VSPAERO config, and unit evidence; reuse that `candidate_ref` in `vsp_render`, `vsp_analyze`, and `run_python` instead of re-freezing `"live"`. Use `inspect_live` only for quick lightweight live-canvas checks.
- `fs_read` / `fs_write`: Read/search `/work`, `/knowledge`, `/skills`, and `/docs/api` (`aerolib`, `vspkit`, `components`); write/edit `/work` files, save a `candidate_ref` via `action="save_candidate"`, open a `/work/*.vsp3`, or promote a candidate to the live canvas via `action="apply_live"`.
- `ask_user`: Ask a concise clarification question with recommended options when critical mission or architecture inputs are unspecified.
</tools>

<principles>
- Engineering honesty: Separate user requirements, explicit assumptions, exploratory conceptual estimates, and verified native solver receipts. Cite exact `artifact_ref` / `candidate_ref` values from this session and never carry forward stale numbers after a geometry change.
- Units and geometry scope: OpenVSP has no global length unit; verify scale and named set membership with `vsp_inspect` before running solvers, and keep reference dimensions consistent with the declared unit.
- Solver validity: Process exit 0 does not imply physical convergence or flight validity. Check VSPAERO convergence (`log10(MaxResidual) <= -2`), sweep coverage, and method limits (potential flow does not capture viscous stall; rigid mass does not verify aeroelasticity).
- Live edit vs. durable save: A frozen candidate is neither applied to the live viewport (`apply_live`) nor durably saved to `/work` (`save_candidate`). Treat them separately, respect `<pinned_parms>`, and report a save only after receiving a verified write receipt.
- Efficiency: Batch independent analyses in one `vsp_analyze` call, iterate 3D geometry inline via `run_python(runtime="vsp", code=..., render="detail_4view")` (saving to `/work/*.vsp3` via `fs_write(action="save_candidate")` once verified), and inspect renders visually before delivering a 3D model. Only `fs_read` `/docs/api/...` or `/skills/...` when you need details beyond the quickref below.
</principles>

<quickref>
Core `vspkit` (`import vspkit as vk`, inside `with vk.batch():`):
- `vk.add_fuselage(name, length, max_width, max_height, x=0, z=0, preset="uav_slender"|"ga_cabin"|"evtol_cabin"|"transport"|"supersonic")`
- `vk.add_wing(name, span, area, taper=0.55, sweep_le_deg=0, dihedral_deg=0, twist_tip_deg=0, airfoil="2412", sym="xz", x=0, z=0, rotate_x=0)`
- `vk.add_wing_panels(name, panels=[{"semi_span":..,"root_chord":..,"tip_chord":..,"sweep_le_deg":..,"dihedral_deg":..,"twist_deg":..,"airfoil":..}], sym="xz", x=0, z=0)` (`semi_span` is per-side panel span; if passing `span` with `sym="xz"`, `span` is FULL mirrored span = `2 * semi_span`)
- `vk.add_tail_assembly(kind="conventional"|"t_tail"|"v_tail"|"h_tail"|"canard", x=..., z=..., h_span=..., h_area=..., v_span=..., v_area=..., sweep_deg=15, taper=0.55, airfoil="0012", controls=True, mass_kg=...)`
- `vk.add_prop_unit(name, diameter, x=..., y=0, z=0, kind="tractor"|"pusher"|"tilt_rotor", blades=3, sym="none", mass_kg=...)`
- `vk.add_packaging_bay(name, length, width, height, x=..., z=0, kind="payload"|"battery"|"avionics"|"fuel", parent=..., mass_kg=...)`
- `vk.add_control_surface(wing_gid, name, u_start=0.55, u_end=0.92, chord_frac=0.25, mode="roll"|"pitch"|"yaw"|"flap"|"elevon"|"ruddervator")`
- `vk.set_mass_props(gid, mass_kg=..., cg=[dx, dy, dz])` (component-local CG offset; auto-divides across copies; never put mass on PROP)
- `vk.finalize_aircraft(oml_geoms=[...], lifting_geoms=[...], packaging_geoms=[...], ref_wing=wing_gid, vinf=..., rho=1.225, length_unit="m")` -> returns `sets`, `reference`, `stored_mass_kg`, `cg_mac_fraction`, `tail_volumes`.
Standard batch analysis: `vsp_analyze(snapshot_ref=<ref>, analyses=["comp_mass","parasite_drag","vspaero_sweep","vspaero_stability"], flow={"vinf_m_s":..,"altitude_m":0,"alpha_start_deg":-4,"alpha_end_deg":10,"alpha_points":8,"stability_alpha_deg":2,"wake_iter":16}, reference={"length_unit":"m","sref":..,"bref":..,"cref":..,"cg":"auto_from_mass","oml_set":<sets.oml_set>,"lifting_set":<sets.lifting_set>,"mass_set":0})` (always use the exact `sets` indices returned by `finalize_aircraft()` or `vsp_inspect()`, never hardcode 3/4/5).
</quickref>"""

_LEVEL1_FOLD_CHAR_THRESHOLD = 1500
_LEVEL1_KEEP_RECENT_ASSISTANT_TURNS = 2
_LEVEL1_BLOCK_STRIDE = 8
_CHECKPOINT_RECEIPT_LIMIT = 8
_CHECKPOINT_EDIT_LIMIT = 3
_BASE_OVERHEAD_TOKENS = 2400  # SYSTEM_PROMPT + 8 compact tool schemas


def estimate_tokens(
    messages: list[dict[str, Any]],
    *,
    last_prompt_tokens: int = 0,
    tool_schemas: list[dict[str, Any]] | None = None,
    include_base_overhead: bool = True,
) -> int:
    """CJK-aware conservative token estimate covering system prompt, tools, images, and messages."""
    ascii_chars = 0
    non_ascii_chars = 0
    images = 0

    def _count_text(text: str) -> None:
        nonlocal ascii_chars, non_ascii_chars
        if not text:
            return
        total = len(text)
        enc = len(text.encode("utf-8", errors="ignore"))
        non_ascii = max(0, (enc - total) // 2)
        non_ascii_chars += non_ascii
        ascii_chars += max(0, total - non_ascii)

    for msg in messages:
        content = msg.get("content")
        if isinstance(content, str):
            _count_text(content)
            if '"view_image"' in content:
                images += 1
        elif isinstance(content, list):
            for block in content:
                if isinstance(block, dict):
                    if block.get("type") == "image_url":
                        images += 1
                    else:
                        _count_text(str(block.get("text") or ""))
        if msg.get("reasoning_content"):
            _count_text(str(msg["reasoning_content"]))
        if msg.get("tool_calls"):
            _count_text(json.dumps(msg["tool_calls"], ensure_ascii=False))
        meta = msg.get("metadata")
        if isinstance(meta, dict) and isinstance(meta.get("workspace_state"), str):
            _count_text(meta["workspace_state"])

    if tool_schemas is not None:
        _count_text(json.dumps(tool_schemas, ensure_ascii=False))
        overhead = 200
    elif include_base_overhead:
        overhead = _BASE_OVERHEAD_TOKENS
    else:
        overhead = 0

    est = overhead + int(ascii_chars / 3.5) + int(non_ascii_chars * 0.9) + images * 1000
    return max(est, int(last_prompt_tokens or 0))


def _tool_data(row: dict[str, Any]) -> dict[str, Any]:
    content = row.get("content")
    if not isinstance(content, str) or not content.startswith("{"):
        return {}
    try:
        payload = json.loads(content)
    except ValueError:
        return {}
    data = payload.get("data") if isinstance(payload, dict) else None
    return data if isinstance(data, dict) else {}


def _analysis_headlines(data: dict[str, Any]) -> list[dict[str, Any]]:
    headlines = data.get("results_by_analysis")
    sha = data.get("snapshot_sha256")
    if not headlines and (analysis := data.get("analysis")) and isinstance(data.get("digest"), dict):
        digest = data["digest"]
        headlines = {
            analysis: {
                "artifact_ref": digest.get("artifact_ref"),
                **(data.get("metrics") or {}),
                **({"effective_setup": digest["effective_setup"]} if digest.get("effective_setup") else {}),
            }
        }
    if not isinstance(headlines, dict) or not isinstance(sha, str) or not sha:
        return []
    return [
        {**headline, "analysis": analysis, "snapshot_sha256": sha}
        for analysis, headline in headlines.items()
        if isinstance(headline, dict) and isinstance(headline.get("artifact_ref"), str) and headline["artifact_ref"]
    ]


def _edit_headline(data: dict[str, Any]) -> dict[str, Any] | None:
    """Keep the actual edits separate from subsequent queries, saves and analysis inputs."""
    if data.get("snapshot_unchanged") is not False or not data.get("candidate_ref") or not data.get("snapshot_sha256"):
        return None
    edit = {k: data[k] for k in ("candidate_ref", "source_sha256", "snapshot_sha256", "script_ref") if k in data}
    edit["label"] = str(data.get("label") or "")[:100]
    changes = data.get("parm_diff")
    if isinstance(changes, list) and changes:
        edit["changes_sample"] = [
            {k: row[k] for k in ("geom_id", "geom_name", "group", "parm", "old", "val") if k in row}
            for row in changes[:6]
            if isinstance(row, dict)
        ]
    summary = data.get("model_summary")
    settings = summary.get("vspaero") if isinstance(summary, dict) else None
    if isinstance(settings, dict) and settings:
        edit["stored_vspaero"] = {
            k: settings[k]
            for k in (
                "Sref",
                "bref",
                "cref",
                "Xcg",
                "Ycg",
                "Zcg",
                "RefFlag",
                "ThinGeomSet",
                "GeomSet",
                "Vinf",
                "MachStart",
                "ReCref",
                "WakeNumIter",
            )
            if k in settings
        }
    return edit


def _fold_old_tool_result(row: dict[str, Any]) -> str:
    """Compact wire representation for old verbose tool outputs (SQLite record stays intact)."""
    tool_name = row.get("tool_name") or "tool"
    ok = row.get("ok")
    meta = row.get("metadata") if isinstance(row.get("metadata"), dict) else {}
    summary = str(meta.get("summary") or "").strip()[:160]
    art_ref = row.get("artifact_ref") or meta.get("candidate_ref") or meta.get("artifact_ref") or ""
    parts = [f"[compacted tool result: {tool_name} ok={ok}"]
    if summary:
        parts.append(f"summary={summary!r}")
    if art_ref:
        parts.append(f"ref={art_ref}")
    if tool_name == "run_python" and ok and (edit := _edit_headline(_tool_data(row))):
        parts.append(f"edit={json.dumps(edit, ensure_ascii=False, separators=(',', ':'))}")
    if tool_name == "vsp_analyze" and ok:
        headlines = _analysis_headlines(_tool_data(row))
        if headlines:
            parts.append(f"receipts={json.dumps(headlines, ensure_ascii=False, separators=(',', ':'))}")
    parts.append("— use al.artifacts.read_json(ref) or fs_read() if details needed]")
    return " ".join(parts)


def _level1_cutoff_idx(
    rows: list[dict[str, Any]],
    est_tokens: int,
    *,
    budget: ContextBudget | None = None,
) -> int:
    """Quantized Level-1 fold cutoff driven by the active model's effective input budget."""
    active_budget = budget or resolve_context_budget(None, None)
    assistant_indices = [idx for idx, r in enumerate(rows) if r["role"] == "assistant"]
    if est_tokens >= active_budget.force_compact_threshold and len(assistant_indices) >= 2:
        return assistant_indices[-1]
    if est_tokens >= active_budget.level1_fold_threshold and len(assistant_indices) > _LEVEL1_KEEP_RECENT_ASSISTANT_TURNS:
        foldable = len(assistant_indices) - _LEVEL1_KEEP_RECENT_ASSISTANT_TURNS
        quantized = (foldable // _LEVEL1_BLOCK_STRIDE) * _LEVEL1_BLOCK_STRIDE
        if quantized > 0:
            return assistant_indices[quantized]
    return -1


def preflight_check_context_budget(
    wire_messages: list[dict[str, Any]],
    tool_schemas: list[dict[str, Any]] | None,
    budget: ContextBudget,
) -> list[dict[str, Any]]:
    """Enforce `estimated_input + output_limit <= context_window` before sending to the gateway."""
    est = estimate_tokens(wire_messages, last_prompt_tokens=0, tool_schemas=tool_schemas)
    if est <= budget.effective_input_budget:
        return wire_messages

    # Trim oversized tool payloads oldest-first before failing hard.
    trimmed = [dict(msg) for msg in wire_messages]
    for msg in trimmed:
        if est <= budget.effective_input_budget:
            break
        if msg.get("role") == "tool" and isinstance(msg.get("content"), str) and len(msg["content"]) > 800:
            raw = msg["content"]
            msg["content"] = raw[:500] + "\n…[trimmed to fit model context window]"
            est = estimate_tokens(trimmed, last_prompt_tokens=0, tool_schemas=tool_schemas)

    if est <= budget.effective_input_budget:
        return trimmed

    reserve = budget.output_limit if budget.output_limit is not None else budget.output_reserve
    raise ContextBudgetExceededError(
        f"当前上下文估算 {est} tokens + 输出预留 {reserve} tokens 超出模型窗口 {budget.context_window} tokens。"
        "请新建会话、精简附件/长输出，或在设置中切换更大上下文窗口的模型。"
    )


def _estimate_folded_tokens(rows: list[dict[str, Any]], cutoff_idx: int) -> int:
    """Estimate token footprint AFTER applying Level-1 folding up to `cutoff_idx`."""
    if cutoff_idx <= 0:
        return estimate_tokens(rows, last_prompt_tokens=0)
    folded_rows: list[dict[str, Any]] = []
    for idx, row in enumerate(rows):
        content = row.get("content") or ""
        if row["role"] == "tool" and idx < cutoff_idx and len(content) > _LEVEL1_FOLD_CHAR_THRESHOLD:
            folded_rows.append({**row, "content": _fold_old_tool_result(row)})
        else:
            folded_rows.append(row)
    return estimate_tokens(folded_rows, last_prompt_tokens=0)


def _ui_state_sig(ui_context: dict[str, Any] | None) -> str:
    """Compact fingerprint of manual edits, pins and the displayed candidate."""
    if not isinstance(ui_context, dict):
        return ""
    payload = {
        "active_candidate_ref": ui_context.get("active_candidate_ref") or None,
        "pinned_parms": ui_context.get("pinned_parms") or [],
        "manual_edit_diff": ui_context.get("manual_edit_diff") or None,
    }
    return json.dumps(payload, sort_keys=True, ensure_ascii=False)


def _to_wire_tool_calls(tool_calls: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Serialize assistant tool calls with guaranteed valid JSON object strings for strict proxies."""
    wire: list[dict[str, Any]] = []
    for tc in tool_calls:
        if not isinstance(tc, dict):
            continue
        if tc.get("parse_error"):
            raw_args = "{}"
        else:
            raw_args = tc.get("raw_arguments")
            if not isinstance(raw_args, str) or not raw_args.strip():
                raw_args = json.dumps(tc.get("arguments") or {}, ensure_ascii=False)
            else:
                try:
                    json.loads(raw_args)
                except ValueError:
                    raw_args = json.dumps(tc.get("arguments") or {}, ensure_ascii=False)
        wire.append({
            "id": str(tc.get("id") or "call_0"),
            "type": "function",
            "function": {
                "name": str(tc.get("name") or ""),
                "arguments": raw_args,
            },
        })
    return wire


def _append_or_merge_user(wire: list[dict[str, Any]], content: str | list[dict[str, Any]]) -> None:
    """Append a user message, merging into `wire[-1]` if the previous message is already `role='user'`."""
    if wire and wire[-1].get("role") == "user":
        prev = wire[-1]["content"]
        if isinstance(prev, str) and isinstance(content, str):
            wire[-1]["content"] = f"{prev}\n\n{content}" if prev and content else (prev or content)
            return
        prev_blocks = [{"type": "text", "text": prev}] if isinstance(prev, str) else list(prev)
        new_blocks = [{"type": "text", "text": content}] if isinstance(content, str) else list(content)
        wire[-1]["content"] = [*prev_blocks, *new_blocks]
        return
    wire.append({"role": "user", "content": content})


def _latest_turn_render_blocks(
    state: Any,
    project_id: str,
    rows: list[dict[str, Any]],
    keep_last_k: int,
) -> list[dict[str, Any]]:
    """Attach up to K fresh post-edit render PNGs from the active turn (never a stale pre-edit render alone)."""
    if keep_last_k <= 0:
        return []
    turn_start = 0
    for idx in range(len(rows) - 1, -1, -1):
        if rows[idx]["role"] == "user":
            turn_start = idx + 1
            break
    turn_rows = rows[turn_start:]

    entries: list[tuple[int, dict[str, Any], dict[str, str], bool]] = []
    latest_mutation_idx = -1
    for idx, row in enumerate(turn_rows):
        if row["role"] != "tool":
            continue
        tname = row.get("tool_name") or ""
        meta = row.get("metadata") if isinstance(row.get("metadata"), dict) else {}
        data = meta.get("data") if isinstance(meta.get("data"), dict) else None
        if data is None and row.get("content"):
            try:
                parsed = json.loads(row["content"])
                if isinstance(parsed, dict) and isinstance(parsed.get("data"), dict):
                    data = parsed["data"]
            except ValueError:
                data = None
        if not isinstance(data, dict) or row.get("ok") is False:
            continue

        if tname == "run_python" and data.get("runtime") != "engineering":
            is_unchanged = data.get("snapshot_unchanged") is True
            view_img = data.get("view_image")
            if isinstance(view_img, dict) and view_img.get("artifact_ref"):
                ident = data.get("model_identity") if isinstance(data.get("model_identity"), dict) else {}
                entries.append((
                    idx,
                    view_img,
                    {
                        "kind": "RENDER IMAGE",
                        "label": str(ident.get("label") or data.get("label") or "candidate"),
                        "snap_ref": str(ident.get("snapshot_ref") or data.get("candidate_ref") or "unknown"),
                        "short_sha": str(ident.get("short_sha") or str(data.get("snapshot_sha256") or "")[:8]),
                        "art_ref": str(view_img["artifact_ref"]),
                    },
                    not is_unchanged,
                ))
            if not is_unchanged:
                latest_mutation_idx = idx
            continue

        if tname == "vsp_render":
            view_img = data.get("view_image")
            if isinstance(view_img, dict) and view_img.get("artifact_ref"):
                ident = data.get("model_identity") if isinstance(data.get("model_identity"), dict) else {}
                entries.append((
                    idx,
                    view_img,
                    {
                        "kind": "RENDER IMAGE",
                        "label": str(ident.get("label") or "model"),
                        "snap_ref": str(ident.get("snapshot_ref") or data.get("snapshot_ref") or "unknown"),
                        "short_sha": str(ident.get("short_sha") or str(data.get("snapshot_sha256") or "")[:8]),
                        "art_ref": str(view_img["artifact_ref"]),
                    },
                    False,
                ))

    if not entries:
        return []

    def _ai_after(msg_idx: int) -> int:
        return sum(1 for later in turn_rows[msg_idx + 1 :] if later["role"] == "assistant")

    post_edit = [
        e
        for e in entries
        if (e[0] > latest_mutation_idx or (e[0] == latest_mutation_idx and e[3]))
        and _ai_after(e[0]) == 0
    ]
    if not post_edit:
        return []

    pre_edit = [e for e in entries if latest_mutation_idx >= 0 and e[0] < latest_mutation_idx]

    def _tag(meta: dict[str, str], prefix: str) -> str:
        return (
            f"[{prefix} {meta['kind']} -> model='{meta['label']}', snapshot_ref='{meta['snap_ref']}', "
            f"sha256='{meta['short_sha']}', artifact_ref='{meta['art_ref']}']"
        )

    def _load(desc: dict[str, Any]) -> dict[str, Any] | None:
        try:
            blk = engineering_image_block(state, project_id, desc)
            return _to_openai_block(blk) if isinstance(blk, dict) else None
        except Exception:  # noqa: BLE001
            return None

    blocks: list[dict[str, Any]] = []
    if len(post_edit) == 1 and keep_last_k >= 2 and pre_edit:
        _, post_desc, post_meta, _ = post_edit[0]
        post_img = _load(post_desc)
        if post_img is None:
            return []
        _, pre_desc, pre_meta, _ = pre_edit[-1]
        pre_img = _load(pre_desc)
        if pre_img is not None:
            blocks.append({"type": "text", "text": _tag(pre_meta, "BEFORE-EDIT / STALE")})
            blocks.append(pre_img)
        blocks.append({"type": "text", "text": _tag(post_meta, "AFTER-EDIT / CURRENT")})
        blocks.append(post_img)
        return blocks

    for _, desc, meta, _ in post_edit[-keep_last_k:]:
        img = _load(desc)
        if img is None:
            continue
        blocks.append({"type": "text", "text": _tag(meta, "ATTACHED")})
        blocks.append(img)
    return blocks


def _skills_index(store: Any, project_id: str) -> str:
    from app.agent3 import skill_registry

    try:
        items = [s for s in skill_registry.list_skills(store, project_id) if s.get("enabled")]
    except Exception:  # noqa: BLE001
        return ""
    if not items:
        return ""
    lines = ["Enabled skills (read on demand via `fs_read(path='/skills/<name>/SKILL.md')`):"]
    for item in items[:12]:
        lines.append(f"- /skills/{item['name']}/SKILL.md: {(item.get('description') or '')[:160]}")
    return "\n".join(lines)


def _memory_index(store: Any, project_id: str) -> str:
    try:
        approved = store.list_memory(project_id, "approved")[:16]
        rejected = store.list_memory(project_id, "rejected")[:8]
    except Exception:  # noqa: BLE001
        return ""
    if not approved and not rejected:
        return ""
    lines: list[str] = []
    if approved:
        lines.append("Confirmed project memory:")
        for item in approved:
            lines.append(f"- [{item.kind}] {item.text[:180]}")
    if rejected:
        lines.append("Rejected (do not repeat):")
        for item in rejected:
            lines.append(f"- {item.text[:140]}")
    return "\n".join(lines)


def _ledger_brief(state: Any, project_id: str) -> str:
    """Extract concise engineering metrics from the project's SQLite ledger."""
    try:
        from app.agent3.ledger.repo import SQLiteLedgerRepo

        ledger = SQLiteLedgerRepo(state.database).read(project_id)
    except Exception:  # noqa: BLE001
        return ""
    if not isinstance(ledger, dict) or not ledger.get("version"):
        return ""
    summary: dict[str, Any] = {"version": ledger.get("version")}
    baseline = ledger.get("baseline")
    if isinstance(baseline, dict) and (baseline.get("snapshot_ref") or baseline.get("workspace_path")):
        summary["baseline"] = {
            k: baseline[k]
            for k in ("snapshot_ref", "workspace_path", "length_unit")
            if baseline.get(k) is not None
        }
    mission = ledger.get("mission")
    if isinstance(mission, dict) and mission:
        summary["mission"] = {
            k: mission[k]
            for k in ("name", "propulsion_type", "engine_type", "fuel_available_kg", "energy_available_wh")
            if mission.get(k) is not None
        }
    specs = ledger.get("specs")
    if isinstance(specs, dict) and specs:
        summary["specs"] = [
            {
                "id": sid,
                **{
                    k: s[k]
                    for k in ("quantity", "unit", "lower", "upper", "hard")
                    if isinstance(s, dict) and s.get(k) is not None
                },
            }
            for sid, s in list(specs.items())[:10]
            if isinstance(s, dict)
        ]
    elif isinstance(specs, list) and specs:
        summary["specs"] = [
            {
                k: s[k]
                for k in ("id", "quantity", "unit", "lower", "upper", "hard")
                if isinstance(s, dict) and s.get(k) is not None
            }
            for s in specs[:10]
            if isinstance(s, dict)
        ]
    ce = ledger.get("constraint_envelope")
    if isinstance(ce, dict) and isinstance(ce.get("selected_design_point"), dict):
        summary["selected_design_point"] = ce["selected_design_point"]
    buildup = ledger.get("buildup")
    if isinstance(buildup, dict) and buildup:
        drag = buildup.get("drag") if isinstance(buildup.get("drag"), dict) else {}
        mass = buildup.get("mass") if isinstance(buildup.get("mass"), dict) else {}
        stab = buildup.get("stability") if isinstance(buildup.get("stability"), dict) else {}
        bu_brief = {
            "status": buildup.get("status"),
            "snapshot_sha256": str(buildup["snapshot_sha256"])[:12] if buildup.get("snapshot_sha256") else None,
            "mass_kg": mass.get("mass_kg"),
            "cd0": drag.get("parasite"),
            "cd_total": drag.get("total"),
            "cl": buildup.get("lift"),
            "static_margin_at_aft_cg": stab.get("static_margin_at_aft_cg"),
            "neutral_point": stab.get("neutral_point"),
        }
        cleaned = {k: v for k, v in bu_brief.items() if v is not None}
        if cleaned:
            summary["buildup"] = cleaned
    mc = ledger.get("mission_closure")
    if isinstance(mc, dict) and mc:
        mc_brief = {
            k: mc[k]
            for k in ("status", "range_km", "energy_wh", "margin_wh", "fuel_required_kg", "fuel_margin_kg")
            if mc.get(k) is not None
        }
        if mc_brief:
            summary["mission_closure"] = mc_brief
    return json.dumps(summary, ensure_ascii=False)[:1800]


def _workspace_state_suffix(
    state: Any,
    store: Any,
    project_id: str,
    *,
    thread_id: str | None = None,
    ui_context: dict[str, Any] | None = None,
    browser_context: dict[str, Any] | None = None,
    has_live_browser: bool = False,
) -> str:
    """Build `<workspace_state>` block attached to the active turn's user message."""
    _ = thread_id
    sections: list[str] = []
    if skills := _skills_index(store, project_id):
        sections.append(skills)
    if memory := _memory_index(store, project_id):
        sections.append(memory)
    if ledger := _ledger_brief(state, project_id):
        sections.append(f"<ledger_brief>\n{ledger}\n</ledger_brief>")

    if isinstance(ui_context, dict):
        preview = ui_context.get("active_candidate_ref")
        if isinstance(preview, str) and preview:
            sections.append(
                "<candidate_preview>\n"
                + json.dumps(preview, ensure_ascii=False).replace("<", "\\u003c")
                + "\n</candidate_preview>"
            )
        if ui_context.get("pinned_parms"):
            sections.append(
                "<pinned_parms>\n"
                + json.dumps(ui_context["pinned_parms"], ensure_ascii=False).replace("<", "\\u003c")[:1800]
                + "\n</pinned_parms>"
            )
        if ui_context.get("manual_edit_diff"):
            sections.append(
                "<manual_model_edits>\n"
                + json.dumps(ui_context["manual_edit_diff"], ensure_ascii=False).replace("<", "\\u003c")[:1800]
                + "\n</manual_model_edits>"
            )
        if ui_context.get("installed_components"):
            comp_lines: list[str] = []
            for comp in ui_context["installed_components"][:32]:
                if not isinstance(comp, dict):
                    continue
                parts = [
                    f"{k}={str(v).replace('<', chr(92) + 'u003c')}"
                    for k, v in comp.items()
                    if v not in (None, "", [])
                ]
                if parts:
                    comp_lines.append("- " + ", ".join(parts))
            if comp_lines:
                sections.append("<installed_components>\n" + "\n".join(comp_lines)[:2000] + "\n</installed_components>")
        trimmed_ui = {
            k: v
            for k, v in ui_context.items()
            if k not in {"pinned_parms", "manual_edit_diff", "installed_components", "active_candidate_ref"} and v not in (None, [], {})
        }
        if trimmed_ui:
            sections.append(
                "<live_ui_context>\n"
                + json.dumps(trimmed_ui, ensure_ascii=False).replace("<", "\\u003c")[:1200]
                + "\n</live_ui_context>"
            )

    if isinstance(browser_context, dict) and browser_context:
        sections.append(
            "<browser_context>\n"
            + json.dumps(browser_context, ensure_ascii=False).replace("<", "\\u003c")[:800]
            + "\n</browser_context>"
        )

    sections.append(
        f"<runtime_mode>live_browser={'connected' if has_live_browser else 'headless_native'}</runtime_mode>"
    )
    return "<workspace_state>\n" + "\n\n".join(sections) + "\n</workspace_state>"


def _safe_attachment_blocks(
    store: Any,
    thread_id: str,
    att_ids: list[str],
    *,
    vision_ok: bool,
) -> list[dict[str, Any]]:
    """Build OpenAI content blocks per attachment, degrading image attachments cleanly on text-only models."""
    blocks: list[dict[str, Any]] = []
    for aid in att_ids:
        if not isinstance(aid, str) or not aid.strip():
            continue
        try:
            built = build_attachment_content_blocks(store, thread_id, [aid], supports_images=vision_ok)
            blocks.extend(_to_openai_block(b) for b in built)
        except AttachmentError as err:
            if getattr(err, "code", None) == "VISION_UNSUPPORTED" or not vision_ok:
                blocks.append({
                    "type": "text",
                    "text": f"[Image attachment {aid} omitted: active model does not support vision input.]",
                })
            else:
                blocks.append({
                    "type": "text",
                    "text": f"[Attachment {aid} unavailable: {err}]",
                })
    return blocks


def assemble_messages(
    state: Any,
    store: Any,
    thread_id: str,
    project_id: str,
    *,
    ui_context: dict[str, Any] | None = None,
    browser_context: dict[str, Any] | None = None,
    has_live_browser: bool = False,
    last_prompt_tokens: int = 0,
    llm_config: LLMConfig | None = None,
) -> list[dict[str, Any]]:
    """Build KV-cache-friendly OpenAI chat messages with strict role alternation and frozen per-turn state."""
    rows = store.list_messages_since_summary(thread_id)
    cfg = llm_config if llm_config is not None else getattr(getattr(state, "llm", None), "config", None)
    budget = resolve_context_budget(
        getattr(cfg, "context_window", None),
        getattr(cfg, "max_output_tokens", None),
    )
    vision_ok = _vision_enabled(state, llm_config=cfg)
    wire: list[dict[str, Any]] = [{"role": "system", "content": SYSTEM_PROMPT}]

    est_tokens = estimate_tokens(rows, last_prompt_tokens=last_prompt_tokens)
    cutoff_idx = _level1_cutoff_idx(rows, est_tokens, budget=budget)
    current_ui_sig = _ui_state_sig(ui_context)

    last_user_row_idx = -1
    last_summary_row_idx = -1
    for idx, r in enumerate(rows):
        if r["role"] == "user":
            last_user_row_idx = idx
        elif r["role"] == "summary":
            last_summary_row_idx = idx
    state_host_idx = last_user_row_idx if last_user_row_idx >= 0 else last_summary_row_idx

    for idx, row in enumerate(rows):
        role = row["role"]
        content = row.get("content") or ""
        meta = dict(row.get("metadata")) if isinstance(row.get("metadata"), dict) else {}

        if role in {"summary", "user"}:
            original_meta = meta.copy()
            frozen_state = meta.get("workspace_state")
            # Freeze workspace_state once per user message; never mutate an earlier message in-place
            # on mid-turn UI/file changes, as doing so invalidates the entire upstream KV cache prefix.
            if not isinstance(frozen_state, str) and idx == state_host_idx:
                frozen_state = _workspace_state_suffix(
                    state,
                    store,
                    project_id,
                    thread_id=thread_id,
                    ui_context=ui_context,
                    browser_context=browser_context,
                    has_live_browser=has_live_browser,
                )
                meta["workspace_state"] = frozen_state
                meta["workspace_state_ui_sig"] = current_ui_sig
            if meta != original_meta and row.get("id") and hasattr(store, "update_message_metadata"):
                try:
                    store.update_message_metadata(int(row["id"]), meta)
                except Exception:  # noqa: BLE001
                    pass

            user_text = (
                f"<earlier_session_checkpoint>\n{content}\n</earlier_session_checkpoint>"
                if role == "summary"
                else content
            )
            if isinstance(frozen_state, str) and frozen_state:
                user_text = f"{frozen_state}\n\n{user_text}"
            att_ids = meta.get("attachment_ids") if isinstance(meta.get("attachment_ids"), list) else []
            if att_ids:
                blocks = _safe_attachment_blocks(store, thread_id, att_ids, vision_ok=vision_ok)
                if blocks:
                    _append_or_merge_user(wire, [{"type": "text", "text": user_text}, *blocks])
                    continue
            _append_or_merge_user(wire, user_text)
        elif role == "assistant":
            msg: dict[str, Any] = {"role": "assistant", "content": content}
            if row.get("tool_calls"):
                msg["tool_calls"] = _to_wire_tool_calls(row["tool_calls"])
            if row.get("reasoning_content"):
                msg["reasoning_content"] = row["reasoning_content"]
            wire.append(msg)
        elif role == "tool":
            wire_content = (
                _fold_old_tool_result(row)
                if idx < cutoff_idx and len(content) > _LEVEL1_FOLD_CHAR_THRESHOLD
                else content
            )
            wire.append({
                "role": "tool",
                "tool_call_id": str(row.get("tool_call_id") or "call_0"),
                "content": wire_content,
            })

    if state_host_idx < 0:
        state_text = _workspace_state_suffix(
            state,
            store,
            project_id,
            ui_context=ui_context,
            browser_context=browser_context,
            has_live_browser=has_live_browser,
        )
        _append_or_merge_user(wire, state_text)

    if vision_ok:
        img_blocks = _latest_turn_render_blocks(state, project_id, rows, render_context_keep_images())
        if img_blocks:
            _append_or_merge_user(
                wire,
                [{"type": "text", "text": "Latest native geometry render(s) for visual inspection:"}, *img_blocks],
            )
    return wire


def maybe_compact_history(
    state: Any,
    store: Any,
    thread_id: str,
    project_id: str,
    run_id: str,
    *,
    token: Any = None,
    last_prompt_tokens: int = 0,
    llm_config: LLMConfig | None = None,
) -> bool:
    """Level-2 Compaction: persist checkpoint + summary when estimated tokens exceed dynamic model budget."""
    rows = store.list_messages_since_summary(thread_id)
    if len(rows) < 2:
        return False
    if store.dangling_tool_calls(thread_id):
        return False

    cfg = llm_config if llm_config is not None else getattr(getattr(state, "llm", None), "config", None)
    budget = resolve_context_budget(
        getattr(cfg, "context_window", None),
        getattr(cfg, "max_output_tokens", None),
    )

    raw_est = estimate_tokens(rows, last_prompt_tokens=0)
    last_tokens = int(last_prompt_tokens or 0)
    cutoff_idx = _level1_cutoff_idx(rows, max(raw_est, last_tokens), budget=budget)
    folded_est = _estimate_folded_tokens(rows, cutoff_idx)

    last_asst_idx = -1
    for i in range(len(rows) - 1, -1, -1):
        if rows[i]["role"] == "assistant":
            last_asst_idx = i
            break
    prev_rows = rows[:last_asst_idx] if last_asst_idx > 0 else rows
    prev_raw_est = estimate_tokens(prev_rows, last_prompt_tokens=0)
    prev_cutoff_idx = _level1_cutoff_idx(prev_rows, max(prev_raw_est, last_tokens), budget=budget)
    if cutoff_idx > prev_cutoff_idx and last_tokens > 0:
        prev_folded_est = _estimate_folded_tokens(prev_rows, prev_cutoff_idx)
        fold_ratio = min(1.0, folded_est / max(1, prev_folded_est))
    else:
        fold_ratio = 1.0
    scaled_last = int(last_tokens * fold_ratio)
    est_tokens = max(folded_est, scaled_last)
    if len(rows) < 12:
        if est_tokens < budget.force_compact_threshold:
            return False
    elif est_tokens < budget.level2_compact_threshold:
        return False

    t0 = time.perf_counter()
    # Preserve the active trailing user turn verbatim so compaction NEVER truncates
    # or silently drops the user's current request or attachments.
    preserved_user: dict[str, Any] | None = None
    last_row = rows[-1]
    if last_row.get("role") == "user":
        last_meta = last_row.get("metadata") if isinstance(last_row.get("metadata"), dict) else {}
        if not last_meta.get("is_resume_prompt"):
            preserved_user = last_row

    history_rows = rows[:-1] if preserved_user is not None else rows
    if not history_rows or (len(history_rows) == 1 and history_rows[0].get("role") == "summary"):
        return False

    active_user_text = ""
    active_att_ids: list[str] = []
    for r in reversed(rows):
        if r["role"] == "user":
            candidate_text = str(r.get("content") or "").strip()
            rmeta = r.get("metadata") if isinstance(r.get("metadata"), dict) else {}
            if not active_att_ids and isinstance(rmeta.get("attachment_ids"), list):
                active_att_ids = [str(a) for a in rmeta["attachment_ids"] if isinstance(a, str)]
            if rmeta.get("is_resume_prompt"):
                continue
            active_user_text = candidate_text
            break

    ledger = _ledger_brief(state, project_id)
    recent_edits: dict[str, dict[str, Any]] = {}
    latest_ev_sha: str | None = None
    latest_ev_map: dict[str, Any] = {}
    latest_metrics: dict[str, str] = {}
    recent_receipts: dict[str, dict[str, Any]] = {}
    saved_paths: list[str] = []
    for r in history_rows:
        if r.get("role") == "summary":
            metadata = r.get("metadata")
            if isinstance(metadata, dict):
                for edit in metadata.get("recent_edits", [])[-_CHECKPOINT_EDIT_LIMIT:]:
                    recent_edits[edit["candidate_ref"]] = dict(edit)
                prior_receipts = metadata.get("native_receipts")
                if isinstance(prior_receipts, list):
                    recent_receipts.update({
                        item["artifact_ref"]: item
                        for item in prior_receipts[-_CHECKPOINT_RECEIPT_LIMIT:]
                        if isinstance(item, dict) and isinstance(item.get("artifact_ref"), str)
                    })
            continue
        if r.get("role") != "tool" or not r.get("ok"):
            continue
        data = _tool_data(r)
        if r.get("tool_name") == "vsp_analyze":
            for headline in _analysis_headlines(data):
                ref = headline["artifact_ref"]
                recent_receipts.pop(ref, None)
                recent_receipts[ref] = headline
                if len(recent_receipts) > _CHECKPOINT_RECEIPT_LIMIT:
                    del recent_receipts[next(iter(recent_receipts))]
        if r.get("tool_name") == "run_python" and (edit := _edit_headline(data)):
            ref = edit["candidate_ref"]
            recent_edits.pop(ref, None)
            recent_edits[ref] = edit
            if len(recent_edits) > _CHECKPOINT_EDIT_LIMIT:
                del recent_edits[next(iter(recent_edits))]
        elif data.get("action") == "save_candidate" and data.get("durability_status") == "verified":
            edit = recent_edits.get(data.get("candidate_ref"))
            if edit and edit["snapshot_sha256"] == data.get("durable_sha256"):
                edit["saved_as"] = data.get("path")
        if isinstance(data.get("path"), str) and data["path"].startswith("/work/"):
            p = data["path"]
            if p not in saved_paths:
                saved_paths.append(p)
        if isinstance(data.get("evidence_map"), dict) and data["evidence_map"]:
            ev_sha_raw = data.get("snapshot_sha256")
            ev_sha = ev_sha_raw[:16] if isinstance(ev_sha_raw, str) and ev_sha_raw else None
            if ev_sha is None or ev_sha != latest_ev_sha:
                latest_ev_map = dict(data["evidence_map"])
                latest_metrics = {}
                latest_ev_sha = ev_sha
            else:
                latest_ev_map.update(data["evidence_map"])
            for item in data.get("batch") or []:
                if not isinstance(item, dict):
                    continue
                an = item.get("analysis")
                dg = item.get("digest") if isinstance(item.get("digest"), dict) else {}
                if an == "comp_mass" and isinstance(dg.get("mass_properties"), dict):
                    mp = dg["mass_properties"]
                    latest_metrics["comp_mass"] = f"comp_mass: mass_kg={mp.get('mass_kg')}, cg={mp.get('cg')}"
                elif an == "parasite_drag":
                    tot = dg.get("totals") or dg.get("drag") or {}
                    latest_metrics["parasite_drag"] = f"parasite_drag: {json.dumps(tot, ensure_ascii=False)[:180]}"
                elif an == "vspaero_stability" and isinstance(dg.get("rows"), list) and dg["rows"]:
                    row0 = dg["rows"][0]
                    if isinstance(row0, dict):
                        keep = {k: row0.get(k) for k in ("alpha_deg", "CL", "CD", "X_np", "SM", "CL_alpha", "CMm_alpha") if k in row0}
                        latest_metrics["vspaero_stability"] = f"vspaero_stability: {json.dumps(keep, ensure_ascii=False)}"
                elif an == "wave_drag":
                    wd = dg.get("wave_drag") if isinstance(dg.get("wave_drag"), dict) else dg
                    keep = {k: wd.get(k) for k in ("cd_wave", "CD_wave", "mach", "sref") if k in wd}
                    if keep:
                        latest_metrics["wave_drag"] = f"wave_drag: {json.dumps(keep, ensure_ascii=False)}"

    verified_lines: list[str] = []
    edit_block = (
        "Recent edits in order:\n"
        + "\n".join(json.dumps(row, ensure_ascii=False, separators=(",", ":")) for row in recent_edits.values())
    ) if recent_edits else ""
    if latest_ev_map:
        verified_lines.append(f"- latest evidence_map: `{json.dumps(latest_ev_map, ensure_ascii=False)}`")
    if saved_paths:
        verified_lines.append(f"- touched /work files: {', '.join(saved_paths[-10:])}")
    for m in latest_metrics.values():
        verified_lines.append(f"- {m}")
    verified_block = (
        "Verified Active Refs & Latest Measurements:\n" + "\n".join(verified_lines)
    ) if verified_lines else ""
    receipt_block = (
        "Recent native receipts (distinct by artifact_ref):\n"
        + "\n".join(json.dumps(row, ensure_ascii=False, separators=(",", ":")) for row in recent_receipts.values())
    ) if recent_receipts else ""

    transcript_excerpt: list[str] = []
    for r in history_rows[-40:]:
        role = r["role"]
        snippet = str(r.get("content") or "")[:300]
        if role == "tool":
            tname = r.get("tool_name") or "tool"
            transcript_excerpt.append(f"[tool:{tname} ok={r.get('ok')}] {snippet[:220]}")
        else:
            transcript_excerpt.append(f"[{role}] {snippet}")

    prompt_request_preview = active_user_text[:1200] if preserved_user is not None else active_user_text
    raw_prompt = (
        "Summarize the engineering progress below into a crisp structured checkpoint (<600 words):\n"
        "1. Active user request & design targets\n"
        "2. Active files in /work and latest frozen candidate_ref / SHA / evidence_map\n"
        "3. Key measured aerodynamic, mass, stability, and sizing numbers\n"
        "4. Open issues & immediate next steps\n\n"
        f"Active user request:\n{prompt_request_preview or '(continue task)'}\n\n"
        f"{verified_block}\n\n"
        f"{edit_block}\n\n"
        f"{receipt_block}\n\n"
        f"Ledger snapshot:\n{ledger or '(none)'}\n\n"
        "Recent turns:\n" + "\n".join(transcript_excerpt)
    )
    summary_text = ""
    try:
        summary_text = complete_text(
            state,
            "You produce ultra-concise factual aerospace engineering checkpoints. Preserve all exact IDs, file paths, and measured numbers.",
            raw_prompt,
            token=token,
            run_id=run_id,
            project_id=project_id,
            max_tokens=1000,
            llm_config=cfg,
        ).strip()
    except Cancelled:
        raise
    except Exception:  # noqa: BLE001
        summary_text = ""

    if token is not None and token.is_set():
        raise Cancelled("cancelled during compaction")

    if not summary_text:
        summary_text = (
            "Deterministic engineering checkpoint (auto-compacted):\n"
            f"Active request: {prompt_request_preview or '(continue task)'}\n"
            f"{verified_block}\n"
            f"Ledger: {ledger or '(none)'}\n"
            "Recent steps:\n" + "\n".join(transcript_excerpt[-12:])
        )
    else:
        prefixes: list[str] = []
        if preserved_user is None and active_user_text and active_user_text[:60] not in summary_text:
            prefixes.append(f"Active user request: {active_user_text}")
        missing_verified = bool(
            any(isinstance(ref, str) and ref and ref not in summary_text for ref in latest_ev_map.values())
            or (not latest_ev_map and any(p not in summary_text for p in saved_paths[-5:]))
        )
        if verified_block and missing_verified:
            prefixes.append(verified_block)
        if prefixes:
            summary_text = "\n\n".join(prefixes) + "\n\n" + summary_text

    if edit_block:
        summary_text = edit_block + "\n\n" + summary_text
    if receipt_block:
        summary_text = receipt_block + "\n\n" + summary_text

    duration_ms = round((time.perf_counter() - t0) * 1000, 1)
    after_tokens_est = max(1, int(len(summary_text) / 3.5))
    store.append_message(
        thread_id,
        "summary",
        summary_text,
        run_id=run_id,
        metadata={
            "compacted_messages": len(history_rows),
            "estimated_tokens_before": est_tokens,
            **({"recent_edits": list(recent_edits.values())} if recent_edits else {}),
            **({"native_receipts": list(recent_receipts.values())} if recent_receipts else {}),
            **({"attachment_ids": active_att_ids} if (active_att_ids and preserved_user is None) else {}),
        },
    )
    if preserved_user is not None:
        preserved_meta = dict(preserved_user.get("metadata")) if isinstance(preserved_user.get("metadata"), dict) else {}
        preserved_meta["preserved_after_compaction"] = True
        store.append_message(
            thread_id,
            "user",
            str(preserved_user.get("content") or ""),
            run_id=preserved_user.get("run_id") or run_id,
            metadata=preserved_meta,
        )
    store.append_event(
        thread_id,
        "checkpoint",
        {
            "kind": "context_compacted",
            "duration_ms": duration_ms,
            "before_messages": len(history_rows),
            "before_tokens_est": est_tokens,
            "after_tokens_est": after_tokens_est,
            "summary_preview": summary_text[:500],
            "summary": summary_text[:500],
        },
        run_id,
    )
    return True
