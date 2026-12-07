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


CONCEPTUAL_METHOD_CARDS: dict[str, dict] = {
    'prior.raymer.class2.weights': {
        'id': 'prior.raymer.class2.weights',
        'version': '1.0.0',
        'source': 'Raymer, Aircraft Design: A Conceptual Approach (6th ed.), Ch.15 Tables 15.2 / Eq.15.25–15.53; Roskam Part V; Torenbeek Ch.8',
        'scope': 'Conceptual Class II component weight regressions (GA / UAV / Transport / eVTOL / Glider / Helicopter / Supersonic / Hybrid).',
        'applicability': {
            'ga': {'mtow_kg': [400.0, 5700.0], 'nz_ult': [3.0, 9.0]},
            'uav': {'mtow_kg': [1.5, 1500.0], 'nz_ult': [2.5, 9.0]},
            'transport': {'mtow_kg': [5700.0, 400000.0], 'nz_ult': [3.0, 4.5]},
            'evtol': {'mtow_kg': [150.0, 5000.0], 'nz_ult': [3.0, 6.0]},
            'glider': {'mtow_kg': [180.0, 1200.0], 'nz_ult': [6.0, 12.0]},
            'helicopter': {'mtow_kg': [300.0, 25000.0], 'nz_ult': [3.5, 6.0]},
            'supersonic': {'mtow_kg': [3000.0, 200000.0], 'nz_ult': [3.5, 13.5]},
            'hybrid': {'mtow_kg': [400.0, 45000.0], 'nz_ult': [3.0, 6.0]},
        },
        'limitations': 'Conceptual statistical regression (+/-10-20% scatter); out-of-domain inputs trigger explicit warning.',
    },
    'prior.far23_25.vn_envelope': {
        'id': 'prior.far23_25.vn_envelope',
        'version': '1.0.0',
        'source': '14 CFR Part 23 (§23.333/§23.337/§23.341) & Part 25 (§25.333/§25.337/§25.341); Pratt & Walker NACA TN-3364 gust alleviation factor',
        'scope': 'Maneuver V-n diagram (VS, VA, VC, VD, nmax, nmin) and discrete Pratt gust envelope.',
        'applicability': {'subsonic_to_transonic': True, 'categories': ['normal', 'utility', 'aerobatic', 'transport', 'uav']},
        'limitations': 'Rigid-body quasi-steady gust approximation; aeroelastic/flutter boundaries require separate structural analysis.',
    },
    'prior.mil_f_8785c.flying_qualities': {
        'id': 'prior.mil_f_8785c.flying_qualities',
        'version': '1.0.0',
        'source': 'MIL-F-8785C (1980) §3.2–§3.3 & MIL-STD-1797A; Roskam Airplane Flight Dynamics Part I',
        'scope': 'Linearized 4-DOF longitudinal & lateral-directional modal flying-quality Level 1/2/3 criteria.',
        'applicability': {'flight_phases': ['A', 'B', 'C'], 'linear_small_perturbation': True},
        'limitations': 'Requires verified native MassProp 6-component inertia and VSPAERO_Stab static/damping derivatives; unaugmented bare airframe.',
    },
    'prior.breguet.fuel_and_evtol': {
        'id': 'prior.breguet.fuel_and_evtol',
        'version': '1.0.0',
        'source': 'Raymer Ch.3 & Ch.17 Breguet Range/Endurance; Leishman Principles of Helicopter Aerodynamics Ch.2 (Momentum Theory Hover Power)',
        'scope': 'Multi-propulsion mission closure: electric battery, Breguet jet/turboprop/piston fuel weight-fraction iteration, and eVTOL disk-loading hover + cruise.',
        'applicability': {'propulsion': ['electric', 'fuel', 'evtol'], 'mach': [0.0, 2.5]},
        'limitations': 'Transonic/supersonic Mach >= 0.7 requires native WaveDrag or sourced wave-drag delta; otherwise explicitly marked unverified.',
    },
    'prior.neuralfoil.2d_to_3d_clmax': {
        'id': 'prior.neuralfoil.2d_to_3d_clmax',
        'version': '1.0.0',
        'source': 'Sharpe (2023) NeuralFoil v0.3.3 (XFoil-trained physics-informed NN) + Raymer Eq.12.15 3D swept-wing CLmax = 0.9 * cl_max * cos(Lambda_c4)',
        'scope': '2D viscous/compressible airfoil polar (Clmax, Cdmin, Cm0, Mcrit, Mdd) and Kulfan CST weight conversion to OpenVSP XS_CST_AIRFOIL.',
        'applicability': {'Re': [1e4, 1e8], 'mach': [0.0, 0.9]},
        'limitations': 'High-Mach/post-stall accuracy degrades when analysis_confidence < 0.8; 3D wing CLmax is a conceptual sweep reduction pending viscous CFD/test.',
    },
}


def method_cards(*card_ids: str) -> list[dict]:
    """Return traceable conceptual method prior cards with canonical SHA-256 digests."""
    out = []
    for cid in card_ids:
        card = CONCEPTUAL_METHOD_CARDS[cid]
        out.append({**card, 'sha256': sha256(canonical(card))})
    return out
