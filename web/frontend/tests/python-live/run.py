"""Run each host suite in its own process (bridge mocks must not leak)."""
from pathlib import Path
import subprocess
import sys

root = Path(__file__).resolve().parent
failed = []
for path in sorted(root.glob("test-*.py")):
    result = subprocess.run([sys.executable, str(path)])
    if result.returncode:
        failed.append(path.name)
if failed:
    print("Failed suites: " + ", ".join(failed), file=sys.stderr)
    sys.exit(1)
