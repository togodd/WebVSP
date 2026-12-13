"""Bounded browser failures that retain the actionable Python exception and frame."""
from __future__ import annotations

import re

_FRAME_RE = re.compile(r'File "([^"]+)", line (\d+), in ([^\n]+)')
_INTERNAL_FRAME_PARTS = ('/_pyodide/', '/pyodide/', '/lib/python', '<frozen ', 'asyncio/')


def _actionable_location(text: str) -> str:
    frames = _FRAME_RE.findall(text)
    useful = [
        (path.rsplit('/', 1)[-1], line, fn.strip())
        for path, line, fn in frames
        if not any(tok in path for tok in _INTERNAL_FRAME_PARTS)
    ]
    if not useful:
        return ''
    # Prefer showing the user script frame and innermost helper frame when distinct.
    picked = [useful[-1]]
    callers = [frame for frame in useful[:-1] if frame[0] != picked[0][0]]
    if callers:
        script = next((frame for frame in reversed(callers) if frame[0] in ('<exec>', '<string>')), None)
        picked.insert(0, script or callers[-1])
    return ' at ' + ' -> '.join(f'{fname}:{line} ({fn})' for fname, line, fn in picked)


def bounded_error_detail(error, limit=1500):
    text = str(error)
    # The event and model history also bound errors to 800 characters. Even a
    # shorter-than-limit traceback can otherwise lose the exception downstream.
    # Worker and browser Error stacks can append copies of a multiline Pyodide
    # traceback. Preserve the actionable user/vspkit frame plus the final cause.
    if 'Traceback (' in text:
        causes = re.findall(r'(?:^|\n)((?:[A-Za-z_]\w*\.)*[A-Za-z_]\w*(?:Error|Exception|Interrupt|Exit):[^\n]*)', text)
        causes = [cause.split(' | ', 1)[0] for cause in causes if 'Traceback (' not in cause]
        if causes:
            loc = _actionable_location(text)
            return (f'Isolated Python failed{loc}: ' + causes[-1])[:limit]
    if len(text) <= limit:
        return text
    marker = '\n…[truncated]…\n'
    head = min(120, (limit-len(marker))//2)
    return text[:head] + marker + text[-(limit-head-len(marker)):]
