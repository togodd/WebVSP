"""Engineering views, detail close-ups, X-Ray, section sheets, and geometry audits from frozen native meshes."""
from typing import Any, Literal

from pydantic import Field, field_validator, model_validator

from .analysis_options import NativeProduct
from .common import Identifier, Number, Strict, _descriptor, _result


class CameraSpec(Strict):
    azimuth_deg: Number = Field(ge=-360, le=360)
    elevation_deg: Number = Field(ge=-89.9, le=89.9)
    roll_deg: Number = Field(default=0.0, ge=-180, le=180)


class Annotations(Strict):
    length_unit: str = Field(pattern=r'^(m|ft|native)$')
    silhouette_view: Literal['top_ortho', 'side_ortho', 'front_ortho'] | None = None
    view_preset: Literal['ortho_4view', 'detail_4view', 'section_sheet', 'blueprint_overlay'] | None = None
    camera: CameraSpec | None = None
    style: Literal['shaded', 'shaded_wireframe', 'xray', 'silhouette'] | None = None
    highlight_geoms: list[str] | None = Field(default=None, max_length=16)
    exclude_geoms: list[str] | None = Field(default=None, max_length=16)
    area_ruling_ref: Literal['none', 'sears_haack'] | None = None
    show_feature_lines: bool | None = None
    show_xsecs: bool | None = None
    tile: Literal[512, 768, 1024] | None = None
    audit_level: Literal['fast', 'detailed'] | None = None
    blueprint_ref: str | None = Field(default=None, max_length=64)
    highlight_diff: bool | None = None
    cg: tuple[Number, Number, Number] | None = None
    neutral_point: tuple[Number, Number, Number] | None = None
    focus_geoms: list[str] | None = Field(default=None, max_length=12)

    @field_validator("cg", "neutral_point", mode="before")
    @classmethod
    def json_array_to_vector(cls, value):
        return tuple(value) if isinstance(value, list) else value

    @model_validator(mode="after")
    def valid_view_combination(self):
        if self.silhouette_view is not None and self.camera is not None:
            raise ValueError("silhouette_view and custom camera cannot be combined")
        if self.silhouette_view is not None and self.view_preset in ("detail_4view", "section_sheet", "blueprint_overlay"):
            raise ValueError(f"silhouette_view cannot be combined with view_preset={self.view_preset!r}")
        if self.camera is not None and self.view_preset in ("section_sheet", "blueprint_overlay"):
            raise ValueError(f"custom camera cannot be combined with view_preset={self.view_preset!r}")
        return self


class RenderInput(Strict):
    snapshot_ref: Identifier
    annotations: Annotations


class RenderReceipt(Strict):
    snapshot_sha256: str
    width: int = Field(ge=256, le=2048)
    height: int = Field(ge=256, le=2048)
    bounds: dict[str, list[Number]]
    grid_spacing: Number = Field(gt=0)
    length_unit: str
    warnings: list[str] = Field(default_factory=list, max_length=16)
    view_type: Literal['top_ortho', 'side_ortho', 'front_ortho'] | None = None
    view_frames: list[dict[str, Any]] | None = None
    geometry_audit: dict[str, Any] | None = None
    seam_audit: dict[str, Any] | None = None
    mesh_quality: dict[str, Any] | None = None
    slice_audit: dict[str, Any] | None = None
    image: NativeProduct

    @model_validator(mode='after')
    def valid_bounds(self):
        if set(self.bounds) != {'min', 'max'} or any(len(row) != 3 for row in self.bounds.values()):
            raise ValueError('Render bounds must have three min/max coordinates')
        if any(a > b for a, b in zip(self.bounds['min'], self.bounds['max'], strict=False)):
            raise ValueError('Render bounds are reversed')
        return self


def _effective_tile(annotations: Annotations) -> tuple[int, list[str]]:
    is_single = (
        annotations.silhouette_view is not None
        or annotations.camera is not None
        or annotations.view_preset == 'section_sheet'
    )
    extra_warnings: list[str] = []
    if annotations.tile is None:
        return (768 if annotations.view_preset == 'section_sheet' else 512), extra_warnings
    tile = int(annotations.tile)
    if not is_single and tile > 768:
        extra_warnings.append(f'Clamped 2x2 grid tile from {tile} to 768 px to stay within 1536x1536 budget.')
        tile = 768
    return tile, extra_warnings


