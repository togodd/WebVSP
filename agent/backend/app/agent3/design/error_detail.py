"""Bounded browser failures that retain the actionable Python exception."""
from __future__ import annotations

import re


def bounded_error_detail(error, limit=400):
    text = str(error)
    if len(text) <= limit:
        return text
    # Worker and browser Error stacks can append copies of a multiline Pyodide
    # traceback. Its leading frames explain nothing about the user's script.
    if 'Traceback (' in text:
        causes = re.findall(r'(?:^|\n)((?:[A-Za-z_]\w*\.)*[A-Za-z_]\w*(?:Error|Exception|Interrupt|Exit):[^\n]*)', text)
        causes = [cause.split(' | ', 1)[0] for cause in causes if 'Traceback (' not in cause]
        if causes:
            return ('Isolated Python failed: ' + causes[-1])[:limit]
    marker = '\n…[truncated]…\n'
    head = min(120, (limit-len(marker))//2)
    return text[:head] + marker + text[-(limit-head-len(marker)):]
