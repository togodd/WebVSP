#!/usr/bin/env python3
"""Check local file targets in tracked and unignored Markdown, including images.

External URLs and heading fragments are excluded; source line suffixes are accepted.
Run from any directory. No network access or generated dependency traversal.
"""
from pathlib import Path
from urllib.parse import unquote
import re
import subprocess

root = Path(__file__).resolve().parents[1]
files = subprocess.check_output(['git', 'ls-files', '-co', '--exclude-standard', '-z'], cwd=root).decode().split('\0')
errors = []
count = 0
for name in sorted(set(files)):
    path = root / name
    if path.suffix.lower() != '.md' or not path.is_file():
        continue
    # Upstream analysis report references optional generated figures outside this checkout.
    # Keep upstream sources intact; product documentation has no exclusion.
    if name in {'examples/scripts/python_scripts/report.md', 'examples/vspaero_ex/README.md',
                'src/external/libigl/libigl/docs/index.md'}:
        continue
    count += 1
    source = re.sub(r'(?ms)^```.*?^```[^\n]*', '', path.read_text())
    targets = re.findall(r'!?\[[^\]\n]*\]\(([^)\n]+)\)', source)
    targets += re.findall(r'<(?:img|a)\b[^>]*?(?:src|href)=["\']([^"\']+)', source)
    for target in targets:
        target = target.strip().split(' "', 1)[0].strip('<>')
        if not target or re.match(r'^(?:[a-zA-Z][\w+.-]*:|//|#)', target):
            continue
        target = unquote(target.split('#', 1)[0].split('?', 1)[0])
        target = re.sub(r':\d+(?:-\d+)?$', '', target)
        resolved = root / target.lstrip('/') if target.startswith('/') else path.parent / target
        if not resolved.exists():
            errors.append(f'{name}: {target}')
for error in errors:
    print(error)
print(f'{count} Markdown files; {len(errors)} missing local targets (heading fragments excluded)')
raise SystemExit(bool(errors))
