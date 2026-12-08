# OpenVSP 3.55.0 Native Parity Coverage Matrix (WebVSP Phase A · A1/A2/A3)

> **Authority**: Grounded directly in OpenVSP 3.55.0 source (`src/geom_core/Geom.h`, `Vehicle.cpp`, `AnalysisMgr.cpp`, `src/geom_api/APIDefines.h`, `src/gui_and_draw/ScreenMgr.cpp`, `ManageGeomScreen.cpp`, `ScreenBase.cpp`, `WebMirror.cpp`), `web/wasm/engine/`, `web/frontend/src/mirror/`, `web/frontend/src/viewport/`, and `agent/native_worker/`.
> **Status legend**: `Available` (full native parity), `Degraded` (usable with known mirror/render caveats), `Sidecar` (requires default `vsp-worker` native sidecar; browser WASM falls back or reports unavailable), `Unavailable` (no-op / desktop-only / external binary absent), `Unverified` (compiled in, awaiting interactive verification).
> **M2 Summary**: **Tier 1 `Degraded` = 0** (all 18 Tier 1 screens are `Available`, with STEP CAD handled via default `vsp-worker` sidecar).

---

## 1. Geometry Types (21 Concrete + 10 Embedded CustomScripts)

Source: [Geom.h](../../src/geom_core/Geom.h), [Vehicle.cpp](../../src/geom_core/Vehicle.cpp), [engine.cpp](../../web/wasm/engine/engine.cpp).

| Category | Geometry Types | WASM Mirror | Native Sidecar | Notes & Caveats |
| --- | --- | --- | --- | --- |
| **Core Fixed-Wing / Body (Tier 1)** | `WING` (`MS_WING`), `FUSELAGE`, `POD`, `STACK`, `PROP`, `BLANK` | `Available` | `Available` | Primary T1–T4 modeling types; full FLTK screen + 3D VSPM tessellation + `ParmMgr` undo. |
| **Secondary / Systems (Tier 2)** | `BODYOFREVOLUTION` (`BOR`), `ELLIPSOID`, `CONFORMAL`, `HINGE`, `GEAR`, `HUMAN`, `ROUTING`, `AUXILIARY`, `COBRA`, `CLONE` | `Available` | `Available` | All 10 have full native geom screens in `ManageGeomScreen`. |
| **Import / Mesh Concrete (Tier 2)** | `MESH`, `PT_CLOUD`, `WIRE_FRAME` | `Available` | `Available` | Created via `ImportFile` or `CompGeom`/meshing; VSPM preserves tag colors & feature lines. |
| **NGon Mesh (Tier 2)** | `NGON_MESH` | `Degraded` | `Degraded` | Renders in viewport; cannot round-trip through `.vsp3` (blocked in candidate apply per OpenVSP limitation). |
| **AngelScript Custom Geoms (Tier 2)** | `CUSTOM` + 10 embedded `.vsppart` (`Box`, `BoxGroup`, `Cone`, `Disk`, `Duct`, `OnOffExample`, `PodMan`, `Seat`, `SeatGroup`, `TransportFuse`) | `Available` | `Available` | Staged into `/CustomScripts/` on startup. Guarded live API writes reject `CUSTOM`/`AdvLink` models (`UNSAFE_SCRIPT_CONTEXT`) by design; FLTK mirror & `vsp_python` work normally. |

---

## 2. FLTK Native Screens (67 `GUI_VSP_SCREEN` + 22 `GUI_GEOM_SCREEN`)

Tier assignment is task-driven by frequency across core conceptual design workflows T1–T4 ([core-tasks-t1-t4.md](../ux/core-tasks-t1-t4.md)).

### Tier 1 — Core High-Frequency Screens (18 Screens, Daily Driver Path)

