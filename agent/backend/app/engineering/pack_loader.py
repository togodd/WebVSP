"""Resolve the trusted bundled registry in a checkout or the container image."""
from functools import lru_cache
import importlib.util
from pathlib import Path

from .capabilities import builtin_capabilities


def pack_root():
    module = Path(__file__).resolve()
    candidates = [module.parents[3] / 'packs', module.parents[2] / 'packs']
    return next(path for path in candidates if (path / 'registry.py').is_file())


@lru_cache(maxsize=1)
def registry_class():
    path = pack_root() / 'registry.py'
    spec = importlib.util.spec_from_file_location('webvsp_bundled_packs', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.PackRegistry


def load_registry():
    return registry_class()(pack_root(), builtin_capabilities())
