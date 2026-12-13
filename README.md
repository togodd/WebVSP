<table width="100%">
<tr>
<td valign="middle" width="220">

<img width="200" height="200" alt="WebVSP" src="docs/images/webvsp-icon.png" />

</td>
<td valign="middle">

[OpenVSP](https://openvsp.org), NASA's parametric aircraft geometry tool, in a web browser.

**Open the upstream demo: https://mohammadadib.github.io/WebVSP/**

Nothing to install. OpenVSP and most of its functionality, compiled to WebAssembly, runs in a
browser tab that has WebGL2, WebAssembly and cross-origin isolation (see the limits below).

</td>
</tr>
</table>

<img width="2880" height="1728" alt="WebVSP screenshot" src="docs/images/screenshot-1.png" />
<img width="2880" height="1728" alt="WebVSP screenshot" src="docs/images/screenshot-2.png" />
<img width="2880" height="1728" alt="WebVSP screenshot" src="docs/images/screenshot-3.png" />
<img width="2880" height="1728" alt="WebVSP screenshot" src="docs/images/screenshot-4.png" />
<img width="2880" height="1728" alt="WebVSP split into four views" src="docs/images/screenshot-split-views.png" />


## What you get

- OpenVSP's screens, menus and analyses, including VSPAERO (multi-core OpenMP via the default Docker
  `vsp-worker` sidecar, or single-threaded WASM in browser-only standalone mode) with an interactive results viewer in the page.
- OpenVSP's plots with their axis numbers and the x / y under the mouse; scroll to zoom, drag to
  pan, double-click to reset.
- A 3D view with orbit, pan and zoom to the cursor, a view toolbar, numpad orthographic presets and
  orthographic or perspective views.
- Click to select, Shift- or Ctrl-click to select several, click on nothing to deselect.
- Move arrows on the selection, snapped to a 1-unit grid, with one undo per move.
- Three selectable viewport keymap profiles (`Studio` CAD-safe default, `OpenVSP Classic`, and
  `Blender` with `G`/`R`/`Shift+D`/`A`/`H`/`Z`/`X` selection shortcuts); open `?` (`Shortcuts`)
  to search bindings or switch profiles at any time.
- The desktop's selection boxes, cross sections, outlines, CG and other drawings.
- Files are copied into the tab's in-memory `/work` workspace; that workspace is restored from
  IndexedDB, and downloads are explicit. Tabs share the stored revision, so a second tab can turn
  read-only rather than overwrite another tab's committed files.

- Native parameter-level Undo / Redo (`Ctrl+Z` / `Ctrl+Shift+Z` / `Ctrl+Y`) backed directly by OpenVSP's `ParmMgr` stack without reloading `.vsp3`, paired with automatic structural/AI checkpoints in the History panel.
- Multi-project management (with export-before-archive/delete safety for any project), searchable thread management with Markdown export, and cross-device **Project Bundle (`.zip`)** export/import covering backend ledger/threads/artifacts and browser `/work` files.
- Full zero-AI **Engineering Deck**: Requirements & Mission editors (with inline spec editing, `load_cases`, and SI/Imperial unit input parsing), Constraint Envelope with persistent drag-point selection, 2D Parameter Sweep Carpet Plot, 2D Airfoil (NeuralFoil → Kulfan CST), Class II Weights (with per-component manual overrides, tailless/BWB & electric multi-rotor support) & FAR-23/25 V-n, 4-DOF Dynamics (MIL-F-8785C), IPOPT Pareto Tradeoff, and Cross-Configuration Conceptual Performance (GA, UAV, Transport/BWB, eVTOL, Glider, Helicopter/Multi-Rotor, Parallel Hybrid, and Supersonic with honest `Not Applicable` guards, structured Physics Fidelity & Validity Boundary disclosures, SVG/CSV export, and self-contained Review Package `.zip`).
- Desktop-grade 3D viewport & native FLTK workspace: live `ManageView` camera/COR/axis-length/text-size sync, `Background3D` textured reference image planes, WebGL PNG `Screenshot` capture (`Window → Screenshot` & `vsp.ScreenGrab`), 3D Ruler/Protractor axis-projection & `ClippingMgr` planes, 4-mode `1×1 / 1×2 / 2×1 / 2×2` viewport layouts, dual-pane horizontal/vertical FLTK dock splits, 5-field `.adb` aerodynamic viewer with unit conversion & fidelity disclosure, Starter Library (10 `.vsppart` + 5 procedural + 3 public `.vsp3` reference aircraft), dynamic Copilot parameter pinning (`PinParamPicker`), and live Copilot token/cost telemetry.
- Default Docker Compose deployment enables the hardened read-only Linux native `vsp-worker` sidecar (`read_only: true`, `cap_drop: [ALL]`, `1 GiB` LRU cache) for **STEP AP203 (`.stp`, Untrimmed & Split/Stitch)** CAD export and **multi-core OpenMP VSPAERO** (standalone browser-only GitHub Pages mode runs single-threaded WASM and falls back to IGES/STL/DegenGeom).

See [CHANGES.md](CHANGES.md) for everything WebVSP adds.

## Run locally with Docker

```sh
cp .env.example .env
cp agent/.env.example agent/.env
# Configure the provider in agent/.env; preserve any existing files and data.
mkdir -p agent/.data
docker compose up -d --build --wait
./deploy/docker/smoke.sh
```

Open `http://127.0.0.1:8090`. Set UID/GID in `.env` when the data directory owner differs from
1000:1000. Existing deployments should back up the complete Agent data directory before upgrading;
see the deployment guide below. GitHub Pages continues to support the standalone browser app.

## Build and develop

- [Docker deployment](deploy/docker/README.md): build and run the web app with the Agent service
  at `http://localhost:8090`.
- [agent/backend/README.md](agent/backend/README.md): run the Agent service directly for development.
- [web/README.md](web/README.md): building, running and deploying the web app.
- [web/wasm/README.md](web/wasm/README.md): the WebAssembly build of OpenVSP.
- [AGENTS.md](AGENTS.md): contributor safeguards. See the [state map](docs/architecture/map.md) for ownership.

To build desktop OpenVSP itself, see the
[OpenVSP repository](https://github.com/OpenVSP/OpenVSP) and its build instructions.

## Source and license

WebVSP is a fork of OpenVSP 3.55.0.
The upstream OpenVSP base is primarily in `src/` and `Libraries/`, with small browser changes;
`web/`, `agent/` and `deploy/` are WebVSP's own application, service and packaging layers. OpenVSP is available
under the NASA Open Source Agreement (NOSA) version 1.3; see [LICENSE](LICENSE).
