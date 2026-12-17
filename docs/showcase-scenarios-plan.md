# WebVSP 三机型深度人机协同展示场景与全栈根因优化计划

本文档基于对 WebVSP 全栈代码（OpenVSP 3.55 WASM/FLTK 原生镜像界面、Three.js 3D 视口、人机协同桥接层、`vspkit` 参数化建模层、Native Sidecar 求解/渲染审计、`aerolib` 气动/重量/任务栈以及 E2E 基础设施）的深入源码调研与原生容器实测，制定面向 **F-16-like**、**J-20-like**、**V-BAT-like** 三款标志性飞行器的**深度人机混合交互展示方案**与**通用根因修复路线**。

---

## 1. 核心目标与工程原则

### 1.1 展示与打磨目标

不是让 Agent 单独“一键吐图”，而是完整拉通 **工程师原生 CAD 精修 ↔ 3D 视口/气动可视化 ↔ AI Agent 协同设计/分析** 的真实工作流，通过三款跨谱系高难度构型压力测试并打磨 WebVSP 全栈能力：

| 机型 | 谱系与工程定位 | 几何与构型特征 | 重点覆盖的原生 WebVSP 功能 | 重点覆盖的 Agent 协同与物理能力 |
| --- | --- | --- | --- | --- |
| **F-16-like** | 四代单发超声速敏捷战斗机 | 翼身融合前机身、LERX 边条 + 40° 切尖三角翼（`NACA 64A204`）、机翼前缘机动襟翼/襟副翼、翼尖导弹挂轨、水泡座舱与背脊、机腹附面层隔道 S 弯进气道、全动水平尾翼、高单垂尾 + 双腹鳍、尾喷管 | 4 视图布局、3D SubSurface 舵面可视化、原生 `WingScreen` 手改后掠/边条、`PinParamPicker` 参数锁定、原生 `WaveDragScreen` 面积律 $A(x)$ 曲线、`.adb` 3D $C_p$ 云图、`CadExportModal` STEP AP203 | `manual_edit_diff` 增量感知与锁参保护、冲突审批 3D 预览与 `Live/Overlay/Candidate` 对比、亚声速 VSPAERO + 超声速 `WaveDrag` (`M=1.6`) 混合域 `buildup`、放宽静稳定性（RSS）诚实表达与全动平尾配平 |
| **J-20-like** | 五代隐身鸭式双发超声速战斗机 | 菱形棱边隐身机头/前机身（`EditCurve`/`GeneralFuse` + `C0` 棱脊）、隐身座舱、双侧 DSI 鼓包斜切进气道、近距耦合上反全动鸭翼 + LERX + 切尖三角主翼、外倾全动双垂尾 + 双腹鳍、双锯齿（Chevron）喷口、机身内埋主/侧弹舱与油箱 | 原生 `FuselageScreen`（`EditCurve` 隐身截面）、`ClippingScreen` 六向剖切 + 视口 `X-Ray` 透视内埋舱、原生 `Model → Variable Presets` 姿态/构型切换、`Pin Compare Overlay` 多方案叠影对比、Design Review Package `.zip` | 隐身棱边 + 锯齿喷口 + 内埋弹舱建模、审批**带理由驳回重定向**迭代、近距耦合鸭翼-主翼 `.adb` 3D $\Delta C_p$ 场、`WaveDrag` (`M=1.8–2.0`) + `section_sheet(sears_haack)` 超声速面积律诊治、X-Ray 舱室包络与 `seam_audit` |
| **V-BAT-like** | 涵道风扇尾座式 VTOL 无人机 | 细长流线机身 + 内埋电池/航电/载荷舱、高展弦比巡航机翼（`SD7037`/`MH32`）、机尾涵道风扇（`BOR` 环翼扩张罩 + 同轴四叶桨 + 中心电机整流罩 + 4 径向支板）、4 向十字滑流推力矢量舵面、尾座着陆滑橇、姿态变换铰链（`HINGE`） | `StarterLibraryModal` 组件库起步 + 翼型应用、原生 `VarPreset` / `HingeScreen` 实现 **90° 竖直悬停 ↔ 0° 水平巡航**实时 3D 关节联动、`MoveGizmo` 细步长平移内埋电池调重心、`AeroPerformancePane` 过期提醒与包线重算、`Save as Component` 沉淀涵道动力尾段组件、Project Bundle `.zip` 导出/重导 | 涵道扩张比 $A_e/A_{\min}$ 与叶尖间隙校核、单 `SS_CONTROL` 绑定俯仰/偏航/滚转三组滑流舵、诚实分层（巡航原生 VSPAERO `verified` + 涵道悬停/滑流舵抗风抬头权威度 `exploratory`）、感知原生电池移位后自动重算 CG/静稳与配平 |

### 1.2 硬性工程约束（继承 [AGENTS.md](../AGENTS.md)）