| Screen (`VSP_*` / `GUI_GEOM_SCREEN`) | Role in T1–T4 | Status | Known Caveats & Planned Fix |
| --- | --- | --- | --- |
| `VSP_MAIN_SCREEN` (MenuBar) | Global File/Edit/Model/Analysis/Window access | `Available` | Mirrored in `StudioTopbar`; `Ctrl+Z`/`Ctrl+Shift+Z` routed to unified `ParmMgr` undo/redo (M1 A4); `Window` One/Two/Four split views wired (M2 A3). |
| `VSP_MANAGE_GEOM_SCREEN` (Geom Browser) | Outliner sync, add/delete/pick/set | `Available` | Headless mirror synced with Studio Outliner; multi-window docking & split dock delivered in M2 A2; 3D box-select (`PickMany`) delivered in M2 B4. |
| `WingScreen`, `FuselageScreen`, `PodScreen`, `StackScreen`, `PropScreen`, `BlankScreen` | Primary geometry parameterization | `Available` | Docked in Right Wing `Params` tab (min width 448px); supports multi-window dock tabs & dual-window split view (M2 A2). |
| `VSP_VEH_SCREEN` (`Vehicle`) | Vehicle-level parms, units, BBox | `Available` | Docked when opened; project-level SI/Imperial display toggle added in M2 B5. |
| `VSP_XSEC_SCREEN` | Cross-section & airfoil editor | `Available` | Audited in `ScreenBase.cpp:7190-7236`: `XSecViewScreen` only emits `VSP_POINTS` and `VSP_LINES`, both fully rendered in `GlView` with pan/zoom. |
| `VSP_VSPAERO_SCREEN` | Manual browser VSPAERO VLM/Panel setup & launch | `Available` | Runs `vspaero.wasm` in isolated `program.worker.js` (single-threaded); multi-core via default `vsp-worker`. Full 5-field 3D `.adb` viewer restored in M2 B3. |
| `VSP_VSPAERO_PLOT_SCREEN` | Native `ResultsMgr` convergence & polar plots | `Available` | Upgraded in M2 A2 to inline themed `<svg>` (preserving true engineering curve hues without CSS `invert()` distortion and without modifying upstream `Ca_Canvas`) + native `WriteResultsCSVFile` CSV export. |
| `VSP_COMP_GEOM_SCREEN` | Wetted area & volume breakdown | `Available` | Full parity in WASM & Sidecar. |
| `VSP_MASS_PROP_SCREEN` | Solid/shell/point mass, CG & inertia | `Available` | Full parity in WASM & Sidecar. |
| `VSP_PARASITE_DRAG_SCREEN` | Component buildup $C_{D0}$ | `Available` | Full parity in WASM & Sidecar. |
| `VSP_EXPORT_SCREEN` + `STEP/IGES/STL/SplitStitch` Options | CAD & mesh handoff | `Sidecar` (STEP) / `Available` (rest) | STEP AP203 Untrimmed & Split/Stitch now available via Studio CAD Export modal → default `vsp-worker` (M1 A5); FLTK Export dialog STEP button remains disabled in WASM (`VSP_NO_STEP`). |
| `VSP_IMPORT_SCREEN` | Mesh/wire/v2/BEM import | `Available` | All 9 `IMPORT_TYPE` formats supported via `/work` upload dialog. |
| `VSP_SET_EDITOR_SCREEN` & `VSP_MODE_EDITOR_SCREEN` | Geometry sets & ModeMgr configs | `Available` | Full parity. |

### Tier 2 — Regular Engineering Screens (34 Screens + 16 Remaining Geom Editors)

