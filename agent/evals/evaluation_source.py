"""Freeze one backend/skills version for an entire serial evaluation matrix."""
from __future__ import annotations

import hashlib
from pathlib import Path
import shutil
import subprocess
import tempfile


def source_digest(root: Path) -> str:
    digest = hashlib.sha256()
    for directory in ('agent/backend/app', 'agent/skills', 'agent/packs'):
        for path in sorted((root / directory).rglob('*')):
            if not path.is_file() or '__pycache__' in path.parts or path.suffix == '.pyc':
                continue
            relative = path.relative_to(root).as_posix().encode()
            data = path.read_bytes()
            digest.update(len(relative).to_bytes(8, 'big') + relative)
            digest.update(len(data).to_bytes(8, 'big') + data)
    return digest.hexdigest()


def freeze_source(root: Path) -> Path:
    frozen = Path(tempfile.mkdtemp(prefix='webvsp-eval-matrix-'))
    try:
        for directory in ('agent/backend/app', 'agent/skills', 'agent/packs'):
            shutil.copytree(root / directory, frozen / directory, ignore=shutil.ignore_patterns('__pycache__', '*.pyc'))
        revision = ((root / '.eval-revision').read_text().strip() if (root / '.eval-revision').exists()
                    else subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=root, text=True).strip())
        (frozen / '.eval-revision').write_text(revision + '\n')
        (frozen / '.eval-source-sha256').write_text(source_digest(frozen) + '\n')
        return frozen
    except BaseException:
        shutil.rmtree(frozen, ignore_errors=True)
        raise