1. **根因优先、绝对通用**：所有修复针对通用几何/求解/界面/协同根因，**严禁**写死 F-16/J-20/V-BAT 机型分支、自然语言关键词路由或演示特判。
2. **原生镜像忠实原则**：保持 OpenVSP 原生 Screen 与参数模型语义，修补浏览器端适配缺口（如 SubSurface 线、材质着色、Background3D、gizmo 吸附），不另造割裂的伪原生 UI。
3. **不伪造工程结论**：明确区分原生求解（`verified`）与概念估算（`exploratory`）；亚声速 VLM 不冒充超声速涡升力，放宽静稳定性（RSS）如实报告 `SM < 0` 与可控性边界而非强判失败或伪造稳定；所有交付的 `.vsp3` / `.stp` 必须经独立干净 WASM 或原生 OpenVSP 重开核验。
4. **严格数据隔离**：所有自动化与迭代实验均在一次性 `[SHOWCASE-*]` 项目内执行，绝不修改或覆盖线上现有用户项目（`6c210757af06`）、网关配置或 `uav-icd`（`8080`）；兼容 Win7 Chrome 109 与公开 HTTP / `.vsp3` 契约。

---

## 2. 源码深度调研结论：已定位的通用根因问题清单

通过三路代码审计与 OpenVSP 3.55.0 容器实测，我们在进入实战前已锁定以下 **21 项高影响通用根因 Bug 与关键缺口**（全部精确到 `file:line`，按影响严重度分层）：

### 2.1 P0 — 实战必撞的功能阻塞与物理错误（Wave 1 优先根治）

