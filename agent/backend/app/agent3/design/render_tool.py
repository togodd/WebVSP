"""Engineering views, detail close-ups, X-Ray, section sheets, and geometry audits from frozen native meshes."""
from typing import Any, Literal

from pydantic import Field, field_validator, model_validator

from .analysis_options import NativeProduct
from .common import Identifier, Number, Strict, _descriptor, _result
from .visual_delivery import check_outline_view, needs_outline, visual_check


class CameraSpec(Strict):
    azimuth_deg: Number = Field(ge=-360, le=360)
    elevation_deg: Number = Field(ge=-89.9, le=89.9)
    roll_deg: Number = Field(default=0.0, ge=-180, le=180)


_FLAT_ANNOTATION_KEYS = frozenset({
    'length_unit', 'silhouette_view', 'view_preset', 'camera', 'style',
    'highlight_geoms', 'exclude_geoms', 'area_ruling_ref', 'show_feature_lines',
    'show_xsecs', 'tile', 'audit_level', 'blueprint_ref', 'highlight_diff',
    'cg', 'neutral_point', 'focus_geoms',
})


class Annotations(Strict):
    length_unit: str = Field(default='m', pattern=r'^(m|ft|native)$')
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

    @model_validator(mode="before")
    @classmethod
    def normalize_xray_preset(cls, value: Any) -> Any:
        if isinstance(value, dict) and str(value.get("view_preset") or "").strip().lower() == "xray":
            out = dict(value)
            out["view_preset"] = "detail_4view"
            if not out.get("style"):
                out["style"] = "xray"
            return out
        return value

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
    annotations: Annotations = Field(default_factory=Annotations)

    @model_validator(mode="before")
    @classmethod
    def merge_flat_annotations(cls, value: Any) -> Any:
        if not isinstance(value, dict):
            return value
        flat = {k: value[k] for k in list(value) if k in _FLAT_ANNOTATION_KEYS}
        if not flat:
            if value.get("annotations") is None:
                return {**value, "annotations": {}}
            return value
        out = {k: v for k, v in value.items() if k not in _FLAT_ANNOTATION_KEYS}
        base_ann = out.get("annotations")
        if base_ann is None:
            merged: dict[str, Any] = {}
        elif isinstance(base_ann, Annotations):
            merged = base_ann.model_dump(exclude_unset=True)
        elif isinstance(base_ann, dict):
            merged = dict(base_ann)
        else:
            return value
        for k, v in flat.items():
            if v is None:
                continue
            if k in merged and merged[k] is not None and merged[k] != v:
                raise ValueError(f"Conflicting render option '{k}' in top-level arguments and annotations")
            merged[k] = v
        out["annotations"] = merged
        return out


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
    from app.engineering.blueprint import (
        composite_blueprint_overlay,
        derive_calibration_metrics,
        load_project_blueprint,
    )

    from .common import ScopeError
    from .validation import _invalid_host
    source = tools.project_snapshot(args.snapshot_ref)
    label = tools.snapshot_label(source)
    eff_tile, tile_warnings = _effective_tile(args.annotations)
    ann_dump = args.annotations.model_dump(exclude_none=True)
    ann_dump['tile'] = eff_tile

    is_blueprint_overlay = (
        args.annotations.view_preset == 'blueprint_overlay'
        and args.annotations.silhouette_view is None
        and args.annotations.camera is None
    )
    bp_loaded = None
    bp_derived: dict[str, Any] | None = None
    ann_req = dict(ann_dump)
    payload_req: dict[str, Any] = {
        **tools.payload(source, api='render_views'),
        'snapshot_ref': source.id,
        'model_name': label,
        'tile': eff_tile,
        'annotations': ann_req,
    }
    if is_blueprint_overlay:
        try:
            bp_loaded = load_project_blueprint(
                tools.state.database,
                tools.state.artifacts,
                tools.project_id,
                blueprint_ref=args.annotations.blueprint_ref,
            )
        except ValueError as exc:
            raise ScopeError(
                'BLUEPRINT_NOT_FOUND',
                str(exc),
                'Check active project blueprints via GET /api/projects/{id}/blueprints or recalibrate.',
            ) from exc
        if bp_loaded is None:
            raise ScopeError(
                'BLUEPRINT_NOT_CALIBRATED',
                'No active calibrated project 3-view blueprint exists.',
                'Upload and calibrate a 3-view blueprint in the Blueprint dialog (or PUT /api/projects/{id}/blueprints) before calling vsp_render(view_preset="blueprint_overlay").',
            )
        cal_art, calibration, view_bytes = bp_loaded
        bp_derived = derive_calibration_metrics(
            calibration, view_bytes, target_unit=args.annotations.length_unit,
        )
        ann_req['view_preset'] = 'ortho_4view'
        if args.annotations.style is None:
            ann_req['style'] = 'shaded_wireframe'
        payload_req['alpha_bg'] = True
        payload_req['frame_bounds'] = {**bp_derived['blueprint_world_bounds'], 'mode': 'union'}

    receipt = tools.browser('render_views', payload_req, RenderReceipt)
    if receipt.snapshot_sha256 != source.content_hash or receipt.length_unit != args.annotations.length_unit:
        raise _invalid_host(detail='View source hash or units differ')
    if receipt.view_type != args.annotations.silhouette_view:
        raise _invalid_host(detail='Silhouette projection differs')
    data = tools._snapshot_bytes(receipt.image)
    mime, width, height = _image_info(data)
    if mime != 'image/png' or (width, height) != (receipt.width, receipt.height):
        raise _invalid_host(detail='Invalid engineering view PNG dimensions')

    blueprint_diff: dict[str, Any] | None = None
    bp_warnings: list[str] = []
    bp_cal_ref: str | None = None
    if is_blueprint_overlay and bp_loaded is not None:
        if not receipt.view_frames:
            raise _invalid_host(detail='blueprint_overlay requires view_frames from executor')
        cal_art, calibration, view_bytes = bp_loaded
        bp_cal_ref = cal_art.id
        data, blueprint_diff, bp_warnings = composite_blueprint_overlay(
            data,
            receipt.view_frames,
            calibration,
            view_bytes,
            args.annotations.length_unit,
            highlight_diff=bool(args.annotations.highlight_diff),
        )
        if bp_derived is not None:
            bp_warnings.extend(bp_derived.get('consistency', {}).get('warnings') or [])
        mime, width, height = _image_info(data)
        if mime != 'image/png':
            raise _invalid_host(detail='Blueprint overlay compositing produced invalid PNG')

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
    warnings = [*tile_warnings, *receipt.warnings, *bp_warnings][:16]
    eff_preset = (
        'custom_camera'
        if args.annotations.camera is not None and not args.annotations.silhouette_view
        else (args.annotations.view_preset or 'ortho_4view')
    )
    audit_flag_count = 0
    if isinstance(audit, dict):
        audit_flag_count += len(audit.get('detached_parts') or [])
        audit_flag_count += len(audit.get('asymmetry_warnings') or [])
    seam_d = receipt.seam_audit if isinstance(receipt.seam_audit, dict) else {}
    floating_count = seam_d.get('floating_seam_count')
    if isinstance(floating_count, int) and not isinstance(floating_count, bool):
        audit_flag_count += floating_count
    else:
        audit_flag_count += sum(
            1 for p in (seam_d.get('pairs') or [])
            if isinstance(p, dict) and p.get('status') in {'floating_seam', 'floating'}
        )
    check = visual_check(audit, ann_dump, seam_d)
    audit_flag_count += sum(issue['kind'] in {'unsupported_gear', 'invalid_bounds', 'degenerate_extents'}
                            for issue in check.get('issues', []))
    if check.get('assembly_count', 1) > 1:
        audit_flag_count += 1
    if needs_outline(getattr(getattr(tools, 'runtime', None), '_request_text', '')):
        check_outline_view(check, ann_dump, data)
    artifact = tools.save('engineering_views_png', data, {
        'visual_check': check,
        'source_ref': source.id, 'snapshot_sha256': source.content_hash, 'model_label': label,
        'annotations': ann_dump, 'name': 'engineering-views.png',
        'view_type': receipt.view_type, 'bounds': receipt.bounds, 'length_unit': receipt.length_unit,
        'audit_flag_count': audit_flag_count,
        **({'blueprint_calibration_ref': bp_cal_ref} if bp_cal_ref else {}),
    }, source.id)
    style_tag = (
        'silhouette'
        if args.annotations.silhouette_view
        else (ann_req.get('style') or args.annotations.style or 'shaded')
    )
    summary = (
        f"Rendered native {eff_preset} ({style_tag}) PNG for model '{label}' "
        f"(snapshot_ref={source.id}, sha={source.content_hash[:8]})"
    )
    flags: list[str] = []
    if check.get('next_action'):
        flags.append(check['next_action'])
    if blueprint_diff:
        if blueprint_diff.get('contour_confidence_low'):
            flags.append('blueprint contour_confidence=low (visual inspection advised)')
        else:
            p90 = blueprint_diff.get('worst_chamfer_p90_norm')
            diou = blueprint_diff.get('worst_datum_aligned_iou')
            if p90 is not None:
                flags.append(f"chamfer_p90={p90:.3f}")
            if diou is not None:
                flags.append(f"datum_iou={diou:.3f}")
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
        'visual_check': check,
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
        **({'blueprint_diff': blueprint_diff, 'blueprint_calibration_ref': bp_cal_ref} if blueprint_diff is not None else {}),
        'annotation_scope': 'CG/NP markers are supplied coordinates, not inferred stability or mass results.',
    }, effect='committed')
