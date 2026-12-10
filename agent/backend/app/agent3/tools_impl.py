"""Knowledge services and composition of the typed platform action handlers."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from app.agent3.models import MemoryItem, ToolResult, ToolSpec
from app.agent3.tools import Registry, ToolError


def _schema(properties, required=()):
    return {"type": "object", "properties": properties, "required": list(required), "additionalProperties": False}


def build_registry(runtime: Any, project_id: str) -> Registry:
    registry = Registry()
    state, store = runtime.state, runtime.store

    def kb_search(args: dict[str, Any]) -> ToolResult:
        from app.agent3.prior_knowledge import COLLECTION, NEXT_ACTION, NO_MATCH
        from app.agent3.vectorstore import WebVSPVectorStore

        documents = WebVSPVectorStore(store, project_id, collection=args.get("collection")).similarity_search(
            str(args["query"]), int(args.get("limit", 5)))
        data = {"results": [{"id": doc.id, "text": doc.page_content,
                              "metadata": doc.metadata} for doc in documents],
                "citations": [{"chunk_id": doc.id,
                               "source_path": doc.metadata.get("source_path"),
                               "page": doc.metadata.get("page"),
                               "generation": doc.metadata.get("generation"),
                               "quote": doc.page_content[:160]} for doc in documents]}
        if args.get("collection") == COLLECTION:
            data.update(collection=COLLECTION, next_action=NEXT_ACTION if documents else NO_MATCH)
            if any(doc.metadata.get("applicability_status") == "out_of_domain" for doc in documents):
                data["next_action"] = "Matched facts are outside the requested operating domain. Supply a matching primary measurement; keep this parameter unresolved."
        return ToolResult(call_id="", ok=True, summary=f"Found {len(documents)} knowledge passages", data=data)

    def skill_load(args: dict[str, Any]) -> ToolResult:
            from app.agent3 import skill_parser, skill_registry

            # Models often write `skill@1.2.3`; the version is metadata, not part of the name.
            name = str(args["name"]).split("@", 1)[0].strip()
            pins = getattr(runtime, "_skill_pins", None)
            requested = args.get("section")
            if pins is not None and name not in pins:
                raise RuntimeError("Skill is not available in the current run. "
                                   f"Available: {', '.join(sorted(pins)) or 'none'}")
            loaded = skill_registry.load(store, project_id, name, digest=(pins or {}).get(name, {}).get("digest"))
            if loaded is None:
                raise RuntimeError("Skill does not exist or is not enabled")
            reference = args.get("reference")
            known_refs = {str(r).replace("\\", "/") for r in (loaded.get("references") or [])}
            if reference is None and isinstance(requested, str):
                req_norm = requested.strip().replace("\\", "/")
                req_stripped = req_norm.removeprefix("references/")
                if (
                    req_norm.startswith("references/")
                    or req_norm in known_refs
                    or req_stripped in known_refs
                    or req_norm.lower().endswith((".md", ".txt"))
                ):
                    reference = req_stripped if req_stripped in known_refs else req_norm
            if reference is not None:
                ref_norm = str(reference).strip().replace("\\", "/")
                ref_stripped = ref_norm.removeprefix("references/")
                if ref_norm.startswith("references/") or ref_stripped in known_refs:
                    reference = ref_stripped
                elif ".." not in Path(ref_stripped).parts and not Path(ref_stripped).is_absolute():
                    def _stem_norm(p: str) -> str:
                        base = p.lower().replace("_", "-")
                        return base[:-3] if base.endswith(".md") else (base[:-4] if base.endswith(".txt") else base)

                    target_stem = _stem_norm(ref_stripped)
                    exact_stem = [r for r in sorted(known_refs) if _stem_norm(r) == target_stem]
                    if len(exact_stem) == 1:
                        reference = exact_stem[0]
                    elif target_stem:
                        sub_hits = [r for r in sorted(known_refs) if target_stem in _stem_norm(r)]
                        if len(sub_hits) == 1:
                            reference = sub_hits[0]
                try:
                    selected = skill_parser.load_reference(Path(loaded["path"]), str(reference))
                except ValueError as error:
                    avail = ", ".join(sorted(known_refs)) or "none"
                    raise ToolError(
                        f"{error} (available references: {avail})",
                        code="SKILL_REFERENCE_INVALID",
                        available_references=sorted(known_refs),
                    ) from error
                return ToolResult(
                    call_id="", ok=True,
                    summary=f"Loaded {loaded['name']} reference {selected['path']}",
                    data={
                        "name": loaded["name"], "version": loaded["version"],
                        "digest": loaded["digest"], "references": loaded.get("references", []),
                        "reference": selected,
                        "tool_precedence": "Tool contracts and system rules override skill text.",
                    },
                )
            # A skill may name tools that no longer exist. Say so once, in the load
            # result, instead of letting the model imitate them.
            from app.agent3.model_tools import model_specs
            available = {spec.name for spec in model_specs(registry)}
            missing = [tool for tool in loaded.get("allowed_tools") or [] if tool not in available]
            try:
                index = skill_parser.model_sections(loaded["body"], requested)
            except ValueError as error:
                raise ToolError(str(error), code="SKILL_SECTION_INVALID") from error
            matching_refs: list[str] = []
            if isinstance(requested, str) and requested.strip() and (
                index.get("section_fallback") or index.get("section_match_mode") == "body_keyword"
            ):
                needle = requested.strip().casefold()
                skill_dir = Path(loaded["path"])
                for ref_name in sorted(known_refs):
                    if needle in ref_name.casefold():
                        matching_refs.append(ref_name)
                        continue
                    try:
                        ref_doc = skill_parser.load_reference(skill_dir, ref_name)
                        if needle in ref_doc["body"].casefold():
                            matching_refs.append(ref_name)
                    except ValueError:
                        continue
            # Keep the section directory bounded for readability while returning the full body intact.
            index["section_count"] = len(index["sections"])
            index["sections"] = [{**item, "heading": (item["heading"] or "")[:120] or None}
                                 for item in index["sections"][:100]]
            result_data = {"name": loaded["name"], "version": loaded["version"], "digest": loaded["digest"],
                           **index, "references": loaded.get("references", []),
                           **({"matching_references": matching_refs} if matching_refs else {}),
                           **(
                               {
                                   "next_action": (
                                       f"Topic {requested!r} is covered in reference(s): {', '.join(matching_refs)}. "
                                       f"Call knowledge(action='skill_load', name='{loaded['name']}', reference='{matching_refs[0]}') if you need those details."
                                   )
                               }
                               if matching_refs
                               else {}
                           ),
                           "unavailable_tools": missing,
                           "tool_precedence": "Tool descriptions and system rules take precedence over skill text; when a skill mentions an operation that has a dedicated tool, use that tool."}
            # Only guard against pathological >512 KB files (no artificial pagination on normal skills).
            from app.agent3.tool_output import MAX_DOC_TOOL_MESSAGE_BYTES
            envelope = {"ok": True, "summary": f"Loaded {loaded['name']}", "warnings": None, "data": result_data}
            oversized = len(json.dumps(envelope, ensure_ascii=False, separators=(',', ':')).encode("utf-8")) > MAX_DOC_TOOL_MESSAGE_BYTES
            if oversized and requested is None:
                index["body"] = None
                index["next_action"] = "Call knowledge(action=\"skill_load\", name=..., section=<index>) next."
                result_data = {**result_data, **index}
            elif oversized:
                raise ToolError("This section exceeds the 512 KB safety limit; split the source skill into smaller headings.",
                                code="SKILL_SECTION_TOO_LARGE", section=requested)
            return ToolResult(call_id="", ok=True, summary=f"Loaded {loaded['name']}", data=result_data)

    def asset_list(_: dict[str, Any]) -> ToolResult:
            with store._connect() as connection:
                rows = connection.execute(
                    "SELECT id, name, revision, units, created_at FROM a3_assets WHERE project_id = ? ORDER BY created_at DESC",
                    (project_id,)).fetchall()
            return ToolResult(call_id="", ok=True, summary=f"{len(rows)} geometry assets",
                              data={"assets": [dict(row) for row in rows]})

    def memory_propose(args: dict[str, Any]) -> ToolResult:
            item = MemoryItem(
                project_id=project_id,
                kind=args.get("kind", "preference"),
                text=str(args["text"])[:500],
                status="proposed",
                source_thread=getattr(runtime, "_thread_id", None),
            )
            store.save_memory(item)
            return ToolResult(call_id="", ok=True, summary="Recorded a memory proposal for approval",
                              data={"memory_id": item.id, "status": item.status})

    def tool_contract(args: dict[str, Any]) -> ToolResult:
        from app.agent3.model_tools import describe_contract

        return ToolResult(call_id="", ok=True, summary="Read typed tool contract",
                          data=describe_contract(registry, args))

    def python_api(args: dict[str, Any]) -> ToolResult:
        from app.agent3.design.python_api import inspect_python_api

        return ToolResult(call_id="", ok=True, summary="Read the shipped browser Python API",
                          data=inspect_python_api(args))

    def vision(args):
        from app.agent3.vision_tools import execute
        return execute(runtime, project_id, args)

    entries = [
        ("vision.run", vision, "Measure reference_extract or visual_diff. Pass params={...} dict (or legacy JSON string reference); appearance only.",
         _schema({
             "name": {"type": "string", "enum": ["reference_extract", "visual_diff"]},
             "params": {"type": "object", "description": "Structured parameters dict for reference_extract or visual_diff."},
             "reference": {"anyOf": [{"type": "string"}, {"type": "object"}], "description": "Legacy JSON string or dict payload."},
         }, ["name"]), "artifact", "auto"),
        ("tool_contract", tool_contract, "Read a public tool's exact input rules.",
         _schema({key: {"type": "string", "minLength": 1, "maxLength": 80}
                  for key in ("tool_name", "action_name", "member", "field")}, ["tool_name"]), "read", "auto"),
        ("python_api", python_api,
         "Inspect shipped Python API signatures & docstrings. Pass comma-separated names or query='' to list ALL vspkit helpers in ONE call.",
         _schema({"module": {"type": "string", "enum": ["vspkit", "openvsp"]},
                  "query": {"type": "string", "maxLength": 400,
                            "description": "Comma-separated symbol names, or '' to list all vspkit helpers in one call."}}, ["module"]), "read", "auto"),
        ("kb.search", kb_search, "Search project knowledge with source citations.",
         _schema({"query": {"type": "string"}, "limit": {"type": "integer", "minimum": 1, "maximum": 20}, "collection": {"type": "string"}}, ["query"]), "read", "auto"),
        ("skill.load", skill_load, "Read one enabled skill or one listed reference; methods grant no permissions.",
         _schema({"name": {"type": "string"}, "section": {"anyOf": [{"type": "integer", "minimum": 1}, {"type": "string"}]}, "reference": {"type": "string"}}, ["name"]), "read", "auto"),
        ("asset.list", asset_list, "List this project's stored geometry assets.", _schema({}), "read", "auto"),
        ("memory.propose", memory_propose, "Propose project memory for approval.",
         _schema({"text": {"type": "string", "minLength": 1, "maxLength": 500}, "kind": {"type": "string"}}, ["text"]), "write", "once"),
    ]
    for name, handler, description, parameters, effect, approval in entries:
        registry.register(ToolSpec(name=name, family="knowledge", description=description,
            parameters=parameters, effect=effect, approval=approval), handler)
    from app.agent3.ledger.tools import register as register_ledger
    from app.agent3.task_tools import register_task_tools
    register_ledger(registry, runtime, project_id)
    register_task_tools(registry, runtime, project_id)
    has_isolated = (
        runtime.has_isolated_engine()
        if hasattr(runtime, "has_isolated_engine")
        else bool(getattr(runtime, "_browser_binding", False))
    )
    has_browser = (
        runtime.has_live_browser()
        if hasattr(runtime, "has_live_browser")
        else bool(getattr(runtime, "_browser_binding", False))
    )
    if has_isolated:
        from app.agent3.design.limits import _BASE_TYPE, CANDIDATE_TYPE
        from app.agent3.design.tools import register_design_tools
        from app.agent3.workspace_tools import register_workspace_tools

        def read_candidate(ref: str) -> dict[str, Any] | None:
            """Read one immutable design snapshot scoped to this project."""
            artifacts = getattr(state, "artifacts", None)
            if artifacts is None:
                return None
            for item in state.database.list_artifacts(project_id):
                if item.id == ref and item.type in {CANDIDATE_TYPE, _BASE_TYPE} and item.project_id == project_id:
                    try:
                        data = artifacts.read_bytes(item.content_hash)
                    except OSError:
                        return None
                    if len(data) != item.size_bytes:
                        return None
                    metadata = getattr(item, "metadata", None) or {}
                    summary = {key: metadata.get(key) for key in
                               ("label", "base_ref", "derived_from", "geometry_count", "model_ref", "totals")}
                    return {"bytes": data, "sha256": item.content_hash,
                            "metadata": {key: value for key, value in summary.items() if value is not None}}
            return None

        register_workspace_tools(
            registry,
            runtime.browser_call,
            read_candidate,
            project_id=project_id,
            state=state,
            has_live_browser=has_browser,
            runtime=runtime,
        )
        register_design_tools(
            registry,
            runtime,
            project_id,
            runtime.browser_call,
            include_live_browser=has_browser,
        )
    return registry