| Screen Group | Screens | Status | Notes |
| --- | --- | --- | --- |
| **Remaining 15 Concrete Geom Editors + `MultTransScreen`** | `BOR`, `Ellipsoid`, `Conformal`, `Hinge`, `Gear`, `Human`, `Routing`, `Auxiliary`, `Cobra`, `Clone`, `Custom`, `Mesh`, `NGonMesh`, `PtCloud`, `Wire`, `Group Modifications` | `Available` | Native FLTK mirror works; `MultTransScreen` floats cleanly. |
| **Linking & Design Variables** | `VSP_PARM_LINK_SCREEN`, `VSP_ADV_LINK_SCREEN`, `VSP_ADV_LINK_VAR_RENAME_SCREEN`, `VSP_USER_PARM_SCREEN`, `VSP_DESIGN_VAR_SCREEN`, `VSP_VAR_PRESET_SCREEN`, `VSP_PARM_SCREEN` | `Available` | `AdvLinkScreen` uses `text_editor` widget; full AngelScript execution works in WASM. |
| **Secondary Analyses** | `VSP_WAVEDRAG_SCREEN`, `VSP_DEGEN_GEOM_SCREEN`, `VSP_PSLICE_SCREEN`, `VSP_PROJECTION_SCREEN`, `VSP_GEOMETRY_ANALYSIS_SCREEN`, `VSP_SURFACE_INTERSECTION_SCREEN` | `Available` | `WaveDrag` canvas shares M2 A2 inline themed `<svg>` + native CSV export; `SurfaceIntersection` STEP output uses Sidecar. |
| **Meshing & Structures** | `VSP_CFD_MESH_SCREEN`, `VSP_STRUCT_SCREEN`, `VSP_STRUCT_ASSEMBLY_SCREEN`, `VSP_FEA_PART_EDIT_SCREEN`, `VSP_FEA_XSEC_SCREEN`, `VSP_MATERIAL_EDIT_SCREEN` | `Available` (`FeaXSec` shaded tris `Degraded`; STEP output `Sidecar`) | CFD/FEA mesh generation works (single-thread default in WASM, multi-core via Sidecar); CalculiX solver binary is external/not bundled. |
| **Results & Attributes** | `VSP_RESULTS_VIEWER_SCREEN`, `VSP_ATTRIBUTE_EXPLORER_SCREEN`, `VSP_VEH_NOTES_SCREEN`, `VSP_FIT_MODEL_SCREEN`, `VSP_SNAP_TO_SCREEN`, `VSP_CURVE_EDIT_SCREEN` | `Available` (`Fl_Table` inline keyboard edit `Degraded`) | M2 A2 renders `Fl_Table`/`SpreadSheet<T>` via inline dark-themed `<svg>` and adds native `WriteResultsCSVFile` CSV export to `/work` or local download. |
| **Viewport Tools (Measure & Clipping)** | `VSP_MEASURE_SCREEN`, `VSP_CLIPPING_SCREEN` | `Available` | M2 A3 bridges 3D raycast surface/location picks into `ManageMeasureScreen::Set` + renders `VSP_RULER`/`VSP_PROBE`/`VSP_PROTRACTOR` overlays, and syncs live `ClippingMgr` X/Y/Z planes (`±`) into Three.js `clippingPlanes` (`localClippingEnabled = true`). |
| **Option & Auxiliary Export Screens** | `VSP_AIRFOIL_CURVES_EXPORT_SCREEN`, `VSP_AIRFOIL_POINTS_EXPORT_SCREEN`, `VSP_BEM_OPTIONS_SCREEN`, `VSP_DXF_OPTIONS_SCREEN`, `VSP_SVG_OPTIONS_SCREEN`, `VSP_EXPORT_CUSTOM_SCRIPT`, `VSP_CLONE_NAME_SUFFIX_SCREEN`, `VSP_PICK_SET_SCREEN` | `Available` | Standard FLTK dialogs mirrored cleanly. |

### Tier 3 — Low-Priority, Debug & Desktop-Only Screens (15 Screens)

| Screen | Status | Reason / Disposition |
| --- | --- | --- |
| `VSP_AERO_STRUCT_SCREEN` | `Unavailable` | Requires external `ccx` (CalculiX) + GUI-coupled `TransferLoads`/`ComputeStructure`; deferred to post-Phase-A exploration. |
| `VSP_VIEW_SCREEN`, `VSP_COR_SCREEN`, `VSP_LIGHTING_SCREEN`, `VSP_BACKGROUND3D_SCREEN`, `VSP_SCREENSHOT_SCREEN` | `Available` (Viewport-Synced) | M2 A3 syncs `LightMgr` directional lights, `ManageCORScreen` 3D COR picking & `view_normal` camera alignment, `Window` 1/2H/2V/4 layouts, `Background3DPlanes` reference planes (`viewport/Background3DPlanes.tsx`), and `ScreenshotBridge` WebGL PNG capture into `/work` (`viewport/PaneCanvas.tsx`) via `view_state`. |
| `VSP_BACKGROUND_SCREEN`, `VSP_BACKGROUND3D_PREVIEW_SCREEN`, `VSP_MANAGE_TEXTURE_SCREEN` | `Unavailable` | Target desktop OpenGL `MainGLWindow` 2D backdrop/preview/texture framebuffer (`gl_stub.c` no-op in WASM). |
| `VSP_SELECT_FILE_SCREEN` | `Available` (Bypassed) | Intercepted intentionally by `WebMirror::FileChooser` → browser `WorkspaceFileDialog` against `/work`. |
| `VSP_PREFERENCES_SCREEN` | `Unavailable` | Intentionally hidden in `Window.tsx` (desktop filesystem/OpenGL prefs). |
| `VSP_PARM_DEBUG_SCREEN`, `VSP_NERF_MANAGE_GEOM_SCREEN` | `Unavailable` / Debug | Developer diagnostic screens (`NERF` disabled upstream in `ScreenMgr.cpp:121`). |
| `VSP_IGES_STRUCTURE_OPTIONS_SCREEN`, `VSP_STEP_STRUCTURE_OPTIONS_SCREEN` | `Available` (IGES) / `Sidecar` (STEP) | Structure IGES works in WASM; Structure STEP uses `vsp-worker`. |

---

## 3. Native Analyses (22 Registered in `AnalysisMgr`)

