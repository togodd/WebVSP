"""Knowledge services and composition of the typed platform action handlers."""
from __future__ import annotations
import hashlib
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
        from app.agent3.vectorstore import WebVSPVectorStore
        from app.agent3.prior_knowledge import COLLECTION, NEXT_ACTION, NO_MATCH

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
            from app.agent3 import skills

            # Models often write `skill@1.2.3`; the version is metadata, not part of the name.
            name = str(args["name"]).split("@", 1)[0].strip()
            pins = getattr(runtime, "_skill_pins", None)
            requested = args.get("section")
            if pins is not None and name not in pins:
                raise RuntimeError("Skill is not available in the current run. "
                                   f"Available: {', '.join(sorted(pins)) or 'none'}")
            loaded = skills.load(store, project_id, name, digest=(pins or {}).get(name, {}).get("digest"))
            if loaded is None:
                raise RuntimeError("Skill does not exist or is not enabled")
            reference = args.get("reference")
            if reference is not None:
                try:
                    selected = skills.load_reference(Path(loaded["path"]), str(reference))
                except ValueError as error:
                    raise ToolError(str(error), code="SKILL_REFERENCE_INVALID") from error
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
                index = skills.model_sections(loaded["body"], requested)
            except ValueError as error:
                raise ToolError(str(error), code="SKILL_SECTION_INVALID") from error
            # Keep the directory bounded independently of how a package was authored.
            index["section_count"] = len(index["sections"])
            index["sections"] = [{**item, "heading": (item["heading"] or "")[:120] or None}
                                 for item in index["sections"][:30]]
            # An opaque truncated prefix hides the directory and may leave an unsafe
            # partial example. Make large bodies explicitly navigable instead.
            result_data = {"name": loaded["name"], "version": loaded["version"], "digest": loaded["digest"],
                           **index, "references": loaded.get("references", []),
                           "unavailable_tools": missing,
                           "tool_precedence": "Tool descriptions and system rules take precedence over skill text; when a skill mentions an operation that has a dedicated tool, use that tool."}
            # The catalogue must fit the model-visible ToolMessage budget. If the
            # full body would force the projection to truncate the section index,
            # return the index alone and let the model request one section.
            from app.agent3.tool_output import MAX_DOC_TOOL_MESSAGE_BYTES
            envelope = {"ok": True, "summary": f"Loaded {loaded['name']}", "warnings": None, "data": result_data}
            oversized = len(json.dumps(envelope, ensure_ascii=False, separators=(',', ':')).encode("utf-8")) > MAX_DOC_TOOL_MESSAGE_BYTES
            if oversized and requested is None:
                index["body"] = None
                index["next_action"] = "Call knowledge(action=\"skill_load\", name=..., section=<index>) next."
                result_data = {**result_data, **index}
            elif oversized:
                raise ToolError("This section is too large for one model observation; split the source skill into smaller headings.",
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
            item = MemoryItem(project_id=project_id, kind=args.get("kind", "preference"),
                              text=str(args["text"])[:500], status="proposed")
            store.save_memory(item)
            return ToolResult(call_id="", ok=True, summary="Recorded a memory proposal for approval",
                              data={"memory_id": item.id, "status": item.status})

    def tool_contract(args: dict[str, Any]) -> ToolResult:
        from app.agent3.model_tools import describe_contract

        return ToolResult(call_id="", ok=True, summary="Read typed tool contract",
                          data=describe_contract(registry, args))

    def pack_catalog(_):
        from app.engineering.pack_loader import load_registry
        packs = load_registry()
        return ToolResult(call_id='', ok=True, summary='Declared trait catalog',
                          data={'traits': packs.catalog(), 'blueprints': list(packs.blueprints),
                                'blueprint_summaries': packs.blueprint_catalog()})

    def _pack_detail_artifact(packs, composed):
        """Persist complete guidance/rules so an oversized receipt stays readable."""
        database, artifacts = getattr(state, 'database', None), getattr(state, 'artifacts', None)
        if database is None or artifacts is None:
            return {}
        trait_ids = [lock['id'] for lock in composed['locked_packs'] if lock['id'] in packs.traits]
        cards = packs.details(trait_ids)
        blueprints = [
            {'id': item['id'], 'version': item['version'], 'traits': item['traits'],
             'capabilities': item['capabilities'],
             'topology_skeleton': item['topology_skeleton'], 'eval_case': item['eval_case'],
             'part_count': len(item['topology_skeleton'].get('parts') or [])}
            for item in sorted(composed.get('blueprints') or [], key=lambda row: row['id'])
        ]
        guidance = '\n\n'.join(f"{card['id']}@{card['version']}\n{card['guidance']}" for card in cards)
        detail = {
            'schema': 1,
            'packs': cards,
            'blueprints': blueprints,
            'locked_packs': composed['locked_packs'],
            'required_user_decisions': composed['required_user_decisions'],
            'applicability': composed['applicability'],
            'validity_domains': composed['validity_domains'],
            'missing': composed['missing'],
            'next_action': composed['next_action'],
            'guidance': guidance,
        }
        payload = json.dumps(detail, ensure_ascii=False, sort_keys=True, indent=2).encode('utf-8')
        digest = hashlib.sha256(payload).hexdigest()
        artifact_id = 'pack_guidance_' + hashlib.sha256(project_id.encode() + b'\0' + payload).hexdigest()[:24]
        # Keep the suggested read inside one bounded ToolMessage. Long selections
        # point at one selected trait; the artifact still stores every trait.
        query = 'guidance' if len(guidance.encode('utf-8')) <= 1600 else 'packs[0].guidance'
        existing = database.get_artifact(artifact_id)
        if existing is not None and existing.project_id == project_id:
            return {'artifact_ref': existing.id, 'artifact_query': query,
                    'artifact_sha256': digest, 'artifact_bytes': existing.size_bytes}
        artifact = artifacts.create(
            artifact_id=artifact_id, project_id=project_id, artifact_type='pack_guidance_json',
            data=payload, metadata={'kind': 'pack_guidance', 'schema': 1, 'content_sha256': digest,
                                    'packs': [card['id'] for card in cards]},
        )
        database.save_artifact(artifact)
        return {'artifact_ref': artifact.id, 'artifact_query': query,
                'artifact_sha256': digest, 'artifact_bytes': artifact.size_bytes}

    def pack_load(args):
        from app.engineering.pack_loader import load_registry
        from app.agent3.task_state import EngineeringTaskStore
        from app.agent3.tool_output import PACK_ARTIFACT_THRESHOLD_BYTES
        packs = load_registry()
        tasks = EngineeringTaskStore(store)
        task = tasks.current(runtime._thread_id)
        if task is None or task['project_id'] != project_id:
            raise ToolError('An active project task is required', code='PACK_TASK_REQUIRED')
        packs.verify_locks(task['locked_packs'])
        names = {lock['id'] for lock in task['locked_packs']} | {
            name.strip() for name in str(args['name']).split(',') if name.strip()}
        try:
            composed = packs.load(names)
            task = tasks.lock_packs(task['id'], composed['locked_packs'], expected_version=task['version'])
        except ValueError as error:
            raise ToolError(str(error), code=getattr(error, 'code', 'PACK_INVALID')) from error
        data = {**composed, 'task_id': task['id'], 'task_version': task['version']}
        envelope = {'ok': True, 'summary': 'Locked declarative traits for task',
                    'warnings': None, 'data': data}
        if len(json.dumps(envelope, ensure_ascii=False, default=str,
                          separators=(',', ':')).encode('utf-8')) > PACK_ARTIFACT_THRESHOLD_BYTES:
            data.update(_pack_detail_artifact(packs, composed))
        return ToolResult(call_id='', ok=True, summary='Locked declarative traits for task', data=data)

    def vision(args):
        from app.agent3.vision_tools import execute
        return execute(runtime, project_id, args)

    entries = [
        ("pack.catalog", pack_catalog, "List declarative packs.", _schema({}), "read", "auto"),
        ("pack.load", pack_load, "Compose comma-separated trait names and lock versions.",
         _schema({"name": {"type": "string"}}, ["name"]), "artifact", "auto"),
        ("vision.run", vision, "Measure reference_extract or visual_diff. reference is typed JSON; appearance only.",
         _schema({"name": {"type": "string"}, "reference": {"type": "string"}}, ["name", "reference"]), "artifact", "auto"),
        ("tool_contract", tool_contract, "Read a public tool's exact input rules.",
         _schema({key: {"type": "string", "minLength": 1, "maxLength": 80}
                  for key in ("tool_name", "action_name", "member", "field")}, ["tool_name"]), "read", "auto"),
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
    from app.agent3.task_tools import register_task_tools
    from app.agent3.concept_tools import register_concept_tools
    register_task_tools(registry, runtime, project_id)
    register_concept_tools(registry, runtime, project_id)
    if getattr(runtime, "_browser_binding", False):
        from app.agent3.workspace_tools import register_workspace_tools
        from app.agent3.engineering_tools import register_engineering_tools
        from app.agent3.design_tools import register_design_tools

        def read_candidate(ref: str) -> dict[str, Any] | None:
            """Read one immutable design snapshot scoped to this project."""
            from app.agent3.design_tools import CANDIDATE_TYPE, _BASE_TYPE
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


        register_workspace_tools(registry, runtime.browser_call, read_candidate)
        register_engineering_tools(registry, runtime, project_id, runtime.browser_call)
        register_design_tools(registry, runtime, project_id)
    return registry
