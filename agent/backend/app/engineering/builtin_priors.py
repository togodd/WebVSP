"""Validated, offline engineering facts. Only bundled releases can mint trust."""
from __future__ import annotations

import hashlib
import json
from datetime import date
from pathlib import Path
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.engineering.domain import Digest as Digest, StableID as StableID



class Record(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True, allow_inf_nan=False)


class Locator(Record):
    section: str
    printed_page: str | None = None
    pdf_page: int | None = Field(default=None, ge=1)
    table: str | None = None
    row: str | None = None
    columns: list[str] = Field(default_factory=list)
    lines: str | None = None


class Source(Record):
    source_id: StableID
    authors: list[str] = Field(min_length=1)
    title: str = Field(min_length=1)
    revision: str = Field(min_length=1)
    location: str = Field(min_length=1)
    retrieved: Annotated[str, Field(pattern=r'^\d{4}-\d{2}-\d{2}$')]
    locator: Locator
    original_sha256: Digest | None
    redistribution: str = Field(min_length=1)
    status: Literal['verified_primary', 'bibliographic_only', 'superseded']

    @model_validator(mode='after')
    def valid_date(self):
        date.fromisoformat(self.retrieved)
        if self.status == 'verified_primary' and self.original_sha256 is None:
            raise ValueError('Verified primary sources require the original SHA-256')
        return self


class Prior(Record):
    card_id: StableID
    version: str = Field(pattern=r'^\d+\.\d+\.\d+$')
    source_id: StableID
    metric: str = Field(min_length=1)
    definition: str = Field(min_length=1)
    kind: Literal['nominal', 'typical', 'rated', 'mean', 'range', 'single', 'method']
    value: float | list[float] | None
    unit: str
    si_value: float | list[float] | None
    si_unit: str
    object_level: Literal['cell', 'pack', 'airfoil_2d', 'open_prop_static', 'aircraft_class', 'method']
    locator: Locator
    applicability: dict[str, str | float | list[float]]
    limitations: list[str] = Field(min_length=1)
    uncertainty: str = Field(min_length=1)
    aliases: list[str] = Field(min_length=2)
    derivation: str | None = None
    card_sha256: Digest

    @model_validator(mode='after')
    def consistent_value(self):
        if not self.uncertainty.strip() or self.uncertainty.strip() in {'0', '0.0'}:
            raise ValueError('Missing uncertainty must be unknown')
        if self.kind == 'method':
            if self.value is not None or self.si_value is not None:
                raise ValueError('Methods carry no empirical values')
        elif self.value is None or self.si_value is None:
            raise ValueError('Numerical facts require original and SI values')
        if self.kind == 'range':
            for values in (self.value, self.si_value):
                if not isinstance(values, list) or len(values) != 2 or values[0] > values[1]:
                    raise ValueError('Original and SI ranges require two ordered endpoints')
        elif self.kind != 'method' and (isinstance(self.value, list) or isinstance(self.si_value, list)):
            raise ValueError('Single values and means must be scalar in both original and SI units')
        return self


class Coverage(Record):
    topic: str
    source_ids: list[StableID]
    card_ids: list[StableID]
    pending: list[str] = Field(min_length=1)


class Manifest(Record):
    schema_version: Literal[1]
    version: str = Field(pattern=r'^\d+\.\d+\.\d+$')
    files: dict[str, Digest]
    release_sha256: Digest


def canonical(value) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False).encode('utf-8')


def sha256(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def prior_root() -> Path:
    module = Path(__file__).resolve()
    for parent in (module.parents[3], module.parents[2]):
        directory = parent / 'packs' / 'priors'
        if (directory / 'manifest.json').is_file():
            return directory
    raise FileNotFoundError('Bundled engineering priors manifest is missing')


def load_bundle(root: Path | None = None) -> dict:
    """Validate every file and reference before any database write or switch."""
    root = root or prior_root()
    manifest = Manifest.model_validate_json((root / 'manifest.json').read_bytes())
    if sha256(canonical(manifest.model_dump(exclude={'release_sha256'}))) != manifest.release_sha256:
        raise ValueError('Prior release SHA-256 mismatch')
    if not {'sources.json', 'cards.json', 'coverage.json'} <= manifest.files.keys():
        raise ValueError('Incomplete prior manifest')
    actual = {p.relative_to(root).as_posix() for p in root.rglob('*') if p.is_file()}
    if actual != set(manifest.files) | {'manifest.json'}:
        raise ValueError('Unmanifested prior files')
    data = {}
    for name, digest in manifest.files.items():
        path = root / name
        if Path(name).is_absolute() or '..' in Path(name).parts or path.is_symlink() or path.resolve().parent != root.resolve():
            raise ValueError('Prior files must be flat, regular declarative files')
        if path.suffix != '.json' or path.stat().st_mode & 0o111:
            raise ValueError('Executable prior content forbidden')
        raw = path.read_bytes()
        if sha256(raw) != digest:
            raise ValueError(f'Prior file SHA-256 mismatch: {name}')
        data[name] = json.loads(raw)
    sources = [Source.model_validate(row) for row in data['sources.json']]
    cards = [Prior.model_validate(row) for row in data['cards.json']]
    source_map = {s.source_id: s for s in sources}
    if len(source_map) != len(sources) or len({c.card_id for c in cards}) != len(cards):
        raise ValueError('Duplicate stable prior IDs')
    for card in cards:
        fields = card.model_dump(exclude={'card_sha256'})
        if sha256(canonical(fields)) != card.card_sha256:
            raise ValueError(f'Prior card SHA-256 mismatch: {card.card_id}')
        if card.source_id not in source_map or source_map[card.source_id].status != 'verified_primary':
            raise ValueError('Cards require verified primary sources')
    coverage = [Coverage.model_validate(row) for row in data['coverage.json']]
    if len(coverage) != 8 or len({row.topic for row in coverage}) != 8:
        raise ValueError('Eight distinct coverage topics required')
    for row in coverage:
        if set(row.source_ids) - source_map.keys() or set(row.card_ids) - {c.card_id for c in cards}:
            raise ValueError('Coverage references unknown records')
    return {'manifest': manifest, 'sources': source_map, 'cards': cards, 'coverage': coverage}