def execute(tools, args: RenderInput):
    from app.agent3.media import _image_info

    from .validation import _invalid_host
    source = tools.project_snapshot(args.snapshot_ref)
    label = tools.snapshot_label(source)
    eff_tile, tile_warnings = _effective_tile(args.annotations)
    ann_dump = args.annotations.model_dump(exclude_none=True)
    ann_dump['tile'] = eff_tile
    payload_req: dict[str, Any] = {
        **tools.payload(source, api='render_views'),
        'snapshot_ref': source.id,
        'model_name': label,
        'tile': eff_tile,
        'annotations': ann_dump,
    }
    receipt = tools.browser('render_views', payload_req, RenderReceipt)
    if receipt.snapshot_sha256 != source.content_hash or receipt.length_unit != args.annotations.length_unit:
        raise _invalid_host(detail='View source hash or units differ')
    if receipt.view_type != args.annotations.silhouette_view:
        raise _invalid_host(detail='Silhouette projection differs')
    data = tools._snapshot_bytes(receipt.image)
    mime, width, height = _image_info(data)
    if mime != 'image/png' or (width, height) != (receipt.width, receipt.height):
        raise _invalid_host(detail='Invalid engineering view PNG dimensions')
    audit = receipt.geometry_audit if isinstance(receipt.geometry_audit, dict) else None
    part_names = list(audit.get('part_names') or [])[:24] if audit else []
    raw_pc = audit.get('part_count') if audit else None
    part_count = raw_pc if isinstance(raw_pc, int) and not isinstance(raw_pc, bool) else (len(part_names) if audit else None)
    model_identity = {
        'snapshot_ref': source.id,
        'label': label,
        'snapshot_sha256': source.content_hash,
        'short_sha': source.content_hash[:8],
        **({'part_count': part_count, 'part_names': part_names} if part_count is not None else {}),
    }
    warnings = [*tile_warnings, *receipt.warnings]
    eff_preset = (
        'custom_camera'
        if args.annotations.camera is not None and not args.annotations.silhouette_view
        else (args.annotations.view_preset or 'ortho_4view')
    )
    if eff_preset == 'blueprint_overlay' and not args.annotations.silhouette_view:
        warnings.append(
            'blueprint_overlay compositing requires calibrated project blueprints (wired in P2-C); rendered ortho_4view fallback.'
        )
        eff_preset = 'ortho_4view'
    warnings = warnings[:16]
    artifact = tools.save('engineering_views_png', data, {
        'source_ref': source.id, 'snapshot_sha256': source.content_hash, 'model_label': label,
        'annotations': ann_dump, 'name': 'engineering-views.png',
        'view_type': receipt.view_type, 'bounds': receipt.bounds, 'length_unit': receipt.length_unit,
    }, source.id)
    style_tag = 'silhouette' if args.annotations.silhouette_view else (args.annotations.style or 'shaded')
    summary = (
        f"Rendered native {eff_preset} ({style_tag}) PNG for model '{label}' "
        f"(snapshot_ref={source.id}, sha={source.content_hash[:8]})"
    )
    flags: list[str] = []
    if audit:
        n_det = len(audit.get('detached_parts') or [])
        n_asym = len(audit.get('asymmetry_warnings') or [])
        if n_det:
            flags.append(f"{n_det} detached")
        if n_asym:
            flags.append(f"{n_asym} asymmetric")
    if isinstance(receipt.seam_audit, dict) and receipt.seam_audit.get('floating_seam_count'):
        flags.append(f"{receipt.seam_audit['floating_seam_count']} floating seam(s)")
    if isinstance(receipt.mesh_quality, dict):
        nd = int(receipt.mesh_quality.get('degenerate_triangles') or 0)
        if nd:
            flags.append(f"{nd} degenerate tri(s)")
    if flags:
        summary += f" — AUDIT FLAGS: {', '.join(flags)}"
    return _result(summary, {
        'model_identity': model_identity,
        'snapshot_ref': source.id,
        'snapshot_sha256': source.content_hash,
        'view_image': _descriptor(artifact), 'width': width, 'height': height, 'bounds': receipt.bounds,
        'grid_spacing': receipt.grid_spacing, 'length_unit': receipt.length_unit,
        'warnings': warnings,
        **({'view_frames': receipt.view_frames} if receipt.view_frames is not None else {}),
        **({'geometry_audit': audit} if audit is not None else {}),
        **({'seam_audit': receipt.seam_audit} if receipt.seam_audit is not None else {}),
        **({'mesh_quality': receipt.mesh_quality} if receipt.mesh_quality is not None else {}),
        **({'slice_audit': receipt.slice_audit} if receipt.slice_audit is not None else {}),
        'annotation_scope': 'CG/NP markers are supplied coordinates, not inferred stability or mass results.',
    }, effect='committed')
