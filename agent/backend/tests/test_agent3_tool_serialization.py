"""Mutating tools run one at a time: the page refuses overlapping workspace writes."""
import threading
import time
from types import SimpleNamespace

from app.agent3.langchain_engine import _tool_from_spec
from app.agent3.models import ToolResult, ToolSpec


def _tool(effect, handler, lock):
    registry = SimpleNamespace(execute=lambda call, thread: handler(call.arguments))
    spec = ToolSpec(name="workspace_write_text", description="d", family="workspace",
                    effect=effect, parameters={"type": "object", "properties": {}})
    registry.get = lambda name: spec
    return _tool_from_spec(spec, registry, "thread", lock)


def test_mutations_do_not_overlap_and_reads_stay_parallel():
    lock = threading.Lock()
    concurrent = []
    peak = 0
    active = 0

    def handler(args):
        nonlocal peak, active
        active += 1
        peak = max(peak, active)
        concurrent.append(args["n"])
        time.sleep(0.05)
        active -= 1
        return ToolResult(call_id="", ok=True, summary="ok", data={"n": args["n"]})

    write = _tool("write", handler, lock)
    threads = [threading.Thread(target=lambda n=n: write.func(n=n)) for n in range(4)]
    for thread in threads: thread.start()
    for thread in threads: thread.join()
    assert peak == 1, f"mutations overlapped: peak={peak}"

    peak = 0
    read = _tool("read", handler, lock)
    threads = [threading.Thread(target=lambda n=n: read.func(n=n)) for n in range(4)]
    for thread in threads: thread.start()
    for thread in threads: thread.join()
    assert peak > 1, "reads must not be serialized"