| ID | 模块与位置 | 根因描述 | 受影响场景 | 通用根因修复方向 |
| --- | --- | --- | --- | --- |
| **G1** | [buildup.py](../agent/backend/app/agent3/analysis/buildup.py) `:220-254`<br>[service.py](../agent/backend/app/agent3/ledger/service.py) `:213-224`<br>[performance.py](../agent/backend/app/engineering/performance.py) `:272-278`<br>[analysis_options.py](../agent/backend/app/agent3/design/analysis_options.py) `:554,955` | **跨/超声速 `WaveDrag` + 亚声速 `vspaero_sweep` 死锁**：VSPAERO 在 $M \ge 1.0$ 会中止并引导用户跑亚声速 sweep（$M \le 0.90$）+ 超声速 `wave_drag`（$M > 1.0$）；但同一快照上 `ledger/service.py` 自动绑定全部 5 类证据，`buildup.py:225` 因 `flow["mach"] <= 1` 或 `wave_mach != flow["mach"]` 直接 `ValueError` 崩溃；且 `performance.py:274` 错把 sweep Mach 当成 `buildup_wave_mach`。 | F-16、J-20（全部超声速构型） | 在 `buildup()` 与 `ledger` 中显式支持**跨工况混合证据**：保留亚声速 `sweep` 工况的同时，独立记录 `wave_drag_mach` 与原生 `CDWave`（并标注跨工况适用边界），仅在 `flow["mach"] > 1.0` 时校验两者马赫一致；`performance.py` 优先读取 `wave_drag_mach` 喂给超声速性能包线。 |
| **G2** | [vspkit_airfoil_presets.py](../web/frontend/src/python/python/vspkit_airfoil_presets.py) `:2387-2492`<br>[vspkit_airfoil.py](../web/frontend/src/python/python/vspkit_airfoil.py) `:122-140,172` | **`biconvex_04`/`biconvex_06` 翼型预设畸变**：两者存储的 CST 权重 `[0.08, 0, ...]` 实际生成最大厚度仅 `0.0238`（位于 `x=0.054`）、`x >= 0.85` 厚度塌陷为 0 的钝头泪滴，导致调用 `"biconvex_04"` 静默得到错误截面而非原生 `XS_BICONVEX`；且 `XS_WEDGE` 未暴露 `ThickLoc`/`SymmThick` 参数。 | F-16、J-20（超声速薄翼/尾翼） | 将 `biconvex_*` 预设改为原生 `XS_BICONVEX` 解析定义并修复 `preview_xy`；`set_airfoil` 兼容 `thickness`/`tc` 别名，并为 `XS_WEDGE` 透出 `thick_loc`/`symm_thick`/`flat_up`/`flat_low`。 |
| **G3** | [vspkit_aero.py](../web/frontend/src/python/python/vspkit_aero.py) `:44-126`<br>[ops_vspaero.py](../agent/native_worker/ops_vspaero.py) `:436-459` | **全动舵面、前缘襟翼与多轴共享舵面受阻**：(1) `add_control_surface` 强拒 `chord_frac=1.0`，无法建全动平尾/鸭翼/全动双垂尾；(2) 无 `LE_Flag` / `Length_C_End` 参数；(3) 对同一轴对称舵面（V-BAT 4 向滑流舵）绑定 Pitch/Yaw/Roll 三组会无条件创建 **3 个重叠重复 `SS_CONTROL`**；(4) `-trim` 自动识别漏掉 `"stabilator"`/`"stab"`。 | F-16、J-20、V-BAT | 放开 `0 < chord_frac <= 1.0`；补齐 `le_flag` 与 `chord_frac_end`；支持传入 `subsurf_id` 或 `reuse_subsurf=True` 在多个 `ControlSurfaceGroup` 间共享同一 `SS_CONTROL` 且不覆盖已有组名；`ops_vspaero.py` `pitch_exact` 补齐 `"stabilator"`/`"stab"`。 |
| **G4** | [vspkit_catalog.py](../web/frontend/src/python/python/vspkit_catalog.py) `:606-649` | **`add_s_duct_inlet` 机腹进气道弯折反向与出口回落**：`kind="chin"` 时 `offset = vertical_offset * -1` 导致进气道向机身下方弯曲远离核心机；`offsets` 尾段回落到 `0.45 * offset`；硬编码 `ellipse` 且不支持横向 Y 收口或唇口斜切角 `ry/rz`。 | F-16（机腹进气）、J-20（侧置 DSI） | 修正 `chin`（向上 `+Z` 汇入）与 `dorsal`（向下 `-Z` 汇入）符号及单调收口曲线（末端 `1.0`）；支持自定义截面形状（如 `rounded_rect`/`super_ellipse`）、横向 `lateral_offset` 与 `lip_scarf_deg`（通用支持单发机腹/双发侧置 S 弯与 DSI 唇口）。 |
| **G5** | [render_audit.py](../agent/native_worker/render_audit.py) `:140-151,490-516`<br>[ops_render.py](../agent/native_worker/ops_render.py) `:206` | **`seam_audit` 对称件误报假断脱**：三角形相交采样使用整机合并 AABB 而非最近 per-copy `surface_boxes` 对，对称成对部件（翼尖挂轨、双垂尾、腹鳍、4 向舵面）重叠盒跨整机展长，撑爆 `limit=512` 导致漏检真实接触；对称内部舱室包络检测取 `Y=0` 中点误判；`audit_level="fast"` 超过 36 个部件静默跳过 `seam_audit`；尾喷管/涵道轴向延伸触发 `envelope_overhangs` 误报。 | F-16、J-20、V-BAT | 改为遍历最近 per-copy `surface_boxes` 对做三角形相交采样；对称内部舱室改为逐 copy 质心射线检测；合理提高 `fast` 上限或返回显式跳过原因；区分合法轴向推进/尾翼延伸与异常几何悬挑。 |
| **G6** | [vspkit_assemblies.py](../web/frontend/src/python/python/vspkit_assemblies.py) `:165,196,331,448`<br>[vspkit_components.py](../web/frontend/src/python/python/vspkit_components.py) `:947,997-998,1179-1183` | **建模原语确定性 Bug 集**：(1) `add_packaging_bay:331` 漏传 `parent=parent`，内埋弹舱/电池舱未挂接父机身；(2) `add_loft_body` `edit_curve` 强制 `SetXSecWidthHeight` 拉伸原始隐身菱形顶点坐标且截面数硬上限 32；(3) `add_tail_assembly` 质心错用 `sweep_deg` 且 `_stored_mass_cg_readback` 旋转对称掩码常数写错（`1,2,3` vs `8,16,32`）；(4) 容器实测确认 `add_wing_panels`/`add_tail_assembly`/`finalize_aircraft` 存在 `FindParm::Can't Find Parm Span XSec_3` 与 `ControlSurfaceGroup` Gain 噪声错误。 | F-16、J-20、V-BAT | 逐一精准修复上述 4 处参数/挂接/缩放/掩码与越界 `FindParm` 根因（`edit_curve` 允许省略 `width`/`height` 保持原顶点真实尺寸，截面数上限对齐 `add_fuselage` 的 64）。 |
| **G7** | [class2_weights.py](../agent/backend/app/engineering/class2_weights.py) `:71-84,176,183`<br>[taxonomy.py](../agent/backend/app/engineering/taxonomy.py) `:282-293`<br>[performance.py](../agent/backend/app/engineering/performance.py) `:238-242`<br>[sizing.py](../agent/backend/app/engineering/sizing.py) `:137-153`<br>[sizing_mission.py](../agent/backend/app/engineering/sizing_mission.py) `:409,422` | **`aerolib` 战斗机与涵道尾座物理 Bug**：(1) `tailsitter_wing` 默认叠加幽灵平尾+垂尾重量；(2) `uav` + `tailsitter_ducted` 传入 `power_sl_kw` 时被固定翼起飞滑跑公式覆盖 `thrust_sl_n`；(3) `al.screen()` 悬停约束忽略 `shroud_augmentation`；(4) `sizing_mission.py` 超声速冲刺段错用亚声速 $k_{\text{ind}}$ 与固定单值 `cd_wave`；(5) `class2_weights` 超声速机身未区分宽/深且垂尾误用主翼后掠。 | F-16、J-20、V-BAT | 修正无尾/涵道尾座尾翼判据与静态推力/涵道增益传递；超声速任务段按马赫数调用超声速 $K(M)$ 与分马赫波阻模型；修正超声速机身宽高与垂尾后掠输入；为放宽静稳（RSS）构型在动力学报告中增加 `T2` 倍幅时间与飞控需求说明而非一刀切标错。 |
| **G8** | [candidateApply.ts](../web/frontend/src/agent/candidateApply.ts) `:192`<br>[designBridge.ts](../web/frontend/src/agent/designBridge.ts) `:301-312`<br>[PinParamPicker.tsx](../web/frontend/src/features/copilot/PinParamPicker.tsx) `:169,174`<br>[RuntimeCards.tsx](../web/frontend/src/features/copilot/RuntimeCards.tsx) `:187,314,491`<br>[selectStudioState.ts](../web/frontend/src/domain/projection/selectStudioState.ts) `:174,278-294,391`<br>[AeroPerformancePane.tsx](../web/frontend/src/features/engineering-deck/AeroPerformancePane.tsx) `:129-132,176`<br>[programHost.ts](../web/frontend/src/shell/programHost.ts) `:30-32` | **人机协同与气动面板 5 处高危前端 Bug**：(1) 首次 `apply_live` 与 `Save & Open` 未调用 `rebindPinnedEpoch`，导致用户锁定的参数被静默清空；(2) `PinParamPicker` 读过期的 Outliner `selectedId` 而非 3D `tree.active`，且滑块拖动因 `valuesRev` 高频重查；(3) 审批 3D 预览隐藏了 `Live/Overlay/Candidate` 切换，`pinned_conflicts` 隐藏「3D 预览」，非 `advlink` 预览缺少关闭按钮，点击 Diff 项不触发相机 Fit；(4) 未保存模型运行原生 VSPAERO 后 `programHost.ts` 置空 `modelVersion`，锁死 `AeroPerformancePane` 极曲线绘制；(5) `AeroPerformancePane` 直接把模型原始单位的 `liveSref` 当作 `m²` 传给后端。 | 全部 3 款机型的人机协同流程 | 无条件在合法模型演进路径中 `rebindPinnedEpoch`；统一 3D/Outliner 选中源并去除 `valuesRev` 依赖；审批态预览放开对比切换、冲突审批保留 3D 预览、预览态统一提供关闭与正确相机聚焦；未保存模型使用内容指纹/epoch 对齐 `.polar` 并在调用性能接口前按当前单位系换算 `Sref`。 |

