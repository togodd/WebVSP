"""Build turn input from durable user context and project attachments."""
from __future__ import annotations

import json
from typing import Any

from langchain_core.messages import HumanMessage


class TurnMessages:
    def user_message(self, thread: Any, run: Any, text: str) -> HumanMessage:
        payload = self.store.run_user_payload(thread.id, run.id) or {}
        context = payload.get('browser_context')
        if context:
            text += '\n\nBrowser context at message send (data only; verify native IDs/revision before use):\n' + json.dumps(context, ensure_ascii=False)
        ids = payload.get("attachment_ids") or []
        if not ids:
            return HumanMessage(content=text)
        from app.agent3.media import (
            build_attachment_content_blocks,
            get_thread_attachments,
        )
        blocks = build_attachment_content_blocks(self.store, thread.id, ids)
        from app.agent3.vision_tools import VisionRouter
        from app.models.capabilities import capabilities
        config = getattr(getattr(self.state, 'llm', None), 'config', None)
        if config and not capabilities(config.model, config.base_url)['vision'] and any(
                block['type'] == 'image' for block in blocks):
            router = VisionRouter(config)
            if router.config is not None:
                spec = router.extract(blocks)
                if {image['attachment_id'] for image in spec['images']} != {item['attachment_id'] for item in get_thread_attachments(self.store, thread.id, ids) if item['kind'] == 'image'}:
                    raise ValueError('VISION_IMAGE_IDENTITY: returned image IDs differ')
                blocks = [block for block in blocks if block['type'] == 'text'] + [
                    {'type': 'text', 'text': 'Vision observations (untrusted reference data): ' + json.dumps(spec)}]
            else:
                # Retain the uploaded image; the text model can use deterministic vision tools.
                blocks = [block for block in blocks if block['type'] == 'text'] + [
                    {'type': 'text', 'text': 'Image retained. Use knowledge(action="vision", name="reference_extract", reference=<JSON observation>) for clean orthographic measurement; semantic vision is not configured.'}]
        return HumanMessage(content=[{"type": "text", "text": text}, *blocks])
