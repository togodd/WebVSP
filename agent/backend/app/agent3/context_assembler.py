"""KV-cache-friendly context assembly and two-level compaction for the native v5 Agent Loop.

Design principles:
  1. Immutable, concise SYSTEM_PROMPT (~2 KB) — byte-identical across turns for >90% KV cache hits.
  2. Append-only history from `a3_messages` (preserving DeepSeek `reasoning_content` on tool-call turns).
  3. Level-1 Non-Destructive Tool Result Clearing on wire projection (never mutates SQLite).
  4. Strict Chat Completions role hygiene: zero consecutive `user` messages (summaries merge into the
     following user turn, `<workspace_state>` attaches to the active turn's `user` message so DeepSeek
     Thinking Mode's intra-turn `reasoning_content` chain after `role='tool'` is never disrupted, and a
     trailing vision message is added ONLY when fresh post-edit render PNGs must be inspected).
  5. Level-2 Compaction: deterministic engineering checkpoint + bounded summary persisted as a
     `role='summary'` row in `a3_messages` when total estimated tokens (including `tool_calls`) > 65%.
"""
from __future__ import annotations

import json
from typing import Any

from app.agent3.media import build_attachment_content_blocks, engineering_image_block
from app.agent3.provider_client import complete_text
from app.compute.host import Cancelled
from app.config import context_window_limit, render_context_keep_images


