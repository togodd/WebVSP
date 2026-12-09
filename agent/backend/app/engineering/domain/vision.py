"""Per-image observations and bounded, appearance-only comparison evidence."""
from typing import Annotated, Literal

from pydantic import Field, model_validator

from . import Digest as SHA
from . import Nonnegative, Positive, Strict

UV = Annotated[list[Annotated[float, Field(ge=0, le=1)]], Field(min_length=2, max_length=2)]
OrthoView = Literal['top_ortho', 'side_ortho', 'front_ortho']


class ScaleAnchor(Strict):
    point_a_uv: UV
    point_b_uv: UV
    axis: Literal['length', 'span', 'height', 'diameter', 'chord']
    value_m: Positive | None = None
    source: Literal['user_dimension', 'three_view_bar', 'two_point_annotation', 'existing_vsp3', 'multi_view_calibrated']
    confirmed_by_human: bool = False

    @model_validator(mode='after')
    def distinct_points(self):
        if self.point_a_uv == self.point_b_uv:
            raise ValueError('Scale anchor requires two distinct image points')
        if self.confirmed_by_human and self.value_m is None:
            raise ValueError('Confirmed anchor requires a metric value')
        return self


class ReferenceImageObservation(Strict):
    attachment_id: str = Field(min_length=1, max_length=128)
    view_type: Literal['top_ortho', 'side_ortho', 'front_ortho', 'three_view_sheet', 'perspective_photo', 'sketch']
    camera_assumptions: str = Field(min_length=1, max_length=300)
    landmarks_uv: dict[str, UV] = Field(default_factory=dict)
    scale_anchors: list[ScaleAnchor] = Field(default_factory=list)
    alignment_transform: dict[str, float] = Field(default_factory=dict)
    measurement_uncertainty: dict[str, Nonnegative] = Field(default_factory=dict)

    @model_validator(mode='after')
    def valid_crop(self):
        allowed = {'crop_left', 'crop_top', 'crop_right', 'crop_bottom', 'rotation_deg', 'flip_x', 'flip_y'}
        if self.alignment_transform.keys() - allowed:
            raise ValueError('Unknown alignment transform')
        for axis in ('x', 'y'):
            if self.alignment_transform.get('flip_' + axis, 0) not in (0, 1):
                raise ValueError('flip must be 0 or 1')
        for low, high in [('left', 'right'), ('top', 'bottom')]:
            a = self.alignment_transform.get('crop_' + low, 0)
            b = self.alignment_transform.get('crop_' + high, 1)
            if not 0 <= a < b <= 1:
                raise ValueError('Crop bounds require 0 <= low < high <= 1')
        return self


class ReferenceVisualSpec(Strict):
    images: list[ReferenceImageObservation] = Field(min_length=1, max_length=8)
    scale_status: Literal['confirmed_metric', 'assumed_metric', 'unscaled_proportional']
    normalized_geometry: dict[str, float] = Field(default_factory=dict)
    visible_features: list[str] = Field(default_factory=list)
    suggested_traits: list[str] = Field(default_factory=list)
    semantic_confidence: dict[str, Literal['high', 'medium', 'low']] = Field(default_factory=dict)
    human_confirmed_fields: list[str] = Field(default_factory=list)
    unobservable_items: list[str] = Field(default_factory=list)

    @model_validator(mode='after')
    def scale_and_image_identity(self):
        if len({image.attachment_id for image in self.images}) != len(self.images):
            raise ValueError('Each image observation must have a unique attachment_id')
        anchors = [a for image in self.images for a in image.scale_anchors if a.value_m is not None]
        if self.scale_status != 'unscaled_proportional' and not anchors:
            raise ValueError('Metric scale requires a dimensional anchor')
        if self.scale_status == 'confirmed_metric' and not all(a.confirmed_by_human for a in anchors):
            raise ValueError('Metric anchors require human confirmation')
        return self


class PerViewVisualDiff(Strict):
    attachment_id: str
    view_type: Literal['top_ortho', 'side_ortho', 'front_ortho', 'perspective_matched']
    silhouette_iou: float = Field(ge=0, le=1)
    scale_error_frac: Nonnegative | None = None
    proportion_deltas: dict[str, float] = Field(default_factory=dict)
    overlay_artifact_ref: str | None = None
    image_kind_used: Literal['silhouette', 'line_art'] | None = None
    contour_confidence: Literal['high', 'medium', 'low'] | None = None
    chamfer_median_norm: Nonnegative | None = None
    chamfer_p90_norm: Nonnegative | None = None
    datum_aligned_iou: float | None = Field(default=None, ge=0, le=1)
    station_deltas: dict[str, float] = Field(default_factory=dict)


class VisualDiffReport(Strict):
    iteration: int = Field(ge=1, le=10)
    budget_limit: int = Field(default=6, ge=1, le=10)
    snapshot_sha256: SHA
    render_artifact_ref: str
    views: list[PerViewVisualDiff] = Field(min_length=1)
    geometry_confidence: Literal['high', 'medium', 'low']
    recommended_edits: list[str] = Field(default_factory=list)
    converged: bool = False
    stop_reason: Literal['converged', 'budget_exhausted_best_kept', 'no_improvement', 'in_progress']
    contour_confidence_low: bool = False
    user_override: bool = False
