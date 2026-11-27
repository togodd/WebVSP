"""A stuck run must not hide later turns behind it."""
import threading
import time

from app.agent3.runs import RunQueue


def test_several_runs_progress_even_when_one_blocks():
    seen: list[str] = []
    release = threading.Event()

    def worker(thread_id: str, run_id: str) -> None:
        if run_id == "slow":
            release.wait(10)          # stands in for a stuck browser call
        seen.append(run_id)

    queue = RunQueue(worker)
    queue.start()
    try:
        queue.submit("t1", "slow")
        time.sleep(0.2)
        for index in range(3):
            queue.submit(f"t{index + 2}", f"fast{index}")
        deadline = time.time() + 5
        while time.time() < deadline and len(seen) < 3:
            time.sleep(0.05)
        # The three later runs finished while the slow one was still blocked.
        assert sorted(seen) == ["fast0", "fast1", "fast2"]
    finally:
        release.set()
