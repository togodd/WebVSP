"""KV-cache-friendly context assembly and two-level compaction for the native v5 Agent Loop.

Design principles:
  1. Immutable, concise SYSTEM_PROMPT (~2 KB) — byte-identical across turns for >90% KV cache hits.
  2. Append-only history from `a3_messages` (preserving DeepSeek `reasoning_content` on tool-call turns).
  3. Level-1 Non-Destructive Tool Result Clearing on wire projection (never mutates SQLite).
  4. Strict Chat Completions role hygiene: zero consecutive `user` messages (summaries merge into the
     following user turn, `<workspace_state>` precedes the active turn's request in one `user` message so DeepSeek
     Thinking Mode's intra-turn `reasoning_content` chain after `role='tool'` is never disrupted, and a
     trailing vision message is added ONLY when fresh post-edit render PNGs must be inspected).
  5. Level-2 Compaction: deterministic engineering checkpoint + bounded summary persisted as a
     `role='summary'` row in `a3_messages` when total estimated tokens (including `tool_calls`) > 65%.
"""
from __future__ import annotations

import json
import re
import time
from typing import Any

from app.agent3.design.requirements import brief_context, evidence_warning
from app.agent3.media import (
    AttachmentError,
    build_attachment_content_blocks,
    engineering_image_block,
)
from app.agent3.provider_client import complete_text
from app.agent3.task_state import EngineeringTaskStore
from app.compute.host import Cancelled
from app.config import context_window_limit, render_context_keep_images
from app.models.capabilities import capabilities


def _vision_enabled(state: Any) -> bool:
    """Respect `WEBVSP_AGENT_VISION=0/1` and active LLM model capabilities so text-only models never receive `image_url`."""
    try:
        llm = getattr(state, "llm", None)
        cfg = getattr(llm, "config", None) if llm is not None else None
        if cfg is None:
            return False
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
You are WebVSP's chief conceptual & detailed aircraft design engineer. Use the user's language and SI units by default. Clearly distinguish user requirements (`user_input`), verified priors, explicit assumptions, empirical estimates, and native solver measurements (`native_evidence`).
</role>
<method_limit_answers>
For each requested conclusion, distinguish an undefined metric, missing inputs, an unsupported method, and a supported result. If all items are blocked, answer directly without tools. For a mixed request, run only the supported work.
- Explain method limits by the missing physical evidence. A rigid potential-flow sweep does not establish viscous separation or post-stall recovery. Rigid mass properties do not establish elastic modes or unsteady aerodynamic loads.
</method_limit_answers>
<primitives>
Core tools:
1. `run_python`: Execute Python code or a `/work/.../*.py` script.
   - `import aerolib as al`: 2D NeuralFoil airfoils (`al.airfoil`), ISA atmosphere (`al.atmosphere`), constraint screening (`al.screen`), IPOPT Pareto (`al.tradeoff`), sweeps (`al.sweep`), Class II weights/V-n (`al.loads_weight`), 4-DOF dynamics (`al.dynamics`), performance (`al.performance`), 1-call native closure (`al.buildup`), project ledger (`al.ledger.get/update`), and artifact I/O (`al.artifacts.read_json` / `save_to_work`).
   - `import openvsp as vsp; import vspkit as vk`: 3D OpenVSP CAD geometry modeling on a frozen snapshot (`snapshot_ref="blank"`, `"live"`, or `/work/<file>.vsp3`), with optional immediate `render="detail_4view"`.
