# Calibrated 3-View Blueprint Alignment Workflow

Use this reference whenever the user has uploaded and calibrated project 3-view blueprints (indicated by `<live_ui_context>` `blueprints.active == true` or explicit user request to match reference 3-views).

## 1. Authoritative Project Blueprint Asset
- Project blueprints are stored once via the UI **Blueprint** calibration modal (`/api/projects/{project_id}/blueprints`) and drive BOTH the 3D viewport (`Background3DPlanes`) and backend rendering/vision tools.
- Standard canonical orthographic axes (`uv_space="oriented_crop"`):
  - `top_ortho` ↔ OpenVSP `VIEW_TOP` (`+Y` right, `-X` nose up)
  - `side_ortho` ↔ OpenVSP `VIEW_LEFT` (`+X` right, `+Z` up)
  - `front_ortho` ↔ OpenVSP `VIEW_FRONT` (`-Y` right, `+Z` up)
- Unit conversions (`m <-> ft`) between blueprint calibration units and OpenVSP model units are handled automatically.

## 2. Iterative Blueprint Overlay Visual Alignment Loop
1. **Stage 1 — Coarse Envelope First**: Build the primary fuselage/wing/tail skeleton in one `run_python(runtime="vsp")` script. Even when only the fuselage exists, `blueprint_overlay` automatically uses `frame_bounds(mode="union")` so the full blueprint wingspan and tail are NEVER cropped.
2. **World-Aligned Overlay Inspection**:
   ```python
   vsp_render(
       snapshot_ref=cand_ref,
       length_unit="m",
       view_preset="blueprint_overlay",
       blueprint_ref="active",
       style="shaded_wireframe",   # or "xray" to inspect internal ducts/wing root
       highlight_diff=False,       # set True to tint blueprint-only red / CAD-only blue
       exclude_geoms=["Packaging"],
   )
   ```
   - Inspect BOTH the returned overlay PNG (remember up to `K=2` renders stay in context with explicit `[BEFORE-EDIT / STALE]` vs `[AFTER-EDIT / CURRENT]` tags after edits!) AND the deterministic `blueprint_diff` receipt (`worst_chamfer_p90_norm`, `worst_datum_aligned_iou`, per-view `scale_error_frac`, `station_deltas`, `contour_confidence`).
3. **Convergence Targets & Non-Blocking Guard**:
   - **Engineering line-art blueprints**: `chamfer_p90_norm <= 0.025` AND `scale_error_frac <= 0.02`.
   - **Filled silhouettes**: `silhouette_iou >= 0.94` AND `scale_error_frac <= 0.02`.
   - **Open-contour leak guard**: If a line-art blueprint has an open perimeter gap (`contour_confidence == "low"`), distorted IoU is disabled (`datum_aligned_iou = None`) and `vsp_analyze` is **NOT** hard-blocked — rely directly on the crisp `blueprint_overlay` visual comparison and `chamfer_p90_norm` / human judgment.
5. **Refine & Close Physics**: Consolidate fuselage skinning/loft stations, LERX/wing sweep/dihedral, canopy profile, and intake/nozzle placement across 2–4 clean rebuilds until every orthographic view tracks the blueprint tightly, then proceed to `detail_4view` + `vsp_analyze` closure.