| Analysis | Browser WASM | Default `vsp-worker` (OpenMP) | Notes |
| --- | --- | --- | --- |
| `CompGeom`, `MassProp`, `ParasiteDrag`, `WaveDrag`, `EmintonLord` | `Available` | `Available` | Verified bit-compatible geometry/mass/drag parity. |
| `VSPAERODegenGeom`, `VSPAEROComputeGeometry`, `VSPAEROSinglePoint`, `VSPAEROSweep`, `VSPAEROReadPreviousAnalysis`, `CpSlicer` | `Available` (1T) | `Available` (Multi-core OpenMP) | `vsp-worker` runs OpenMP multi-core `vspaero` with concurrency semaphore (`WEBVSP_NATIVE_MAX_CONCURRENCY=2`) & process-group timeout kill. |
| `BladeElement`, `DegenGeom`, `DegenGeomMesh`, `PlanarSlice`, `Projection`, `SurfacePatches`, `GeometryAnalysis` | `Available` | `Available` | Full parity. |
| `CfdMeshAnalysis`, `FeaMeshAnalysis`, `FeaMeshExport`, `SurfaceIntersection` | `Available` (no STEP) | `Available` (incl. STEP) | Large/dense meshes recommended on `vsp-worker` to stay clear of the 1.5 GB WASM32 heap ceiling. |

---

## 4. Import & Export Formats

| Direction | Formats | Browser WASM | Default `vsp-worker` | Notes |
| --- | --- | --- | --- | --- |
| **Import (9/9 + `.vsp3`)** | `.vsp3`, `STL`, `NASCART`, `CART3D_TRI`, `XSEC_MESH`, `PTS`, `V2`, `BEM`, `XSEC_WIRE`, `P3D_WIRE` | `Available` | `Available` | All 9 `IMPORT_TYPE` formats work in `/work`. |
| **Export — STEP AP203 (3)** | `EXPORT_STEP` (Untrimmed), `EXPORT_STEP_STITCH` (Split & Stitch B-Rep/Shell), `EXPORT_STEP_STRUCTURE` | `Unavailable` (`VSP_NO_STEP`) | `Available` (STEPCode AP203) | Verified `ISO-10303-21;` + `B_SPLINE_SURFACE_WITH_KNOTS` / `ADVANCED_FACE` in `vsp-worker` (M1 A5). Exposed with options dialog in Studio Export CAD modal. |
| **Export — IGES & Mesh (20)** | `IGES`, `IGES_STITCH`, `IGES_STRUCTURE`, `STL`, `OBJ`, `DXF`, `SVG`, `GMSH`, `CART3D`, `PLOT3D`, `VSPGEOM`, `NASCART`, `POVRAY`, `X3D`, `XSEC`, `FACET`, `PMARC`, `BEM`, `SELIG_AIRFOIL`, `BEZIER_AIRFOIL` | `Available` | `Available` | Graceful fallback to isolated browser WASM when `vsp-worker` is unreachable. |
| **Export — Unimplemented Upstream (4)** | `EXPORT_FELISA`, `EXPORT_AWAVE`, `EXPORT_VORXSEC`, `EXPORT_XSECGEOM` | `Unavailable` | `Unavailable` | Stubbed/unimplemented in upstream OpenVSP 3.55.0. |

---

## 5. FLTK Widget Mirror Coverage (`WebMirror.cpp` → `Widgets.tsx`)

| Widget Kinds | Status | Details |
| --- | --- | --- |
| `group`, `subwindow`, `tabs`, `scroll`, `box`, `progress`, `button`, `repeat`, `light`, `check`, `round`, `input`, `output`, `slider`, `value_slider`, `scrollbar`, `counter`, `choice`, `menubutton`, `input_choice`, `menubar`, `text_display`, `text_editor`, `terminal`, `tree`, `browser`, `check_browser`, `roller`, `dial` | `Available` | 29/33 emitted kinds fully interactive (`roller` & `dial` drag widgets delivered in M2 A2). |
| `canvas` (`Vsp_Canvas` / `Ca_Axis_`), `gl` (`VspSubGlWindow`) | `Available` | M2 A2 upgrades `canvas` plots to inline themed `<svg>` with true engineering curve colors (zero CSS `invert()`) and native `WriteResultsCSVFile` CSV export; `gl` renders `XSecViewScreen` lines/points with pan/zoom. |
| `table` (`Fl_Table` / `SpreadSheet<T>`) | `Degraded` | M2 A2 upgrades SVG table rendering to dark Studio chrome without CSS `invert()`; inline keyboard cell editing remains SVG-click routed. |
| `Fl_Color_Chooser` hue/val boxes | `Unavailable` | Desktop-only sub-widget fallback; geometry colors are editable via standard RGB sliders/inputs. |