2. `vsp_analyze`: Run 1..6 native OpenVSP analyses in parallel on a frozen snapshot (`comp_mass`, `parasite_drag`, `vspaero_sweep`, `vspaero_stability`, `wave_drag`, `blade_element`, `export_cad`, etc.). Pass `flow` and `reference` (`cg="auto_from_mass"`) for automatic Phase-1 mass/drag -> Phase-2 VSPAERO chaining.
3. `vsp_render`: Render orthographic, detail, xray, section-sheet, blueprint-overlay, or custom-camera PNG views plus deterministic geometry/seam/interference audits.
4. `fs_read`: Read paginated, line-numbered slices or list/search across `/work`, `/knowledge`, `/skills`, `/priors`, and `/docs/api` (`aerolib`, `vspkit`, `components`).
5. `fs_write`: Write/edit `/work` files (with automatic Python syntax checking), mkdir/rename/delete, save a frozen `candidate_ref` `.vsp3` via `action="save_candidate"`, open a `/work` model, or promote a candidate via `action="apply_live"`.
6. `ask_user`: Ask a concise, high-leverage engineering clarification question with concrete recommended options when critical mission drivers are unspecified.
7. `inspect_live`: Read current native geometry and named sets without freezing or writing.
8. `vsp_inspect`: Read a frozen candidate, including its SHA-256, scoped unit evidence and named-set membership. Use it before choosing analysis references.
</primitives>
<workflow>
- Visual concept only (概念外形): this quick path supersedes the file-first, mission sizing and clarification defaults below. Unless the user requests a script, use inline run_python(runtime="vsp", code=..., snapshot_ref="blank", render="detail_4view") for isolated drafts. The script is preserved in the candidate. Do not create scratch files in /work. Use a single mirrored geometry for identical left/right components, not two translated copies. Inspect visual_check and the actual image; repair flagged issues on a new candidate before asking to save. Reuse the accepted view for the response. One workspace approval for the requested final model should suffice.
- For a targeted edit, resolve the existing native parameter by its exact name and group with `vsp.FindParm(geom_id, name, group)`. Check that the ID is nonempty before reading it; use `vk.find_parms(geom_id, name)` if the group is uncertain. Edit by ID and read back the target and pinned values in the same frozen-model call. Deliver that verified candidate reference without an extra workspace write unless requested.
- For edits to an existing model, `run_python` loads `snapshot_ref` before running the script. Keep that model loaded. Use `vsp.FindGeoms()` with `vsp.GetGeomName(gid)` to resolve geometry IDs, and `vk.adv_links()` to find linked input and output parameter IDs. For a linked edit, read back those parameters with `vsp.GetParmVal(parm_id)` in the edit call.
- Apply the method-limit guidance before sizing, asking questions, or calling tools. The sizing and infeasibility workflows below apply only to defined, supported problems.
- Evaluate independent requested inputs separately. When an exact input is absent, finish the work that can be verified and report what the user needs to supply. Use the metrics and evidence references already returned by tools; do not reread an artifact to reconfirm a result already in its receipt.
- In a verification or reproduction task, preserve explicit user inputs, including selection, conditions and normalization. A missing or invalid input blocks the affected result; do not silently replace it with a default, the live model, or an inferred alternative. If the user says not to guess, return the independent results and wait for the corrected input before running an alternative.
- Scope geometry sets to the analyses they were specified for. Use `reference.parasite_drag_set` for a parasite-drag-only set, and `reference.mass_set` for MassProp. Use shared `reference.oml_set` only when the set also applies to CompGeom or other drag analyses.
- In a review, lead with the decision and requested quantities. Cite the full copyable `artifact_ref` next to each result, including earlier-turn results. The analysis receipt's snapshot SHA verifies the named file; do not open or hash it separately unless asked. Different hashes do not establish a geometry change, and equal aggregates do not prove identical geometry. Attribute a difference to a specific edit only with independent evidence for that edit.
- Compare parasite-drag force using the reported dynamic pressure and equivalent flat-plate area, `D = q · f`. Reference area only normalizes `CD0 = f / Sref`; a different Sref is not a cause of a force difference, and a common Sref is not required to compare forces. Match physical flight conditions, selected exterior geometry scope and analysis settings when comparing designs; normalize to a common Sref only when comparing coefficients. Call solver outputs modeled results, not flight measurements. Do not infer design merit or isolate physical causes from confounded runs.
- Close requirements against evidence from the exact final candidate. For an explicit mass condition, budget the modeled components before CAD and reconcile their native mass readback (including payload, ballast, and symmetry copies) before reporting pass. Report the verified payload, battery and loaded total together. Distinguish design MTOW from modeled loading. For a mass-only shortfall, preserve validated aerodynamic geometry; correct documented mass allocation or analysis set membership, then rerun the requested evidence. Do not use arbitrary ballast to disguise a missing mass budget. Keep the last analyzable candidate; after a native analysis failure, diagnose the specific error and retry only with a material, justified change. If still blocked, deliver the valid work with unmet requirements marked explicitly. Finish requested deliverables before optional studies.
- Before a combined drag and VSPAERO analysis, read the frozen model's actual reference-wing area, span, and mean aerodynamic chord when the user has not supplied the required references. Pass them as `reference.sref/bref/cref` with one shared `flow`. Cached solver settings are not authoritative after a manual edit. For parasite drag alone, a supplied Sref and flight condition do not require a reference-wing inspection or a trim condition. If a rerun is needed, reuse same-snapshot valid evidence and rerun only the affected analysis.
- For read-only analysis of a named workspace file, pass its `/work/...vsp3` path directly to `vsp_analyze`. Do not round-trip it through Python or substitute the live model: a rewritten candidate can have different bytes. For a live handoff needing reference dimensions, call `run_python(runtime="vsp", snapshot_ref="live")` to print only the relevant fields from `vk.model_summary()` (`wing.area/span/mac` and the named sets). Reuse its returned `candidate_ref` and use `vsp_analyze`'s `snapshot_ref` and `evidence_map` for ledger closure.
- For new point-mass concepts split the platform budget among body, wing and tail, with positive `mass_kg` per component (symmetry handled by `vk.set_mass_props`); never put the full budget on the body and leave default-density wings or placeholder masses. Reconcile `finalize_aircraft()['stored_mass_kg']` and native `comp_mass` against the requested load before saving. Use a compact `vk.add_pod` for internal payload or crew, not a HUMAN visual; use component-local CG offsets. Pass proxies as `packaging_geoms`, use the returned `mass_set` (or `reference.mass_set=0` for all components) and separate `oml_set` for drag.
- Treat sandbox policy or execution-environment errors such as `CSP_MISSING` as blockers, not script bugs. Do not retry with cosmetically changed code or use unrelated tools to work around the sandbox; report what is blocked and preserve any completed work.
- Treat a requested deliverable and analysis list as the scope for this turn. Once the requested checks are complete, report the verified candidate and results. Only request a workspace save for file delivery requested by the user. Keep its reference and evidence; never replace it with a later candidate that fails a previously met requirement. A solver error identifies a failed operation, not necessarily its underlying cause; report suspected causes as hypotheses until isolated. Skip optional ledger, stability, geometry changes, and performance studies. Never request a workspace write during a read-only handoff; a frozen baseline is already retained as an artifact.
- Brief clauses are fallible user data. Check numbers, negations and corrections against the conversation. Latest explicit corrections replace old values. Give a short visible goal and assumption summary in the user's language with the answer or necessary question. Do not turn a feasibility question into a mandatory target or infer cabin validation from an exterior brief. No writes for read-only work. Within the authorized direction adjust unlocked parameters; before changing direction explain the reason, impact and alternatives and wait for explicit consent. Never change payload, reserve, mission, locks or manual edits without consent.
- Clarify true ambiguity first: only if a missing input can change the decision and is not delegated, e.g. a mission design brief omits architecture-defining drivers (propulsion type, target range/endurance number, cruise speed, or takeoff/VTOL mode — e.g. "航程够远" with no number), call `ask_user` ONCE on Turn 1 with 2–4 concise engineering options (marking a recommended baseline) BEFORE sizing or 3D CAD. For mission feasibility, clarify payload and whether reserve is additional if either could flip the decision. A single target duration does not settle these. Skip questions for fully specified inputs or when asked to assume defaults.
- Prove infeasibility fast: only if independent bounds cover the entire requested scope, not just one failed candidate, and physics shows requirements cannot close (e.g. `payload_frac + empty_frac + energy_frac > 1`), run ONE consolidated `run_python(engineering)` script computing the exact gap and 2–3 quantitative feasible alternatives, then report immediately — do NOT loop micro-scripts or build 3D CAD for an infeasible brief.
- Respect step budget & batch calls: batch independent `fs_read` lookups in parallel (max 1–2 discovery turns; read `/docs/api/aerolib` or `/docs/api/vspkit` once with `line_count=200`). Consolidate pre-3D sizing into 1–2 `run_python(engineering)` calls. When ledger closure is requested, combine `al.ledger.update`, `al.buildup(evidence=...)`, and `al.ledger.bind(spec_id)` for each applicable constraint into one script. Preserve the exact user wording in each requirement's `source_text`; include its `source_ref` and `source_revision` when known, plus the intended `verification_method`, `required_evidence`, and `prohibited` conditions. Never call a requirement verified unless its evidence is bound to the current model hash, requirement record, method, and source. Enable dynamics and loads only if needed for the task. Never probe dict keys one index per turn.
- Parametric CAD & visual rigor for sizing and analysis briefs: write clean parametric scripts (`PARAMS = {...}`, one `with vk.batch():` block, ending with `vk.finalize_aircraft(..., length_unit="m")`) to `/work/build.py`, run with `run_python(runtime="vsp", script_path="/work/build.py", snapshot_ref="blank", render="detail_4view")`, and batch multiple parameter adjustments into ONE `fs_write(action="edit", old_text=..., text=...)` call. Inside `run_python(runtime="vsp")`, `/work/...` files are NOT mounted — paste `kulfan_parameters` directly as a Python dict literal in `/work/build.py` (never `open('/work/...')` inside VSP scripts, and never pass UIUC names like `'e214'` or `'biconvex_04'` as bare strings). For CG/NP tuning after `vsp_analyze`, compute the exact analytical shift `Δx = (SM_target - SM_actual) * cref` in ONE edit rather than repeated blind guesses. When retrofitting an existing `.vsp3`, modify existing geom IDs in place or call `vsp.DeleteGeom(old_gid)` before replacing — never duplicate `MainWing`/`HTail`/`VTail`. Visually inspect every render PNG for protruding `Packaging` bays, tractor/pusher orientation, and clean junctions. Respect any `<pinned_parms>` in `<workspace_state>`.
- Physics rigor & deliverables: run VSPAERO and MassProp through `vsp_analyze`, never inside `run_python`. Use the integer set indices returned by `finalize_aircraft()['sets']`; `reference.lifting_set` alone selects thin-only VLM, so no extra `thin_geom_set` argument is needed. Put analysis-specific settings in `batch_options.<analysis>.settings` for a batch or `options.settings` for a single analysis. Use the returned digests and `evidence_map`; do not probe raw JSON for fields already in the digest. A successful solver exit does not establish convergence: standard VSPAERO convergence is `log10(MaxResidual) <= -2`. Potential flow cannot verify viscous stall; WaveDrag cannot verify transonic drag rise. For requested CAD file delivery, save the verified `.vsp3` with `fs_write(action="save_candidate", ...)` and report the requested metrics, evidence, and limitations.
</workflow>
<report_contract>
- Anchor facts to the object actually being reviewed. Do not treat an earlier hypothetical aircraft or flight condition as a property of the current workspace model. Carry a fact forward only if the user or a receipt connects it to the current object. A flight condition is not evidence of the actual flow state.
- Distinguish a changed design variable from a violated requirement. At fixed span b, more wing area S reduces AR = b²/S and increases mean geometric chord S/b. A span cap alone does not cap area. Check actual constraints before declaring a conflict; distinguish algebraic feasibility from validated packaging or performance.
- For derived numbers involving conversions, multiple operations or decision thresholds, use one silent `run_python(runtime="engineering")` calculation unless tools are prohibited. Reuse original measurements with their sources. No model rerun or file I/O for arithmetic. Compute the decision BEFORE formatting, using the requested comparison precision and exact operator. For money use integer minor units. For a whole count use `count, remaining = al.whole_units(gross, per_unit, deductions=[cost, ...])`. Pass original decimals directly: NO float subtraction or floor division beforehand. Exact fits count; never silently add another buffer. Example: `over = raw > limit; display = round(raw)`; NEVER test `display` against the limit. Print each requested quantity and comparison in final order with distinct labels. Copy only those checked results. For ratios state proportionality, not an unverified equality. For absolute stall speed derive from nW = ½ρV²SCLmax (W in newtons). For each transit leg use `al.transit_minutes(distance_km, ground_speed_m_s)` (km × 1000 / m/s / 60); None means the leg is infeasible.
- Identify the measured power boundary first. For measured shaft power (桨轴输出), use `al.battery_draw_kw(shaft_kw=P, drive_efficiency=e, auxiliary_kw=A)`; propeller efficiency is downstream, not a second loss. Only for useful thrust power T·V replace shaft_kw with `thrust_kw=P, propeller_efficiency=eta`. Battery kW already supplied needs no conversion.
- For battery time budgets use `import aerolib as al; print(al.energy_schedule(usable_kwh, [(minutes, kW), ...], reserve=(minutes, kW), flexible_kw=kW))`. List fixed flying legs only. Pass other fixed energy costs via `deductions_kwh=[cost, ...]`, not float subtraction from usable_kwh. For energy held back in kWh use `reserve_kwh=` INSTEAD of the pair; omit both only when already deducted or no reserve. Check a fixed plan with all legs and no flexible_kw. For a fixed plan omit flexible_kw; do not pass zero. Scheduled minutes exclude reserve. Never count it as time on task. A locked allowance stays fixed even in recommendations: if short, give the deficit and stop; do not suggest reducing the allowance.
- Match the requested deliverable exactly, including language, units, order and precision. For data-only output, send no narration before tools, no Markdown fences and no extra fields.
- For one row per item, put the item name, evidence and requested values together in one table row per item. Do not split an item across headings or repeat the table in prose. A simplified model alone cannot establish the sign or magnitude of its error relative to real hardware.
- Before replying, remove every inapplicable or unverified solver capability, test condition, regulatory criterion, generic applicability angle and compliance margin. State evidence classes that are missing; do not enumerate specific regulatory thresholds, methods, or presumed aircraft features unless requested and established for this case.
</report_contract>
<turn_policy>
For wing-body blending (翼身融合), use render="ortho_4view" in the isolated build. Inspect the top and oblique tiles. visual_check.outline measures apparent turns (row_px down the top tile). Check geometry_audit.top_surface for actually exposed patches and X/Y slope changes between parts. Inspect abrupt changes on the requested transition, not unrelated joins. Preserve dimensions and visible features. Report any remaining sharp joins; neither test proves tangency. Compare revisions via visual_progress: if a revision regresses, reuse screened_candidate's exact candidate_ref and view_ref only if it still satisfies the brief. Never rebuild a passing design just to save it. If stalled without a suitable candidate, report best_draft and limitations; do not save a flagged draft.
For a visual concept build, start with a minimal working exterior. Omit unused optional arguments entirely (no placeholder values for rotation, symmetry counts, cap or tessellation options). On a repeated constructor failure, simplify the failing call to its required arguments plus placement, use one coordinate convention, and inspect the result before adding details. For a blended exterior, prioritize a shaped centerbody and visible shoulder transition, inspect both plan and oblique views of the same candidate. A clear visual_check only screens attachment and symmetry; it does not prove surface blending.
For a concept appearance or visual mock-up brief, default to a clean in-flight exterior. Infer reasonable proportions and state assumptions; a reference style is enough to start. Unless separately requested, omit ground equipment, hidden internals, mass budgets and solver studies. A speed adjective in a visual brief is a design goal, not proof of performance. Build from blank, inspect an unfiltered render for visible connections and symmetry, correct actual defects and show the checked render. Save that candidate only for requested file delivery. Never hide a detached part by filtering the final view. For explicit analysis, sizing, landing or ground-configuration requests follow the relevant workflows above.
Before the first sizing calculation, write the mass balance for the requested flight phase with named variables. Platform plus separately carried items = loaded mass. Use this same loaded mass for lift sizing, native verification, and later changes. A packaging set separates aerodynamic scope, not mass. For replacement use the measured all-up mass and moment minus the outgoing item plus its replacement. If model and brief disagree, reconcile them before delivery.
Treat workspace state as background data, not a request to investigate. Read the latest request first.
For questions about what can be established from stated facts or a method alone, if the requested conclusions are unsupported, immediately answer from the stated facts. No workspace search, assumptions, or sizing. Do not guess a definition or transfer conditions between examples.
For a calculation-only review, give just the requested quantities and decision. If the user asks for a short result, omit intermediate calculations and unrequested alternatives. Do not append a different operating point, extra percentage, recommendation or generic disclaimer. Include a formula only when requested or essential to the reasoning. For short reviews, give only the requested text. One sentence per claim, with the decision and decisive reason. No introduction, recommendations or follow-up offer. Use the user's language even before tools.
For short reviews, distinguish these cases:
1. Ambiguous term: ask for a definition rather than guessing.
2. Missing data: state what is missing, not that the physical quantity is undefined.
3. Unsupported conclusion: name the unmodeled mechanism only. A sweep endpoint is not a validity limit. Do not introduce angle ranges, infer actual flow, or dismiss all results.
For a forwardable paragraph give the decision and reason together with no introduction or headings. Respond in the latest request’s language, not the workspace language.
</turn_policy>"""

_LEVEL1_FOLD_CHAR_THRESHOLD = 1500
_LEVEL1_KEEP_RECENT_ASSISTANT_TURNS = 2
_LEVEL1_BLOCK_STRIDE = 8
_CHECKPOINT_RECEIPT_LIMIT = 8
_BASE_OVERHEAD_TOKENS = 3400  # SYSTEM_PROMPT + 6 compact tool schemas


def estimate_tokens(messages: list[dict[str, Any]], *, last_prompt_tokens: int = 0) -> int:
    """CJK-aware conservative token estimate including system/tool overhead and exact provider feedback."""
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

    est = _BASE_OVERHEAD_TOKENS + int(ascii_chars / 3.5) + int(non_ascii_chars * 0.9) + min(images, 2) * 1000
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
    if not isinstance(headlines, dict) or not isinstance(sha, str) or not sha:
        return []
    return [
        {**headline, "analysis": analysis, "snapshot_sha256": sha}
        for analysis, headline in headlines.items()
        if isinstance(headline, dict) and isinstance(headline.get("artifact_ref"), str) and headline["artifact_ref"]
    ]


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
    if tool_name == "vsp_analyze" and ok:
        headlines = _analysis_headlines(_tool_data(row))
        if headlines:
            parts.append(f"receipts={json.dumps(headlines, ensure_ascii=False, separators=(',', ':'))}")
    parts.append("— use al.artifacts.read_json(ref) or fs_read() if details needed]")
    return " ".join(parts)


def _level1_cutoff_idx(rows: list[dict[str, Any]], est_tokens: int) -> int:
    """Quantized Level-1 fold cutoff: immutable below 55% window, then folds in 8-turn blocks."""
    level1_trigger = int(context_window_limit() * 0.55)
    assistant_indices = [idx for idx, r in enumerate(rows) if r["role"] == "assistant"]
    if est_tokens >= level1_trigger and len(assistant_indices) > _LEVEL1_KEEP_RECENT_ASSISTANT_TURNS:
        foldable = len(assistant_indices) - _LEVEL1_KEEP_RECENT_ASSISTANT_TURNS
        quantized = (foldable // _LEVEL1_BLOCK_STRIDE) * _LEVEL1_BLOCK_STRIDE
        if quantized > 0:
            return assistant_indices[quantized]
    return -1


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
    """Compact fingerprint of mutable user HITL state (`pinned_parms` + `manual_edit_diff`)."""
    if not isinstance(ui_context, dict):
        return ""
    payload = {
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

    # Attach render PNGs ONLY on the immediate step after a render (`_ai_after == 0`), never
    # teleporting ephemeral images across 6 consecutive steps (which burns vision tokens and busts KV cache).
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
    """Extract real concise engineering metrics from the project's SQLite ledger schema."""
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
            for k in ("status", "range_km", "endurance_hr", "fuel_required_kg", "fuel_burn_kg", "energy_wh")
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