---

### 2.2 P1 — 原生 WebVSP 视口质感、建模手感与协同体验升级（Wave 2 落地）

| ID | 模块与位置 | 现状与问题 | 通用改进方案 |
| --- | --- | --- | --- |
| **U1** | [WebMirror.cpp](../src/gui_and_draw/WebMirror.cpp) `:1405-1413`<br>[VSP_Geom_API.cpp](../src/geom_api/VSP_Geom_API.cpp) `:3863`<br>[Overlay.tsx](../web/frontend/src/viewport/Overlay.tsx) | **3D 视口不显示 SubSurface 边界线**：原生 `SubSurface::UpdateDrawObjs` 生成 `<id>_ss_line`，但浏览器镜像桥接未转发，导致机翼舵面（襟翼/副翼/全动尾翼/进气口面）在 3D 中完全不可见。 | 在 WASM 引擎镜像通道导出可见 Geom 的 SubSurface 折线（遵循原生 `Sub` 显隐开关），由 Three.js 视口叠加渲染（高亮清晰区隔舵面与流道边界）。 |
| **U2** | [GeomMesh.tsx](../web/frontend/src/viewport/GeomMesh.tsx) `:15-24,287-315` | **全局全灰着色 & 消隐色不匹配**：引擎已发送 `GeomNode.color` 且原生 `MaterialEditScreen` 存活，但 `GeomMesh` 强制全灰 `#a6a6a6`；`hidden` 模式遮挡色 `#161616` 与画布 `#0b0e13` 不一致，多部件与内埋舱缺乏视觉层次。 | 尊重引擎传回的 `GeomNode.color` / 材质色（默认保持优雅中性色，支持在原生材质面板调色及 X-Ray 下清晰区分内外舱）；消隐色与背景严格对齐 `#0b0e13`。 |
| **U3** | [MoveGizmo.tsx](../web/frontend/src/viewport/MoveGizmo.tsx) `:12,91` | **3D 移动手柄硬编码 1.0 单位吸附**：拖动 V-BAT 亚米级电池/涵道部件一次跳 1 米，无法微调。 | 默认自由连续拖拽，仅按住 `Ctrl` 时启用按模型包围盒尺度自适应的吸附步长（与 `G`/`R` 模态交互保持一致）。 |
| **U4** | [GeomTreeList.tsx](../web/frontend/src/features/outliner/GeomTreeList.tsx) `:197-207,301`<br>[Window.tsx](../web/frontend/src/mirror/Window.tsx) `:64-65`<br>[WebMirror.cpp](../src/gui_and_draw/WebMirror.cpp) `:1815-1820`<br>[Custom.tsx](../web/frontend/src/mirror/Custom.tsx) `:28-36,83-105` | **原生 Outliner / 弹窗 / 2D 曲线编辑器手感瑕疵**：(1) 眼睛图标改写多选并强行打开 Inspector；(2) `FloatingWindow` 初始位置压在左侧 AI/Inspector 栏上；(3) `PCurveEditor` 拖拽受 250ms 缓存限制卡成 4Hz；(4) `EditCurve` 滚轮穿透滚动侧栏且忽略虚线 `o.dash`。 | 显隐改走原生 `tree_icon` 且同步 3D 选中态；弹窗默认居中于 3D 视口区；`FL_DRAG` 实时失效 `PCurveEditor` SVG 缓存；`EditCurve` 阻止滚轮穿透并渲染 `strokeDasharray`。 |
| **U5** | [wasmEngine.ts](../web/frontend/src/api/wasmEngine.ts) `:675-820`<br>[StudioViewport.tsx](../web/frontend/src/features/viewport/StudioViewport.tsx)<br>[CadExportModal.tsx](../web/frontend/src/features/export/CadExportModal.tsx) `:266-274`<br>[copilotZh.ts](../web/frontend/src/i18n/dicts/copilotZh.ts) `:239` | **原生三视图底图断链 & 导出集合受限**：`viewState.bg3d` 已从 C++ 传到前端但视口未渲染；`CadExportModal` 集合选择器硬编码仅 0/1 号集（忽略 `SetEditor` 自定义 Set 2–19）；波阻中文文案误写为「跨声速波阻」。 | 在 Three.js 视口接通 `viewState.bg3d` 平面纹理渲染；`CadExportModal` 动态列出全部有效 Set；修正中文文案为「超声速波阻」。 |
| **U6** | [contractAdapter.ts](../web/frontend/src/kernel/transport/contractAdapter.ts) `:160-182`<br>[agentStore.ts](../web/frontend/src/domain/agent/agentStore.ts) `:747-781`<br>[projectBundleClient.ts](../web/frontend/src/features/export/projectBundleClient.ts) `:216-272` | **协同 Diff 截断过紧 & 离线导入状态残留**：`manual_edit_diff` 440B 限额仅容 3–4 个参数；`sendTurn` 存在基线跳过竞态；离线/`workspace_only` Bundle 导入未清空旧的历史栈、锁定参数与 `.adb` Cp 叠层。 | 适度扩大 `manual_edit_diff` 紧凑序列化上限（如 1600B，覆盖 10+ 参数）并修复基线提交时序；导入 Bundle 前统一重置瞬态视口/历史/锁参状态。 |
| **U7** | [vspkit_geometry.py](../web/frontend/src/python/python/vspkit_geometry.py) `:649`<br>[vspkit_assemblies.py](../web/frontend/src/python/python/vspkit_assemblies.py) `:44-219`<br>[vspkit_components.py](../web/frontend/src/python/python/vspkit_components.py) `:1453-1520`<br>[context_assembler.py](../agent/backend/app/agent3/context_assembler.py) `:70-108` | **复杂构型通用参数化能力短板**：`add_wing_panels` 末段无法指定独立翼梢翼型；`add_tail_assembly` 缺 `all_moving`、外倾双垂尾/腹鳍与鸭翼上反/侧偏；`add_duct` 丢弃翼型与锯齿参数、`add_ducted_rotor` 缺少中心整流罩/径向支板辅助；Agent `<quickref>` 未提示已存在的 `add_flow_duct(chevron)`/`add_s_duct_inlet`/`add_canopy`/`add_ducted_rotor`/`add_joint`/`add_var_preset`/`add_subsurface(register_wavedrag_flow)`。 | 补齐通用参数（不绑特定机型）：末段 `tip_airfoil`、`add_tail_assembly` 的 `all_moving`/`twin_vtail`/`ventral_fins`/鸭翼 `dihedral_deg` & `y`、`add_duct` 参数透传、可选中心体+支板构造、以及精炼 `<quickref>` 速查（仅增加几行高密度签名）。 |

