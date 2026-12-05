"""Four engineering views rendered from frozen native tessellation."""
from typing import Literal

from pydantic import Field, field_validator, model_validator
from app.agent3.engineering_tools import Identifier, Number, Strict, _descriptor, _result
from .analysis_options import NativeProduct


class Annotations(Strict):
    length_unit: str = Field(pattern=r'^(m|ft|native)$')
    silhouette_view: Literal['top_ortho', 'side_ortho', 'front_ortho'] | None = None
    cg: tuple[Number, Number, Number] | None = None
    neutral_point: tuple[Number, Number, Number] | None = None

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
    image: NativeProduct

    @model_validator(mode='after')
    def valid_bounds(self):
        if set(self.bounds) != {'min', 'max'} or any(len(row) != 3 for row in self.bounds.values()):
            raise ValueError('Render bounds must have three min/max coordinates')
        if any(a > b for a, b in zip(self.bounds['min'], self.bounds['max'])):
            raise ValueError('Render bounds are reversed')
        return self


def execute(tools, args: RenderInput):
    from app.agent3.media import _image_info
    from .validation import _invalid_host
    source = tools.project_snapshot(args.snapshot_ref)
    receipt = tools.browser('render_views', {**tools.payload(source), 'model_name': tools.snapshot_label(source),
        'annotations': args.annotations.model_dump(exclude_none=True)}, RenderReceipt)
    if receipt.snapshot_sha256 != source.content_hash or receipt.length_unit != args.annotations.length_unit:
        raise _invalid_host(detail='View source hash or units differ')
    if receipt.view_type != args.annotations.silhouette_view:
        raise _invalid_host(detail='Silhouette projection differs')
    data = tools._snapshot_bytes(receipt.image)
    mime, width, height = _image_info(data)
    if mime != 'image/png' or (width, height) != (receipt.width, receipt.height):
        raise _invalid_host(detail='Invalid engineering view PNG dimensions')
    artifact = tools.save('engineering_views_png', data, {'source_ref': source.id, 'snapshot_sha256': source.content_hash,
        'annotations': args.annotations.model_dump(exclude_none=True), 'name': 'engineering-views.png',
        'view_type': receipt.view_type, 'bounds': receipt.bounds, 'length_unit': receipt.length_unit}, source.id)
    return _result('Rendered native top/side/front/isometric views', {'snapshot_sha256': source.content_hash,
        'view_image': _descriptor(artifact), 'width': width, 'height': height, 'bounds': receipt.bounds,
        'grid_spacing': receipt.grid_spacing, 'length_unit': receipt.length_unit,
        'warnings': receipt.warnings,
        'annotation_scope': 'CG/NP markers are supplied coordinates, not inferred stability or mass results.'}, effect='committed')