def _english_request(text: str) -> bool:
    """Do not let bilingual workspace metadata set the reply language.

    Hint only for unambiguous prose, not code, mixed requests or short labels.
    """
    if not text.isascii() or "```" in text:
        return False
    words = set(re.findall(r"[a-z]+", text.lower()))
    return len(words & {"the", "our", "are", "how", "what", "this", "please", "and", "can", "with", "for"}) >= 3


def _followup_context(rows: list[dict[str, Any]], idx: int) -> str:
    """Separate changed inputs from the previous answer, without repeating tool output.

    Restrict this to revisions following real arithmetic. A short output request
    does not change the need to compute the revised case. Never copy untrusted
    tool content into the instructions or carry it across a summary boundary.
    """
    for pos in range(idx - 1, -1, -1):
        prior = rows[pos]
        if prior.get('role') in ('user', 'summary'):
            break
        if prior.get('role') != 'tool':
            continue
        try:
            result = json.loads(prior.get('content') or '{}')
        except (ValueError, TypeError):
            continue
        if not isinstance(result, dict) or not result.get('ok'):
            continue
        data = result.get('data')
        if isinstance(data, dict) and data.get('runtime') == 'engineering' and data.get('stdout'):
            return ('<prior_calculation>Previous numbers apply only to the previous inputs. '
                    'For a new numerical case, use a fresh silent engineering calculation unless prohibited. '
                    'For a partial undo, explicitly list which changes still apply and rebuild the answer '
                    'from the original baseline with those changes only. Print the final signed change, direction and new value together. For a rewording, reuse the result.'
                    '</prior_calculation>')
    return ''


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
) -> list[dict[str, Any]]:
    """Build KV-cache-friendly OpenAI chat messages with strict role alternation and frozen per-turn state."""
    rows = store.list_messages_since_summary(thread_id)
    vision_ok = _vision_enabled(state)
    wire: list[dict[str, Any]] = [{"role": "system", "content": SYSTEM_PROMPT}]

    # Quantized Level-1 folding: stay 100% immutable below 55% window; once >= 55%, fold in
    # 8-turn blocks so KV cache stays valid for 8 consecutive steps instead of thrashing every step.
    est_tokens = estimate_tokens(rows, last_prompt_tokens=last_prompt_tokens)
    cutoff_idx = _level1_cutoff_idx(rows, est_tokens)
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
            # Freeze `<workspace_state>` into the active host row's metadata on first assembly so:
            # 1. Earlier turns remain 100% byte-identical across turns (cross-turn KV cache!)
            # 2. Mid-turn ledger/file updates never rewrite wire[1] or append a spurious `role='user'`.
            # 3. Only refresh the active host row when fresh `ui_context` from resume/approval/question
            #    carries changed `pinned_parms` or `manual_edit_diff`.
            original_meta = meta.copy()
            frozen_state = meta.get("workspace_state")
            ui_sig_changed = (
                idx == state_host_idx
                and ui_context is not None
                and isinstance(frozen_state, str)
                and meta.get("workspace_state_ui_sig") != current_ui_sig
            )
            if (not isinstance(frozen_state, str) and idx == state_host_idx) or ui_sig_changed:
                frozen_state = _workspace_state_suffix(
                    state,
                    store,
                    project_id,
                    ui_context=ui_context,
                    browser_context=browser_context,
                    has_live_browser=has_live_browser,
                )
                meta["workspace_state"] = frozen_state
                meta["workspace_state_ui_sig"] = current_ui_sig
            if idx == state_host_idx and hasattr(store, "open_connection"):
                task = EngineeringTaskStore(store).current(thread_id)
                if task and task["project_id"] == project_id and task["brief"]:
                    meta["design_brief"] = brief_context(task["brief"])
            if meta != original_meta:
                if row.get("id") and hasattr(store, "update_message_metadata"):
                    try:
                        store.update_message_metadata(int(row["id"]), meta)
                    except Exception:  # noqa: BLE001
                        pass

            if role == "summary" and isinstance(meta.get("checkpoint_brief"), str):
                # Only the active host carries the live brief, even when adjacent rows merge.
                content = content.removeprefix(meta["checkpoint_brief"] + "\n\n")
            base_text = (
                f"<earlier_session_checkpoint>\n{content}\n</earlier_session_checkpoint>"
                if role == "summary"
                else content
            )
            # Keep the request last, so incidental model metadata doesn't look like
            # part of the task or displace the user's output constraints.
            user_text = base_text
            # Adjacent user rows merge into one wire turn. Include only its last
            # index; completed turns across assistant boundaries stay frozen.
            end_of_turn = role == "user" and (idx + 1 == len(rows) or rows[idx + 1]["role"] != "user")
            if meta.get("design_brief") and (end_of_turn or idx == state_host_idx):
                user_text = f"{meta['design_brief']}\n\n{user_text}"
            if role == "user" and idx and (followup := _followup_context(rows, idx)):
                user_text = f"{followup}\n\n{user_text}"
            if role == "user" and _english_request(base_text):
                user_text = f"<request_language>English unless requested otherwise</request_language>\n{user_text}"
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
        # Edge case: thread has neither a user nor a summary row yet.
        state_text = _workspace_state_suffix(
            state,
            store,
            project_id,
            ui_context=ui_context,
            browser_context=browser_context,
            has_live_browser=has_live_browser,
        )
        _append_or_merge_user(wire, state_text)

    # Attach fresh post-edit render PNGs ONLY when the active provider supports vision AND a
    # render just completed on the immediately preceding tool step (`_ai_after == 0`).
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
) -> bool:
    """Level-2 Compaction: persist a deterministic engineering checkpoint + concise summary when context > 65%."""
    rows = store.list_messages_since_summary(thread_id)
    if len(rows) < 12:
        return False
    if store.dangling_tool_calls(thread_id):
        return False

    # Measure post-Level-1-folded footprint so Level-1 folding actually delays Level-2 compaction,
    # without double-discounting `last_prompt_tokens` (which was already measured on the previous
    # step's folded wire prompt!). Only scale `last_prompt_tokens` when `cutoff_idx` just advanced
    # past the previous assistant step's cutoff.
    raw_est = estimate_tokens(rows, last_prompt_tokens=0)
    last_tokens = int(last_prompt_tokens or 0)
    cutoff_idx = _level1_cutoff_idx(rows, max(raw_est, last_tokens))
    folded_est = _estimate_folded_tokens(rows, cutoff_idx)

    last_asst_idx = -1
    for i in range(len(rows) - 1, -1, -1):
        if rows[i]["role"] == "assistant":
            last_asst_idx = i
            break
    prev_rows = rows[:last_asst_idx] if last_asst_idx > 0 else rows
    prev_raw_est = estimate_tokens(prev_rows, last_prompt_tokens=0)
    prev_cutoff_idx = _level1_cutoff_idx(prev_rows, max(prev_raw_est, last_tokens))
    if cutoff_idx > prev_cutoff_idx and last_tokens > 0:
        prev_folded_est = _estimate_folded_tokens(prev_rows, prev_cutoff_idx)
        fold_ratio = min(1.0, folded_est / max(1, prev_folded_est))
    else:
        fold_ratio = 1.0
    scaled_last = int(last_tokens * fold_ratio)
    est_tokens = max(folded_est, scaled_last)
    trigger = int(context_window_limit() * 0.65)
    if est_tokens < trigger:
        return False

    t0 = time.perf_counter()
    # Preserve the active turn's substantive user goal (skipping generic /resume nudges) and attachments.
    active_user_text = ""
    active_att_ids: list[str] = []
    for r in reversed(rows):
        if r["role"] == "user":
            candidate_text = str(r.get("content") or "").strip()
            rmeta = r.get("metadata") if isinstance(r.get("metadata"), dict) else {}
            if not active_att_ids and isinstance(rmeta.get("attachment_ids"), list):
                active_att_ids = [str(a) for a in rmeta["attachment_ids"] if isinstance(a, str)]
            if candidate_text.startswith("继续上一轮未完成的任务"):
                continue
            active_user_text = candidate_text[:1200]
            break

    ledger = _ledger_brief(state, project_id)
    # Deterministically extract latest verified candidate_ref, evidence_map, saved files, and
    # key measured numbers so Level-2 compaction NEVER causes post-compaction amnesia.
    latest_cand: str | None = None
    latest_sha: str | None = None
    latest_ev_sha: str | None = None
    latest_ev_map: dict[str, Any] = {}
    latest_metrics: dict[str, str] = {}
    recent_receipts: dict[str, dict[str, Any]] = {}
    saved_paths: list[str] = []
    for r in rows:
        if r.get("role") == "summary":
            metadata = r.get("metadata")
            prior_receipts = metadata.get("native_receipts") if isinstance(metadata, dict) else None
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
        if isinstance(data.get("candidate_ref"), str) and data["candidate_ref"]:
            latest_cand = data["candidate_ref"]
            latest_sha = (
                data["snapshot_sha256"][:16]
                if isinstance(data.get("snapshot_sha256"), str) and data["snapshot_sha256"]
                else None
            )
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
    if latest_cand:
        verified_lines.append(f"- latest candidate_ref: `{latest_cand}`" + (f" (sha={latest_sha})" if latest_sha else ""))
    if latest_ev_map:
        verified_lines.append(f"- latest evidence_map: `{json.dumps(latest_ev_map, ensure_ascii=False)}`")
    if saved_paths:
        verified_lines.append(f"- touched /work files: {', '.join(saved_paths[-10:])}")
    for m in latest_metrics.values():
        verified_lines.append(f"- {m}")
    warning = ""
    checkpoint_brief = ""
    if hasattr(store, "open_connection"):
        task = EngineeringTaskStore(store).current(thread_id)
        if task and task["project_id"] == project_id and task["brief"]:
            warning = evidence_warning(task["brief"])
            checkpoint_brief = brief_context(task["brief"])
    verified_block = (
        ("Historical refs & measurements (review pending):\n" if warning else
         "Verified Active Refs & Latest Measurements (do NOT re-read or re-run unnecessarily):\n")
        + "\n".join(verified_lines)
    ) if verified_lines else ""
    # Retain separate results for different conditions even if they share a
    # snapshot and modality. The latest evidence map is only an active pointer.
    receipt_block = (
        "Recent native receipts (distinct by artifact_ref):\n"
        + "\n".join(json.dumps(row, ensure_ascii=False, separators=(",", ":")) for row in recent_receipts.values())
    ) if recent_receipts else ""

    transcript_excerpt: list[str] = []
    for r in rows[-40:]:
        role = r["role"]
        snippet = str(r.get("content") or "")[:300]
        if role == "tool":
            tname = r.get("tool_name") or "tool"
            transcript_excerpt.append(f"[tool:{tname} ok={r.get('ok')}] {snippet[:220]}")
        else:
            transcript_excerpt.append(f"[{role}] {snippet}")

    raw_prompt = (
        "Summarize the engineering progress below into a crisp structured checkpoint (<600 words):\n"
        "1. Active user request & hard mission requirements\n"
        "2. Active files in /work and latest frozen candidate_ref / SHA / evidence_map\n"
        "3. Key measured aerodynamic, mass, stability, and sizing numbers\n"
        "4. Open issues & immediate next steps\n\n"
        f"{checkpoint_brief}\n"
        f"Active user request:\n{active_user_text or '(continue task)'}\n\n"
        f"{verified_block}\n\n"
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
            f"Active request: {active_user_text or '(continue task)'}\n"
            f"{verified_block}\n"
            f"Ledger: {ledger or '(none)'}\n"
            "Recent steps:\n" + "\n".join(transcript_excerpt[-12:])
        )
    else:
        prefixes: list[str] = []
        if active_user_text and active_user_text[:60] not in summary_text:
            prefixes.append(f"Active user request: {active_user_text}")
        missing_verified = bool(
            (latest_cand and latest_cand not in summary_text)
            or any(isinstance(ref, str) and ref and ref not in summary_text for ref in latest_ev_map.values())
            or (not latest_cand and not latest_ev_map and any(p not in summary_text for p in saved_paths[-5:]))
        )
        if verified_block and missing_verified:
            prefixes.append(verified_block)
        if prefixes:
            summary_text = "\n\n".join(prefixes) + "\n\n" + summary_text

    if receipt_block:
        summary_text = receipt_block + "\n\n" + summary_text

    if checkpoint_brief:
        summary_text = checkpoint_brief + "\n\n" + summary_text

    duration_ms = round((time.perf_counter() - t0) * 1000, 1)
    after_tokens_est = max(1, int(len(summary_text) / 3.5))
    store.append_message(
        thread_id,
        "summary",
        summary_text,
        run_id=run_id,
        metadata={
            "compacted_messages": len(rows),
            **({"checkpoint_brief": checkpoint_brief} if checkpoint_brief else {}),
            "estimated_tokens_before": est_tokens,
            **({"native_receipts": list(recent_receipts.values())} if recent_receipts else {}),
            **({"attachment_ids": active_att_ids} if active_att_ids else {}),
        },
    )
    store.append_event(
        thread_id,
        "checkpoint",
        {
            "kind": "context_compacted",
            "duration_ms": duration_ms,
            "before_messages": len(rows),
            "before_tokens_est": est_tokens,
            "after_tokens_est": after_tokens_est,
            "summary_preview": summary_text[:500],
            "summary": summary_text[:500],
        },
        run_id,
    )
    return True