---

## 3. 三大核心飞机 × 混合人机深度交互展示场景设计

每个场景都按**真实总体工程师演示剧本**设计，刻意交替使用 **WebVSP 原生界面能力** 与 **Agent 协同能力**，确保既能“拉通复杂飞机设计闭环”，又能“现场直观展示产品核心竞争力”。

### 场景 S1：F-16-like — 四代单发超声速敏捷战斗机
**展示主题**：「AI 快速搭出超声速气动构型 → 工程师原生 CAD 精修与锁参 → AI 感知手改并跨声速/超声速闭环验证 → 工业级 STEP 交付」

1. **阶段 1 · AI 概念初建（Agent + `vspkit` + `vsp_render`）**
   - 用户给出 F-16 级工程需求（单发超声速敏捷战斗机，机长 ~15 m，翼展 ~9.5 m，机翼面积 ~28 m²，40° 切尖三角翼 + LERX 边条，`NACA 64A204`，机腹进气道、水泡座舱、全动平尾、高垂尾+双腹鳍、翼尖导弹挂轨，巡航 `M=0.85` / 冲刺 `M=1.60`）。
   - Agent 完成初步 sizing，建模并调用 `vsp_render(detail_4view)` + `vsp_render(section_sheet, area_ruling_ref="sears_haack")` 自查装配、面积律与 `seam_audit`，交付初版上屏。
2. **阶段 2 · 工程师原生 CAD 检查与精修（Native WebVSP UI）**
   - 切换 **4 视图布局**（`vp-layout-four`）并开启 **SubSurface 边界显示**，直观看清前缘襟翼、襟副翼、全动平尾与进气道口面；在原生 `MaterialEditScreen` / 材质色中区分机翼、座舱与挂轨层次。
   - 在 3D 视口直接点击主翼，通过自动停靠的原生 **`WingScreen`** 手动修改外翼段后掠角/梢弦或微调边条位置，同时使用 **`PinParamPicker`** 锁定主翼总展长与机身总长（观察右侧 `InlineContextStrip` 实时出现手改 Diff 与红色锁参芯片）。
   - 打开原生 **`Analysis → Wave Drag...`** 浮窗，现场查看 `M=1.60` 原生面积律 $A(x)$ 与 Sears-Haack 曲线；再从交付条一键点击 `.adb` 打开 **3D $C_p$ 压力场 HUD**，切换攻角工况观察前缘吸力峰与尾翼载荷。
3. **阶段 3 · 人机协同迭代与冲突审批（Co-Design Loop）**
   - 用户发出指令：“基于我刚调好的机翼，在严格锁定总翼展和机长前提下优化静稳/全动平尾配平，并压低 M=1.6 波阻”。
   - 验证 Agent 收到 `<manual_model_edits>` 与 `<pinned_parms>`：
     - 同步演示一次**锁参冲突审批**（或策略调整审批），点击审批卡 **「3D 预览」**，在 `FloatingActionPill` 中流畅切换 **`Live / Overlay / Candidate`** 叠影对比变化，执行 **Apply** 并验证 **1-Click Undo / Redo** 与锁参不被清空。
   - Agent 跑完亚声速 VSPAERO（含全动 `Stabilator` 自动 `-trim`）+ 超声速 `WaveDrag(M=1.6)` + `al.buildup()`，如实输出 RSS/近中性静稳评估、波阻对比与冲刺任务闭合。
