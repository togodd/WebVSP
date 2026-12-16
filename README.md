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

- Native parameter-level Undo / Redo (`Ctrl+Z` / `Ctrl+Shift+Z` / `Ctrl+Y`) backed by OpenVSP's `ParmMgr` stack, paired with workspace history checkpoints.
- Multi-project management, searchable Copilot threads with Markdown export, and `.zip` Project Bundle export/import across backend records and browser `/work` files.
- Non-AI Engineering Deck covering requirements and mission editing, constraint envelopes, 2D parameter sweeps, 2D airfoils (NeuralFoil to Kulfan CST), Class II weights and FAR-23/25 V-n envelopes, 4-DOF MIL-F-8785C dynamics, IPOPT Pareto tradeoffs, and multi-configuration performance with SVG/CSV and review-package export.
- Desktop-grade 3D viewport and FLTK mirror: `ManageView`, `Background3D` reference planes, WebGL screenshot capture, 3D measure/clipping tools, 1/2/4-pane split layouts, 5-field `.adb` viewer, Starter Library, and Copilot parameter pinning (`PinParamPicker`).
- Default Docker Compose stack runs `web`, `agent`, and the read-only Linux native `vsp-worker` sidecar for STEP AP203 CAD export and multi-core OpenMP VSPAERO (standalone browser mode falls back to single-threaded WASM and IGES/STL/DegenGeom).

See [CHANGES.md](CHANGES.md) for everything WebVSP adds.

## Run locally with Docker

```sh
docker compose up -d --build --wait
./deploy/docker/smoke.sh
```

Open `http://127.0.0.1:8090` with zero required `.env` setup. Configure company private models (`DeepSeek V4`, `Qwen 3.8`, vLLM/SGLang) directly in the browser under **Settings -> Model Providers**. For air-gapped `linux/arm64` container cloud `.tar.gz` packaging, Win7 Chrome 109 intranet Nginx setup, Windows Docker Desktop scripts, and the optional native `vsp-worker` sidecar, see [deploy/docker/README.md](deploy/docker/README.md).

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