def _to_openai_block(block: dict[str, Any]) -> dict[str, Any]:
    """Convert internal `{"type": "image", "base64", "mime_type"}` blocks into OpenAI `image_url` wire format."""
    if block.get("type") == "image" and isinstance(block.get("base64"), str):
        mime = str(block.get("mime_type") or "image/png")
        return {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{block['base64']}"}}
    return block


SYSTEM_PROMPT = """<role>
You are WebVSP's conceptual & detailed aircraft design engineer. Use the user's language and SI units by default. Clearly distinguish user requirements, assumptions, empirical estimates, and native solver measurements.
</role>
<primitives>
You have 6 orthogonal tools:
1. `run_python`: Execute Python code or a `/work/.../*.py` script.
   - `import aerolib as aero`: 2D NeuralFoil airfoils (`aero.airfoil`), ISA atmosphere (`aero.atmosphere`), constraint screening (`aero.screen`), IPOPT Pareto (`aero.tradeoff`), sweeps (`aero.sweep`), Class II weights/V-n (`aero.loads_weight`), 4-DOF dynamics (`aero.dynamics`), performance (`aero.performance`), native buildup (`aero.buildup`), project ledger (`aero.ledger.get/update`), and reading saved evidence JSON (`aero.artifacts.read_json(ref)`).
   - `import openvsp as vsp; import vspkit as vk`: 3D OpenVSP CAD geometry modeling on a frozen snapshot (`snapshot_ref="blank"`, `"live"`, or an existing `candidate_ref`), with optional immediate `render="detail_4view"`.
2. `vsp_analyze`: Run 1..6 native OpenVSP analyses in parallel on a frozen snapshot (`comp_mass`, `parasite_drag`, `vspaero_sweep`, `vspaero_stability`, `wave_drag`, `blade_element`, `export_cad`, etc.). Pass `flow` and `reference` (`cg="auto_from_mass"`) for automatic Phase-1 mass/drag -> Phase-2 VSPAERO chaining.
3. `vsp_render`: Render orthographic, detail, xray, section-sheet, blueprint-overlay, or custom-camera PNG views plus deterministic geometry/seam/interference audits.
4. `fs_read`: Read paginated, line-numbered slices or list directories across `/work` (project files), `/skills` (domain skills & references), `/priors` (verified aerospace prior cards), and `/docs/api` (`aerolib` & `vspkit` live API reference).
5. `fs_write`: Write/edit `/work` files (with automatic Python syntax checking), create folders, delete files, save a frozen `candidate_ref` `.vsp3` via `action="save_candidate"`, open a `/work` model, or promote a candidate via `action="apply_live"`.
6. `ask_user`: Ask a concise engineering clarification question only when genuinely needed.
</primitives>
<workflow>
- Discover on demand: inspect `/docs/api/aerolib`, `/docs/api/vspkit`, `/skills`, or `/priors` via `fs_read` once whenever you need exact signatures or domain methodology — never guess API names or repeat identical calls.
- Consolidate engineering scripts: combine ISA atmosphere (`al.atmosphere`), airfoil screening (`al.airfoil`), and Pareto sizing (`al.tradeoff` / `al.screen`) into 1–2 concise `run_python(runtime="engineering")` calls, then move promptly to 3D CAD modeling.
- Parametric CAD discipline: for from-scratch models, write a clean parametric script (top-level `PARAMS = {...}`, one `with vk.batch():` block, ending with `vk.finalize_aircraft(..., length_unit="m")`) to `/work/build.py` via `fs_write`, run it with `run_python(runtime="vsp", script_path="/work/build.py", snapshot_ref="blank", render="detail_4view")`, and iterate by editing specific lines with `fs_write(action="edit", ...)` rather than resending the full script.
- Visual & physics rigor: visually inspect renders before high-cost aerodynamic sweeps; never run VSPAERO or MassProp inside `run_python` (use `vsp_analyze`); potential flow cannot verify viscous stall; WaveDrag cannot verify transonic drag rise; standard VSPAERO convergence is `log10(MaxResidual) <= -2`.
- Deliverables: before concluding a modeling task, save the verified `.vsp3` deliverable with `fs_write(action="save_candidate", candidate_ref=..., path="/work/...")` and report measured values, file paths, residuals, and any unverified assumptions.
</workflow>"""

_LEVEL1_FOLD_CHAR_THRESHOLD = 1500
_LEVEL1_KEEP_RECENT_ASSISTANT_TURNS = 2


def estimate_tokens(messages: list[dict[str, Any]]) -> int:
    """Fast conservative token estimate (~3.5 chars/token + 1,000 tokens per image block)."""
    chars = 0
    images = 0
    for msg in messages:
        content = msg.get("content")
        if isinstance(content, str):
            chars += len(content)
        elif isinstance(content, list):
            for block in content:
                if isinstance(block, dict):
                    if block.get("type") == "image_url":
                        images += 1
                    else:
                        chars += len(str(block.get("text") or ""))
        if msg.get("reasoning_content"):
            chars += len(str(msg["reasoning_content"]))
        if msg.get("tool_calls"):
            chars += len(json.dumps(msg["tool_calls"], ensure_ascii=False))
    return int(chars / 3.5) + images * 1000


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
    parts.append("— use aero.artifacts.read_json(ref) or fs_read() if details needed]")
    return " ".join(parts)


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
        and _ai_after(e[0]) <= 5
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
    try:
        from app.agent3.ledger.repo import SQLiteLedgerRepo

        ledger = SQLiteLedgerRepo(state.database).read(project_id)
    except Exception:  # noqa: BLE001
        return ""
    if not isinstance(ledger, dict) or not ledger.get("version"):
        return ""
    summary: dict[str, Any] = {"version": ledger.get("version")}
    if ledger.get("requirements"):
        summary["requirements"] = ledger["requirements"]
    if ledger.get("design_point"):
        summary["design_point"] = ledger["design_point"]
    if isinstance(ledger.get("buildup"), dict):
        b = ledger["buildup"]
        summary["buildup"] = {
            k: b[k]
            for k in ("snapshot_ref", "mtow_kg", "cd0", "cl_cruise", "ld_cruise", "static_margin", "recommendation_blocked")
            if k in b
        }
    return json.dumps(summary, ensure_ascii=False)[:1400]


def _workspace_state_suffix(
    state: Any,
    store: Any,
    project_id: str,
    *,
    ui_context: dict[str, Any] | None = None,
    browser_context: dict[str, Any] | None = None,
    has_live_browser: bool = False,
) -> str:
    """Build `<workspace_state>` block attached to the active turn's user message."""
    sections: list[str] = []
    if skills := _skills_index(store, project_id):
        sections.append(skills)
    if memory := _memory_index(store, project_id):
        sections.append(memory)
    if ledger := _ledger_brief(state, project_id):
        sections.append(f"<ledger_brief>\n{ledger}\n</ledger_brief>")

    # Always preserve user-pinned parameters, manual viewport edits, and installed components.
    if isinstance(ui_context, dict):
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
            if k not in {"pinned_parms", "manual_edit_diff", "installed_components"} and v not in (None, [], {})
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


def assemble_messages(
    state: Any,
    store: Any,
    thread_id: str,
    project_id: str,
    *,
    ui_context: dict[str, Any] | None = None,
    browser_context: dict[str, Any] | None = None,
    has_live_browser: bool = False,
) -> list[dict[str, Any]]:
    """Build KV-cache-friendly OpenAI chat messages with strict role alternation hygiene."""
    rows = store.list_messages_since_summary(thread_id)
    wire: list[dict[str, Any]] = [{"role": "system", "content": SYSTEM_PROMPT}]

    # Preserve KV-cache prefix immutability while comfortably below context pressure.
    # Only activate Level-1 folding of old large tool outputs once context exceeds 55% of window.
    est_tokens = estimate_tokens(rows)
    level1_trigger = int(context_window_limit() * 0.55)
    assistant_indices = [idx for idx, r in enumerate(rows) if r["role"] == "assistant"]
    cutoff_idx = (
        assistant_indices[-_LEVEL1_KEEP_RECENT_ASSISTANT_TURNS]
        if est_tokens >= level1_trigger and len(assistant_indices) > _LEVEL1_KEEP_RECENT_ASSISTANT_TURNS
        else -1
    )

    last_user_wire_idx = -1
    for idx, row in enumerate(rows):
        role = row["role"]
        content = row.get("content") or ""
        meta = row.get("metadata") if isinstance(row.get("metadata"), dict) else {}

        if role == "summary":
            _append_or_merge_user(
                wire,
                f"<earlier_session_checkpoint>\n{content}\n</earlier_session_checkpoint>",
            )
            last_user_wire_idx = len(wire) - 1
        elif role == "user":
            att_ids = meta.get("attachment_ids") if isinstance(meta.get("attachment_ids"), list) else []
            if att_ids:
                blocks = [_to_openai_block(b) for b in build_attachment_content_blocks(store, thread_id, att_ids)]
                if blocks:
                    _append_or_merge_user(wire, [{"type": "text", "text": content}, *blocks])
                    last_user_wire_idx = len(wire) - 1
                    continue
            _append_or_merge_user(wire, content)
            last_user_wire_idx = len(wire) - 1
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

    # Attach `<workspace_state>` directly into the active turn's `user` message:
    # - Zero consecutive `user` messages (accepted by strict OpenAI/DeepSeek/Anthropic/Ollama templates)
    # - Visible on EVERY model step of a multi-step turn (preserves pinned_parms & manual_model_edits)
    # - Never appends a spurious `user` turn after `tool` (preserves DeepSeek Thinking Mode continuity)
    # - Earlier turns before `last_user_wire_idx` remain 100% immutable for KV cache reuse.
    state_text = _workspace_state_suffix(
        state,
        store,
        project_id,
        ui_context=ui_context,
        browser_context=browser_context,
        has_live_browser=has_live_browser,
    )
    if last_user_wire_idx >= 0:
        target = wire[last_user_wire_idx]
        existing = target["content"]
        if isinstance(existing, str):
            target["content"] = f"{existing}\n\n{state_text}" if existing else state_text
        elif isinstance(existing, list):
            target["content"] = [*existing, {"type": "text", "text": state_text}]
    else:
        wire.append({"role": "user", "content": state_text})

    # Attach fresh post-edit render PNGs (up to render_context_keep_images(), default 2) only when present.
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
) -> bool:
    """Level-2 Compaction: persist a deterministic engineering checkpoint + concise summary when context > 65%."""
    rows = store.list_messages_since_summary(thread_id)
    if len(rows) < 12:
        return False
    if store.dangling_tool_calls(thread_id):
        return False

    est_tokens = estimate_tokens(rows)
    trigger = int(context_window_limit() * 0.65)
    if est_tokens < trigger:
        return False

    ledger = _ledger_brief(state, project_id)
    transcript_excerpt: list[str] = []
    for r in rows[-40:]:
        role = r["role"]
        snippet = str(r.get("content") or "")[:300]
        if role == "tool":
            tname = r.get("tool_name") or "tool"
            transcript_excerpt.append(f"[tool:{tname} ok={r.get('ok')}] {snippet[:180]}")
        else:
            transcript_excerpt.append(f"[{role}] {snippet}")

    raw_prompt = (
        "Summarize the engineering progress below into a crisp structured checkpoint (<600 words):\n"
        "1. Mission requirements & constraints\n"
        "2. Active files in /work and latest frozen candidate_ref / SHA\n"
        "3. Key measured aerodynamic, mass, stability, and sizing numbers\n"
        "4. Open issues & immediate next steps\n\n"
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
            max_tokens=1000,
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
            f"Ledger: {ledger or '(none)'}\n"
            "Recent steps:\n" + "\n".join(transcript_excerpt[-12:])
        )

    after_tokens_est = max(1, int(len(summary_text) / 3.5))
    store.append_message(
        thread_id,
        "summary",
        summary_text,
        run_id=run_id,
        metadata={"compacted_messages": len(rows), "estimated_tokens_before": est_tokens},
    )
    store.append_event(
        thread_id,
        "checkpoint",
        {
            "kind": "context_compacted",
            "before_messages": len(rows),
            "before_tokens_est": est_tokens,
            "after_tokens_est": after_tokens_est,
            "summary_preview": summary_text[:500],
            "summary": summary_text[:500],
        },
        run_id,
    )
    return True