4. **阶段 4 · 工业级交付核验**
   - 通过原生 **`CadExportModal`** 选择指定 OML 集合导出 **STEP AP203**（校验 `ISO-10303-21` 实体完整性），并经独立干净 WASM 重开 `.vsp3` 核验几何与参数 100% 一致。

---

### 场景 S2：J-20-like — 五代隐身鸭式双发超声速战斗机
**展示主题**：「隐身棱边与内埋弹舱构型 → 原生截面编辑/X-Ray 剖切/多姿态预设 → 驳回重做审批闭环 → 鸭翼-主翼耦合 3D $\Delta C_p$ 与超声速面积律报告」

1. **阶段 1 · 隐身五代机全要素建模（Agent + 高级原生原语）**
   - 构建标志性 J-20 特征：菱形棱边隐身机头与宽扁双发融合机身（`EditCurve`/`GeneralFuse` + `C0` 棱脊）、隐身座舱、双侧 **DSI 鼓包 + 斜切唇口进气道**、近距耦合 +8° 上反**全动鸭翼** + LERX + 切尖三角主翼（原生 `XS_BICONVEX` / 64A004）、外倾**全动双垂尾** + 双腹鳍、**双锯齿（Chevron）喷口**、以及机身腹部的**主/侧内埋弹舱与内埋油箱**（`add_packaging_bay(parent=fuse)`），并配置原生 **`VarPreset`**（如 `Cruise_Stealth` 与 `Combat_HighAlpha` 鸭翼偏转状态）。
   - Agent 跑 `vsp_render(xray, highlight_geoms=[主弹舱, 侧弹舱, 油箱])` 与 `section_sheet(sears_haack)`，验证内埋舱零穿透且无对称件 `seam_audit` 假告警。
2. **阶段 2 · 工程师原生深度审图与多态交互（Native WebVSP UI）**
   - 打开原生 **`FuselageScreen` → `EditCurve`** 交互检查隐身菱形棱边截面；开启全局 **`X-Ray`** + 原生 **`ClippingScreen`** 纵向滑移剖切面，穿透隐身蒙皮逐站审视 DSI 进气道、内埋弹舱与双发尾喷布置。
   - 打开 **`Model → Variable Presets...`** 切换构型预设，现场观察鸭翼/姿态联动变化；点击视口 **`Pin Compare Overlay`** 钉住当前基线幽灵叠影。
3. **阶段 3 · 审批「带理由驳回 → 迭代收敛」闭环**
   - 让 Agent 提出减波阻/超巡（`M=1.8`）改型方案；用户**主动驳回**第一次审批并填写具体工程理由（例如：“不要削减主内埋弹舱宽度，优先通过微调鸭翼纵向位置、机背蜂腰修形与外倾双垂尾后掠降低 M=1.8 波阻”）。
   - 验证 Agent 准确采纳驳回理由重新迭代，在审批卡点击 **「3D 预览」** 与基线叠影对比，批准并应用。
4. **阶段 4 · 鸭翼-主翼耦合可视化与评审报告交付**
   - 打开 `.adb` **3D $\Delta C_p$ 云图**（开启尾涡面 `wakeSurfaces` 与镜像反射），直观呈现近距耦合鸭翼与主翼的气动载荷分布；同时对比前后 `WaveDrag` `CDWave` 与 Sears-Haack 面积曲线。
   - 一键下载 **Design Review Package (`.zip`)**，核验内含可重开 `.vsp3`、溯源构建脚本、Markdown/HTML 工程评审报告及 6+ 内联矢量 SVG 图表。

---

### 场景 S3：V-BAT-like — 涵道风扇尾座式 VTOL 无人机
**展示主题**：「原生组件库起步 → AI 补齐涵道动力与滑流舵 → 原生 90°/0° 姿态铰链联动与 X-Ray 移重心 → 诚实双模态（悬停/巡航）闭环 → 复用组件与项目包沉淀」

1. **阶段 1 · 原生组件库起步 + AI 接力装配（Hybrid Creation）**
   - 用户先通过原生 **`StarterLibraryModal`（组件库）** 插入细长机身 + UAV 机翼并应用 `sd7037` 翼型，再点击 **「Hand to AI」** 或在对话中要求将其演化为 V-BAT 类涵道尾座 VTOL 无人机（翼展 ~3.0 m，机长 ~2.7 m，全重 ~55 kg，巡航 25 m/s，长航时侦察）。
   - Agent 保留并调整机身/高展弦比机翼，补齐机尾 **`BOR` 涵道环翼罩**、同轴 4 叶 **涵道桨**（验证叶尖间隙与扩张比 $A_e/A_{\min} \le 1.35$）、中心电机整流罩、4 根径向支板、**4 向十字滑流推力矢量舵**（单 `SS_CONTROL` 分别映射 `Vanes_Pitch`/`Vanes_Yaw`/`Vanes_Roll` 三组控制组）、尾座着陆滑橇、内埋 `BatteryPack`/`AvionicsBay`/`EO_IR_Payload` 舱室，并挂接原生 **`HINGE` + `VarPreset`**（`Hover_Vertical_90deg` ↔ `Cruise_Horizontal_0deg`）。
