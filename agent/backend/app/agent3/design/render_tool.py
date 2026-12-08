"""Four engineering views rendered from frozen native tessellation."""
from typing import Any, Literal

from pydantic import Field, field_validator, model_validator

from .analysis_options import NativeProduct
from .common import Identifier, Number, Strict, _descriptor, _result


class Annotations(Strict):
    length_unit: str = Field(pattern=r'^(m|ft|native)$')
    silhouette_view: Literal['top_ortho', 'side_ortho', 'front_ortho'] | None = None
    cg: tuple[Number, Number, Number] | None = None
    neutral_point: tuple[Number, Number, Number] | None = None
    focus_geoms: list[str] | None = Field(default=None, max_length=12)

    @field_validator("cg", "neutral_point", mode="before")
    @classmethod
    def json_array_to_vector(cls, value):
        return tuple(value) if isinstance(value, list) else value


class RenderInput(Strict):
    snapshot_ref: Identifier
    annotations: Annotations


class RenderReceipt(Strict):
    snapshot_sha256: str
    width: int = Field(ge=512, le=2048)
    height: int = Field(ge=512, le=2048)
    bounds: dict[str, list[Number]]
    grid_spacing: Number = Field(gt=0)
    length_unit: str
    warnings: list[str] = Field(default_factory=list, max_length=16)
    view_type: Literal['top_ortho', 'side_ortho', 'front_ortho'] | None = None
    geometry_audit: dict[str, Any] | None = None
    image: NativeProduct

    @model_validator(mode='after')
    def valid_bounds(self):
        if set(self.bounds) != {'min', 'max'} or any(len(row) != 3 for row in self.bounds.values()):
            raise ValueError('Render bounds must have three min/max coordinates')
        if any(a > b for a, b in zip(self.bounds['min'], self.bounds['max'], strict=False)):
            raise ValueError('Render bounds are reversed')
        return self


def execute(tools, args: RenderInput):
    from app.agent3.media import _image_info

    from .validation import _invalid_host
    source = tools.project_snapshot(args.snapshot_ref)
    label = tools.snapshot_label(source)
    receipt = tools.browser('render_views', {
        **tools.payload(source, api='render_views'),
        'snapshot_ref': source.id,
        'model_name': label,
        'annotations': args.annotations.model_dump(exclude_none=True),
    }, RenderReceipt)
    if receipt.snapshot_sha256 != source.content_hash or receipt.length_unit != args.annotations.length_unit:
        raise _invalid_host(detail='View source hash or units differ')
    if receipt.view_type != args.annotations.silhouette_view:
        raise _invalid_host(detail='Silhouette projection differs')
    data = tools._snapshot_bytes(receipt.image)
    mime, width, height = _image_info(data)
    if mime != 'image/png' or (width, height) != (receipt.width, receipt.height):
        raise _invalid_host(detail='Invalid engineering view PNG dimensions')
    audit = receipt.geometry_audit if isinstance(receipt.geometry_audit, dict) else None
    part_names = list(audit.get('part_names') or [])[:16] if audit else []
    raw_pc = audit.get('part_count') if audit else None
    part_count = raw_pc if isinstance(raw_pc, int) and not isinstance(raw_pc, bool) else (len(part_names) if audit else None)
    model_identity = {
        'snapshot_ref': source.id,
        'label': label,
        'snapshot_sha256': source.content_hash,
        'short_sha': source.content_hash[:8],
        **({'part_count': part_count, 'part_names': part_names} if part_count is not None else {}),
    }
    artifact = tools.save('engineering_views_png', data, {
        'source_ref': source.id, 'snapshot_sha256': source.content_hash, 'model_label': label,
        'annotations': args.annotations.model_dump(exclude_none=True), 'name': 'engineering-views.png',
        'view_type': receipt.view_type, 'bounds': receipt.bounds, 'length_unit': receipt.length_unit,
    }, source.id)
    summary = f"Rendered native 4-view PNG for model '{label}' (snapshot_ref={source.id}, sha={source.content_hash[:8]})"
    if audit:
        n_det = len(audit.get('detached_parts') or [])
        n_asym = len(audit.get('asymmetry_warnings') or [])
        if n_det or n_asym:
            summary += f" — AUDIT FLAGS: {n_det} detached, {n_asym} asymmetric single-sided part(s)"
    return _result(summary, {
        'model_identity': model_identity,
        'snapshot_ref': source.id,
        'snapshot_sha256': source.content_hash,
        'view_image': _descriptor(artifact), 'width': width, 'height': height, 'bounds': receipt.bounds,
        'grid_spacing': receipt.grid_spacing, 'length_unit': receipt.length_unit,
        'warnings': receipt.warnings,
        **({'geometry_audit': audit} if audit is not None else {}),
        'annotation_scope': 'CG/NP markers are supplied coordinates, not inferred stability or mass results.',
    }, effect='committed')