2. **阶段 2 · 原生姿态联动、细步长调重心与气动面板联动（Native WebVSP UI）**
   - 打开原生 **`Model → Variable Presets...`** 与 **`HingeScreen`**，现场把整机在 **90° 竖直悬停姿态** 与 **0° 水平巡航姿态** 间平滑切换，验证 3D 视口实时联动。
   - 切回 0° 巡航并开启 **`X-Ray`**，在 3D 视口选中内埋 `BatteryPack`，使用修复后的 **`MoveGizmo`**（自由微调 / 细步长吸附）向前/向后拖动电池仓改变全机重心。
   - 观察底部 **`AeroPerformancePane`** 同步徽章立即从 `synced` 变为 **`stale`**，并点击条件浮窗查看任务参数；打开原生 **`PropScreen` → `PCurveEditor`** 拖动桨叶弦长/扭转分布验证流畅 60fps 交互。
3. **阶段 3 · AI 感知重心变化并完成双模态复核**
   - 用户告知 Agent：“我刚移动了电池舱位置，请复核新的重心、巡航静稳配平以及悬停抗风滑流舵权威度”。
   - Agent 感知 `manual_edit_diff`，并行复跑 `comp_mass` + `parasite_drag` + `vspaero_sweep` + `vspaero_stability`（巡航 `verified`），叠加 `evaluate_ducted_tailsitter`（涵道静态推力增益、扩张比防失速、4 向滑流舵横风/俯仰过渡控制权威度 `exploratory`），必要时自动微调电池/机翼位置收敛静稳裕度至健康区间（如 `8%–15%`）。
4. **阶段 4 · 组件资产沉淀与完整项目包迁移**
   - 在 Outliner 选中涵道动力尾段子树，点击原生 **`Save as Component`（`scope="branch"`）** 存入用户组件库，验证后续可在新空白画布中一键复插。
   - 通过原生菜单导出完整 **Project Bundle (`.zip`)**，并在独立会话中干净重导验证模型、对话历史、`/work` 脚本、气动结果与无脏状态泄漏。

---

### 场景 S4：跨机型展示成果包与一键演示能力（Showcase Pack）

三款机型打磨收敛后，沉淀一套面向演示与复测的轻量资产（不污染部署数据）：
1. **三款标杆展示包**：每款飞机均输出独立重开校验通过的 `*.vsp3`、STEP AP203、Project Bundle `.zip`、Design Review Package `.zip`，以及 4-view / X-Ray / 3D $C_p$ / Sears-Haack 高清截图集。
2. **一页式演示剧本（Demo Playbook）**：精确列出每款飞机 3–5 分钟现场演示时的点击路径、原生菜单位置、推荐对话提示词与核心亮点。
3. **综合端到端回归脚本**：扩展现有 [web/frontend/scripts/e2e/](../web/frontend/scripts/e2e/) 覆盖此次补齐的所有原生交互盲区（`VarPreset`/`Hinge` 联动、`MoveGizmo` 细步长、`SubSurface` 3D 线、`CpFieldHud`、`PinParamPicker` + 审批 3D 预览对比、`AeroPerformancePane` 实时绘图、组件库插拔与 `Save as Component`、Bundle 导出重导）。

---

## 4. 分阶段实施路线（观察驱动、小步闭环）

吸取前期计划评审教训：**不做过度抽象或防御性基建，Wave 1 精准排除已证实的必撞根因，Wave 2 补足原生展示体验，Wave 3 立即上真机（`http://localhost:8090/` + `opencode / deepseek-v4.1-flash`）边演边修**。

### Wave 1：清扫 P0 根因阻塞（预计 ~1–1.5 个工作单元）
- 修复 **G1–G8** 全部已证实 P0 根因（`buildup` 混合马赫波阻解耦、`biconvex` 原生翼型、`add_control_surface` 全动/共享子面、`ops_vspaero` Stabilator 识别、`add_s_duct_inlet` 反向与斜切、`seam_audit` per-copy 采样、`add_packaging_bay`/`edit_curve`/`tail_assembly` 4 处原语 Bug、`aerolib` 尾座/超声速物理 Bug、前端锁参保留/审批 3D 对比/脏模型极曲线解锁）。
- 补齐精准单元测试 + 容器内 OpenVSP 3.55.0 几何/求解回归测试；重建部署 `webvsp:local` 到 `8090` 并过 `smoke.sh`。

### Wave 2：升级原生 WebVSP 视口与协同体验（预计 ~1 个工作单元）
- 落地 **U1–U7**：
  - WASM/前端打通 **3D SubSurface 边界线**、**`GeomNode.color` 材质着色**、**Hidden-line 遮挡色修正**、**`Background3D` 视口底图**（注意：涉及 C++ WASM 改动时需同步重编 WASM 产线并验证 Chrome 109 产物审计）。
  - 修复 `MoveGizmo` 细步长、Outliner 眼睛图标、`FloatingWindow` 避让、`PCurveEditor` 缓存失效、`EditCurve` 滚轮、`CadExportModal` 全 Sets、`manual_edit_diff` 容量与 Bundle 导入清理。
  - 补齐 `vspkit` 通用高阶参数（末段 `tip_airfoil`、全动/双垂尾/腹鳍、`add_duct` 参数透传、涵道支板辅助）与精炼 `<quickref>`。
- 全量前端 Vitest + 后端 Pytest + WASM 烟测 + 部署 `8090`。

### Wave 3：三机型真机深度人机协同打磨循环（预计 ~2–3 个迭代轮次）
严格按 **S1 (F-16) → S2 (J-20) → S3 (V-BAT)** 推进，每架飞机执行「真实操作 → 观察暴露问题 → 通用根因修复 → 重部署复跑验收」闭环：
- **Iter 3.1 — F-16-like（S1）**：Playwright 操控真实浏览器原生 UI + 真实 `opencode / deepseek-v4.1-flash` 跑通完整 4 阶段；检查几何审美（融合边条、座舱、机腹进气道、全动平尾、翼尖挂轨）、3D SubSurface 与 `.adb` $C_p$ 视觉效果、`WaveDrag(M=1.6)` 与 `al.buildup()` 数值合理性、手改+锁参+冲突审批+STEP 独立重开。发现任何 UI 卡顿、模型误解、几何穿帮或求解问题立即追根修复并复跑。
- **Iter 3.2 — J-20-like（S2）**：跑通隐身菱形机身 + DSI + 近距耦合上反鸭翼 + 外倾全动双垂尾 + 锯齿双喷口 + 内埋弹舱；检查原生 `EditCurve`/`ClippingScreen`/`X-Ray`/`VarPreset`/`Pin Compare Overlay` 手感、审批驳回重定向准确度、`.adb` 鸭翼-主翼 $\Delta C_p$ 与 Sears-Haack 面积律、Review Package `.zip` 完整性。发现问题追根修复并复跑。
- **Iter 3.3 — V-BAT-like（S3）**：跑通组件库起步 + AI 涵道动力总成补全 + `HINGE`/`VarPreset` 90°/0° 姿态实时切换 + `MoveGizmo` X-Ray 移电池 + `AeroPerformancePane` `stale→synced` + 涵道悬停/滑流舵权威度 + 巡航 VSPAERO + `Save as Component` + Project Bundle 导出重导。发现问题追根修复并复跑。

### Wave 4：展示资产封板、E2E 固化与全量门禁验收
1. 固化原生 UI + 协同交互 E2E 用例（避免后续回归）。
2. 生成三款飞机的最终展示资产包（`.vsp3`、`.stp`、Project Bundle `.zip`、Design Review Package `.zip`、高清多视图/X-Ray/$C_p$/面积律图集）与一页式演示剧本，逐一经独立干净 WASM 重开核验。
3. 执行全套仓库门禁（`scripts/check-contracts.py`、`scripts/check-python-cycles.py`、`scripts/check-doc-links.py`、后端 `pytest`、前端 `npm run test` & Chrome 109 审计、Docker 重建与 `deploy/docker/smoke.sh`）。
4. 清理全部 `[SHOWCASE-*]` 一次性项目（或按用户要求保留精选展示项目），确认原有用户项目 `6c210757af06` 与网关配置零改动。

---

## 5. 验收标准（Definition of Done）

1. **三款飞机均达到工程可信、视觉清晰、可交互展示标准**：
   - F-16 / J-20 / V-BAT 均无非法几何断脱/穿透（`seam_audit` 无假阳性亦无漏检）、比例与核心气动/构型特征辨识度高、在 3D 视口中 SubSurface/材质色/X-Ray/剖切表现清晰；
   - 亚声速气动、超声速 `WaveDrag`（F-16/J-20）与涵道悬停/滑流舵评估（V-BAT）各自遵循诚实的 `verified`/`exploratory` 分层，数值物理合理；
   - 所有交付 `.vsp3`、STEP AP203、Design Review Package 与 Project Bundle 均通过独立干净环境重开与内容校验。
2. **原生 WebVSP × Agent 混合交互零断层**：
   - 手改参数 → `manual_edit_diff` 传递 → 锁参保护/冲突审批 3D 预览（支持 `Live/Overlay/Candidate`）→ Apply/Undo 且锁参不丢；
   - 原生 `EditCurve`/`WingScreen`/`HingeScreen`/`VarPreset`/`ClippingScreen`/`MoveGizmo`/`WaveDragScreen`/`.adb` 3D $C_p$/`AeroPerformancePane`/`Save as Component`/`CadExportModal` 全部经真实浏览器验证通畅。
3. **代码洁净通用**：所有修复均有对应回归单测或 E2E 校验，零机型硬编码，全量门禁全绿。

---

## 6. 待确认的小决策（开工前可选确认）

1. **Git 推送确认**：当前本地 `main` 已干净提交前序全部改动（工作区 clean，领先 `origin/main` 57 个提交，最新 `7e4c0672`）。是否需要立即执行 `git push origin main` 推送到远端？
2. **展示成果在 `http://localhost:8090/` 的留存方式**：三款展示飞机打磨完成后，倾向于 **(A) 仅导出为独立 Project Bundle `.zip` 与展示包文件（保持 `8090` 现有项目列表绝对干净）**，还是 **(B) 同时在 `8090` 中保留 3 个命名清晰的精选展示项目以便随时直接打开演示**？
3. **WASM C++ 重编范围**：Wave 2 中 `U1`（3D SubSurface 边界线）和 `U4`（`PCurveEditor` 拖拽流畅度）涉及修改 `src/gui_and_draw/WebMirror.cpp` 并重编一次 WASM 引擎；如希望更快进入实测，可先以纯前端+后端完成 Wave 1/2 其余项，再统一做一次 WASM 增量编译（两种方式均完全可行，默认建议纳入 Wave 2 一次编完，展示效果提升最明显）。
