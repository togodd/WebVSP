# WebVSP × OpenVSP Agent 平台架构与实施计划（v4.1 · 全栈引擎贯通、通用多物理概念设计与极简 E2E 版）

**平台目标**：从第一性原理打造通用、专业、低耦合高内聚、且与 WebVSP 传统 OpenVSP 3.55.0 深度融合的 AI 赋能飞机概念设计平台。浏览器中的 **OpenVSP 3.55.0 C++/WASM 引擎、FLTK 镜像、3D 视口、VSPAERO ADB 查看器、Pyodide Python WASM 控制台**，可选的 **Linux 原生多核 OpenMP Sidecar**，以及后端 **极简 CodeAct Agent（≤ 15 工具 / ≤ 10.5 KB，当前 10 工具含一等 `vsp_render`）** 构成统一全栈系统：不造轮子、不绑死机型、全栈释放原生引擎与开源航空生态能力，验证体系彻底收口为真实端到端 E2E。

## 进展基线（截至 2026-12-06，v4.1 路线图全部完成）

- **`2ed4a08b`（Phase 0 + Phase 1）**：清债 −2 万行、传统界面双向融合、原子事务 Rebase 与安全撤回、断连与 Docker 重启持久化。
- **`52a6538a`（Phase 2）**：共享 `vspkit` 强化、`python_api` 自省、交付卡与传统 Python 控制台一键互通、`LinkMgr`/`AdvLinkMgr` 环检测。
- **`f64349d0`（Step 1）**：六边形解耦（`EngineExecutor` Port、`AnalysisCodec`、上帝类拆解）、9 工具 / 11.95 KB、传统 FLTK `.polar` 纳管对比、`ambiance`+`pint`、95.8% 冗余测试清理与真实 LLM 现场校准。
- **`1cb328e5`（Step 2）**：C++/WASM 解除 `UseModeFlag=0` 并新增 `agentParmSnapshot`/`agentVspaeroMeta`/`focusGeomEditor`（全仓零 `.vsp3` XML 抓取）；Project 级 5 对象工程账本（`SCHEMA_VERSION=4`）以 `design_ledger` 取代 `task_update`；引入后端 headless `AeroSandbox 4.2.10` 删除 18 个手写 `app/engineering/` 文件。
- **`ba2906c5`（Step 3）**：浏览器 WASM `-msimd128`（6,012 SIMD 指令）+ WorkerPool 并行 + 快照句柄复用；Linux 原生 OpenMP Sidecar（修复上游 `ProcessUtil.cpp` 无头管道瓶颈，5-AoA 实测 540 ms、较 WASM 提速 **13.32×**、数值差 `0`）；`AeroSandbox` 反向 AD 敏感度 + 2D Pareto + 纯 SVG [engineering-deck/charts](../../web/frontend/src/features/engineering-deck/charts/)；清理 `agent/evals/` 12 份历史旧评测；E2E-4 与真实大模型双候选权衡闭环通过。
- **`43c939cc`（Step 4）**：从 OpenVSP 原生 `ResultsMgr` 零损耗直出 `MassProp`（6 惯量分量 `Ixx..Iyz` + 部件明细）、`VSPAERO_Load`（展向载荷与翼根弯矩系数）与 `VSPAERO_Stab`（静/阻尼/舵面导数）；C++/WASM 新增 `liveApiBatch` + `vk.batch()`（批量写往返压缩 13.0×）；1,545L `vspkit.py` 拆分为 8 个 ≤ 291L 模块并原生兼容 AeroSandbox Kulfan CST；739L `vsp_runner.py` 拆分为 8 个 ≤ 341L 模块并使 `NativeOpenVspExecutor` 覆盖全部 15 项分析与 6 类核心操作实现双端 100% 能力对等。
- **`abe667de`（Step 5）**：拆分 `screening.py` 为 5 个高内聚模块（`sizing` / `sizing_opti` / `airfoil_2d` / `loads_weight` / `stability_dynamics`，全部 ≤ 341L），统一支持纯电 / 燃油（喷气、涡桨、活塞 Breguet）/ eVTOL 双 `ModeMgr` 与跨超声速 `WaveDrag`；接入 `asb.Opti()` IPOPT 连续优化、`NeuralFoil 0.3.3`→CST、Raymer/Roskam Class II 重量 + CG 游移 + FAR-23/25 $V-n$（耦合 `VSPAERO_Load` 翼根弯矩）与 `scipy.linalg.eig` 4 阶 5 模态（MIL-F-8785C 评级 + 舵面配平）；拆分扩展 6 个纯 SVG 决策图并跑通真实 3 构型与实盘 LLM 试点（9 工具 / 11,955 B）。
- **`cafdee59`（Step 6）**：删除 `agent3/engineering/`、双层工具壳与 18 类历史死 Op，拆分 `skills.py` 与 `useAgentThread.ts`（全部 ≤ 350L），总 Schema 压降至 **9 工具 / 8,928 B（−25.3%）**；新增 `vsp_analyze` 同快照并行多模态批处理（Native 2.02× / WASM 1.70×）与 `buildup` 单次联动 `dynamics`/`loads_weight`；补齐 `sizing_opti.py` 涡桨/活塞 BSFC、`python_api.py` 40 项 `vspkit` 全量暴露与 `vspkit_aero.py` `EtaFlag=1`；落地 FLTK/3D 人工改模 `< 500 B` 自动增量感知（1 步 5.07 s / 0 工具调用精准应答）、设计树血缘回滚与零重算 `.zip` 设计评审工程包，真实 `deepseek-v4.1-flash` 端到端涡桨全闭环 233 s 收尾。
- **Step 7（已完成）**：将 16 个碎片 E2E + `fixtures/stage1/`（5,056L）收拢为 **4 条互补黄金 E2E + `_helpers.mjs`（1,345L，−73.4%）**；清理 42 个冗余前端 mock 单测（7,629L → 5 文件 396L / 247 ms，−94.8%）与 C++ mock 单测 `error_drain_test.cpp`（净删 60 文件 / 11,059 行）；同步更新 CI 工作流与 Docker 部署文档，实跑通过全部 4 条黄金 E2E、Docker 生产冒烟与全量硬守卫。

相关边界与决策：[WebVSP 模块边界](../../AGENTS.md) · [架构地图](../architecture/map.md) · [架构决策](../architecture/decisions.md)

---

## 一、第一性原理与六条平台公理

1. **全栈贯通 OpenVSP 3.55.0 原生引擎（C++/WASM + Pyodide + Native Sidecar），绝不重复造轮子。** 直接消费 OpenVSP 原生 `ResultsMgr` 已生成的真值（`MassProp` 全惯量张量 `Total_Ixx..Total_Iyz`、`VSPAERO_Load` 展向载荷 `.lod`、`VSPAERO_Stab` 静/动/舵面导数、`WaveDrag`、`BladeElement`、`Mode`/`VarPreset`/`AdvLink`/`.des`、`XS_CST_AIRFOIL`），零 `.vsp3` XML 抓取、零自写求解器解析器。
2. **遵循通用专业飞机概念设计闭环（Raymer / Gudmundsson / NASA OpenVSP），绝不锁死单一构型或推进形式。** 统一覆盖纯电、燃油喷气/涡桨/活塞、eVTOL/混动与亚/跨/超声速，完整贯通「任务需求 → 约束包线 $T/W$–$W/S$ → 翼型 2D 粘性筛选（`NeuralFoil`）与 CST 拟合 → 3D 参数化建模（`vspkit`）→ Class II 重量/CG 游移与 $V-n$ 包线 → 原生 3D 多分析合成与动态模态特征值 → 多保真 Pareto 权衡与工程评审包交付」。
3. **极简正交工具 + Context Engineering & Programmatic Tool Calling（Anthropic 2025–2026 范式）。** 公开工具控制在 **≤ 15 个**（当前 10 个：`vsp_inspect`、`vsp_edit`、`vsp_python`、`vsp_analyze`、`vsp_render`、`vsp_compare`、`workspace`、`design_ledger`、`knowledge`、`ask_user`；`vsp_render` 升格为一等独立工具以保持 `vsp_inspect` 100% 纯只读，并附带确定性 `geometry_audit`、画面/文本强模型来源绑定及 `K=1` 图像上下文折旧），总 Schema 控制在 **≤ 10.5 KB**；通过沙箱复合脚本减少 LLM 轮次，通过人工改模增量 Diff 感知实现无缝人机协同。
4. **吃透已安装的成熟开源航空生态。** 后端 Docker Python 充分释放 `AeroSandbox 4.2.10`（`asb.Opti` IPOPT 连续优化 + 反向 AD）、`NeuralFoil 0.3.3`（35 ms 级 2D 翼型粘性/可压缩极曲线与 Kulfan CST 转换）、`SciPy`（线性化状态矩阵动态模态特征值、配平与积分）、`ambiance` + `pint`；浏览器 Pyodide 保持轻量（`openvsp` + `vspkit` + `numpy`/`scipy`/`ambiance`）并通过 C++ 批处理 RPC 突破跨线程桥开销。
5. **六边形低耦合高内聚，双执行端 100% 能力对等。** 严格维持 4 个极简 Port（`EngineExecutor`、`ArtifactRepo`、`LedgerRepo`、`KnowledgePort`）+ `AnalysisCodec` 插件注册表；单文件软上限 ≤ 350 行；`BrowserWasmExecutor`（默认零安装 & GitHub Pages）与 `NativeOpenVspExecutor`（Docker 可选多核 Sidecar）在所有计算与编辑模态上语义一致、可无缝切换。
6. **E2E 唯一验真，单元测试能没有就没有。** 彻底清退按阶段堆叠的碎片 E2E 与冗余前端 mock 单测，全平台只保留 **4 条互补黄金 E2E** 与 E2E 无法替代的最小硬守卫。

---

## 二、全栈分层架构（低耦合 / 高内聚）

```mermaid
flowchart TB
  subgraph Human["传统 WebVSP + AI 协同工作台（React + Three.js + FLTK Mirror）"]
    UI["3D 视口 / FLTK 镜像 / ADB 查看器 / Python 控制台"]
    Panel["LedgerPanel + LedgerCharts（纯 SVG：约束/展向载荷/V-n/CG游移/Pareto/设计树）"]
    Diff["人工改模增量感知（agentParmSnapshot Diff -> 注入下一轮上下文）"]
  end

  subgraph Agent["后端极简 CodeAct Agent（≤ 15 工具 / ≤ 10.5 KB Schema）"]
    Core["LangGraph Runtime + Context Engineering + 分层审批 + 设计评审包导出"]
    Aero["通用多物理概念设计库（sizing / airfoil_2d / loads_weight / stability_dynamics）\nAeroSandbox Opti(IPOPT) + NeuralFoil + SciPy + ambiance + pint"]
    Ledger["Project 5 对象工程账本 + 设计树血缘 + 耦合失效 DAG（SQLite）"]
  end

  subgraph Port["EngineExecutor Port（同一 .vsp3 SHA-256 + AnalysisCodec + vspkit 契约）"]
    Wasm["BrowserWasmExecutor（默认 / Pages）：vsp_wasm(-msimd128) + liveApiBatch RPC + Pyodide + WorkerPool"]
    Native["NativeOpenVspExecutor（Docker 可选 Sidecar）：同源 src/ 原生 OpenVSP 3.55.0 + OpenMP(NCPU>1)，全模态 100% 对等"]
  end

  Human <--> Core
  Core <--> Aero
  Core <--> Ledger
  Core --> Port
  Port -- "MassProp(Ixx..Iyz) / ParasiteDrag / WaveDrag / VSPAERO(sweep+stab+lod) / BEMT / CAD" --> Ledger
  Aero -- "Kulfan CST 权重 + 最优参数 .des / VarPreset" --> Port
  Ledger -- "原生阻力极曲线 / 惯量 / 重量校准" --> Aero
```

---

## 三、V4 四步增量演进方案（Step 4 → Step 7）

### Step 4 · 全栈引擎原生真值 + Pyodide 批处理加速 + 双执行端 100% 对等

**为什么现在做**：OpenVSP 3.55.0 已经在 `ResultsMgr` 中算出了完整惯量张量（`Total_Ixx..Total_Iyz`）、展向升力分布（`VSPAERO_Load`）和舵面导数（`VSPAERO_Stab`），却被适配层丢弃；同时 Pyodide 逐次跨线程桥开销大、`vspkit.py`（1,545L）与 `vsp_runner.py`（739L）开始膨胀且双端能力不对称。先把引擎与执行层彻底打通拉齐，Step 5 的专业航空物理才有干净真值底座。

| 子项 | 做什么（精确到模块与原生契约） | 减法与约束 |
| --- | --- | --- |
| **4A · 原生真值零损耗直出** | ① 在 [solverResults.ts](../../web/frontend/src/agent/isolated/solverResults.ts)、[vsp_runner.py](../../agent/native_worker/vsp_runner.py) 与 [analysis_summary.py](../../agent/backend/app/agent3/design/analysis_summary.py) / [measurements.py](../../agent/backend/app/agent3/analysis/measurements.py) 中直接读取 OpenVSP 原生 `ResultsMgr` 的：<br>• `MassProp` 完整惯量张量（`Total_Ixx`, `Total_Iyy`, `Total_Izz`, `Total_Ixy`, `Total_Ixz`, `Total_Iyz`）及逐部件 `(mass, cg, vol)`；<br>• `VSPAERO_Load` 展向载荷分布（`Yavg`, `Chord`, `cl`, `cd`, `Cm`）用于翼根弯矩估算与椭圆载荷对比；<br>• `VSPAERO_Stab` 全部控制面导数（各 CS Group 的 `CL_d`, `CD_d`, `CMm_d`, `CMl_d`, `CMn_d`）与阻尼导数（`Cl_p`, `Cm_q`, `Cn_r`, `Cl_r`, `Cn_p`）。 | 直接读原生 `ResultsMgr`，禁止手写 `.lod`/`.stab` 文本解析器；不改动 `Libraries/` 与桌面 OpenVSP 行为。 |
| **4B · C++/WASM `liveApiBatch` + `vspkit` 模块化与 CST 翼型** | ① 在 [live_api_bridge.cpp](../../web/wasm/engine/live_api_bridge.cpp) 新增 `liveApiBatch` 批处理路由，配套更新 [pythonSession.ts](../../web/frontend/src/python/pythonSession.ts) 与 [openvsp_live.py](../../web/frontend/src/python/python/openvsp_live.py)，提供 `vk.batch()` 上下文把连续无依赖的参数读/写合并为单次跨线程往返（保持现有单调脚本 100% 兼容，严守 script guard 顺序）；<br>② 将 1,545L [vspkit.py](../../web/frontend/src/python/python/vspkit.py) 拆分为高内聚子模块（`vspkit_airfoil.py`、`vspkit_geometry.py`、`vspkit_aero.py`、`vspkit_inspect.py`，`vspkit.py` 保留薄门面 `import vspkit as vk` 零破坏）；<br>③ 在 `vspkit_airfoil.py` 补齐原生 `XS_CST_AIRFOIL` 读写支持，直接接收 Kulfan `upper_weights / lower_weights / te_thickness`。 | 严禁手改 `live_api_table.inc` 与 `live_api_table.py`；保持 `check-native-modules.mjs` 与 `production_guard/run.cmake` 全绿。 |
| **4C · `NativeOpenVspExecutor` 全模态 100% 对等与拆解** | ① 将 739L [vsp_runner.py](../../agent/native_worker/vsp_runner.py) 拆分为 `ops_model.py`、`ops_analysis.py`、`ops_inspect.py`（每文件 ≤ 250L）；<br>② 补齐原生 Sidecar 缺失的模态：`blade_element`（BEMT 桨/旋翼）、`surface_intersection`、`planar_slice`、`projection`、`degen_geom`、`export_cad`（STEP/IGES/STL/Cart3D `.tri`）及原子 `vsp_edit`；<br>③ 更新 [engine_executor.py](../../agent/backend/app/agent3/engine_executor.py) 路由表，使 Sidecar 与浏览器 WASM 除 `vsp_render` / 实时 Live Tab 外 **100% 对等**。 | 上层 Service/Tool 零特判；保持无 Sidecar 时 100% 退回浏览器 WASM 运行。 |

**Step 4 验收标准**：
- 同一模型在浏览器 WASM 与 Native Sidecar 下，`MassProp`（含 6 惯量分量）、`VSPAERO_Load`、`VSPAERO_Stab`（含舵面导数）、`BladeElement`、`SurfaceIntersection`、`PlanarSlice`、`Projection`、`export_cad` 及原子 `vsp_edit` 数值在容差内完全一致；
- `vk.batch()` 在真实多翼面建模脚本中将 `Atomics.wait` 跨线程往返次数降低 ≥ 5× 并给出实测耗时对比；
- 新增单元测试数 = **0**。

---

### Step 5 · 通用专业飞机概念设计多物理闭环（吃透 `AeroSandbox` + `NeuralFoil` + `IPOPT` + `SciPy`）

**为什么现在做**：`aerosandbox 4.2.10`、`neuralfoil 0.3.3`、`casadi 3.8.2`（IPOPT）与 `scipy 1.17.1` 已全部在后端就位，却只写了亚声速纯电标量公式。把这些成熟开源能力真正接入设计账本与 SVG 决策图，平台就从“纯电小飞机演示”跃升为真正的通用航空概念设计平台。

| 子项 | 做什么（不造轮子，吃透现成开源库） | 减法与约束 |
| --- | --- | --- |
| **5A · 通用推进与多速域任务收敛（`sizing.py`）** | 拆分原 `screening.py`（现 [sizing.py](../../agent/backend/app/engineering/sizing.py)）为 4 个高内聚小模块（`sizing.py`、`airfoil_2d.py`、`loads_weight.py`、`stability_dynamics.py`，单文件 ≤ 250L）：<br>• 推进模式参数化支持 **纯电**、**燃油喷气/涡桨/活塞（Breguet 燃油分段迭代）**、**eVTOL/混动（悬停动量/叶素功率 + 过渡 + 巡航耦合，联动 OpenVSP `ModeMgr`）**；<br>• 解除 `Mach < 0.7` 硬限制：跨/超声速接入 OpenVSP 原生 `WaveDrag` 波阻合成；<br>• 用现成 **`asb.Opti()`（IPOPT）** 替代手工 25×25 网格循环，提供连续多学科最优尺寸、KKT 活跃约束与精确反向 AD 灵敏度。 | 通过现有 `design_ledger` 扩展动作暴露，**不新增顶层工具**；所有经验系数必须引用可溯源文献卡片（prior card）。 |
| **5B · `NeuralFoil 0.3.3` 2D 翼型极曲线 ↔ OpenVSP CST 3D 耦合（`airfoil_2d.py`）** | 封装后端 `asb.Airfoil(...).get_aero_from_neuralfoil(..., model_size="large")` 与 `to_kulfan_airfoil()`：<br>• 给定任意 NACA / 坐标 / CST 翼型与 $(Re, M)$，35 ms 级返回粘性极曲线（$C_{l,\max}, \alpha_{\text{stall}}, C_{d,\min}, C_{m0}, M_{\text{crit}}, M_{dd}$）；<br>• 直接给约束包线提供真实 $C_{L,\max}$、给 VSPAERO 势流结果叠加粘性失速与跨声速阻力发散预警、并把 Kulfan CST 权重直传 `vspkit.set_airfoil(..., type="cst")` 生成精确 3D OpenVSP 机翼。 | 绝不在 Pyodide 重复造神经网络前向推理轮子；2D 粘性筛选在后端运行，3D 几何与求解仍以 OpenVSP 为权威。 |
| **5C · Class II 部件重量 + CG 游移 + $V-n$ 包线（`loads_weight.py`）** | ① 提供带适用域声明的 Raymer / Roskam / Torenbeek Class II 部件重量估算（机翼/机身/尾翼/起落架/推进/电池或燃油），支持一键输出为 OpenVSP `PointMass` 参数清单，使 3D `MassProp` CG 与惯量反映真实工程分布；<br>② 计算 **载荷-燃油 CG 游移包线（Potato Chart）** 与 **FAR-23/25 $V-n$ 机动/Pratt 突风载荷包线**（$V_S, V_A, V_C, V_D, n_{\max}, n_{\min}$），并将 $n_{\max}$ 闭环馈入结构/翼根弯矩估算。 | 明确标注 Class II 为概念级经验估算并附来源卡片；若超出方程适用域（如超轻/非常规构型）直接提示而非静默外推。 |
| **5D · 经典动态模态特征值 & 舵面配平（`stability_dynamics.py`）** | 直接消费 Step 4 直出的 OpenVSP `VSPAERO_Stab` + `MassProp` 惯量张量，用 `scipy.linalg.eig` 求解线性化 4 阶纵向与横航向状态矩阵：<br>• 输出短周期（$\omega_{sp},\zeta_{sp}$）、长周期（Phugoid）、荷兰滚（$\omega_d,\zeta_d$）、滚转模态（$\tau_r$）、螺旋模态（$T_2$）及 MIL-F-8785C / FAR 操稳等级判据；<br>• 结合舵面导数 $C_{m_{\delta_e}}$ 与前/后 CG 包线计算全速域配平偏角 $\delta_e(V,\text{CG})$ 与配平失速余量。 | 禁止用“拍脑袋惯量”假算特征值：缺少原生 `MassProp` 惯量或 `VSPAERO_Stab` 阻尼导数时显式返回 `unverified` 与缺口说明。 |
| **5E · 纯 SVG 专业决策图升级** | 扩展 [engineering-deck/charts](../../web/frontend/src/features/engineering-deck/charts/)（纯 SVG、零重图表库）：新增 **展向升力分布 vs 椭圆参考线**、**$V-n$ 飞行包线**、**CG 游移 vs $X_{np}$ 全包线静裕度** 与 **动态模态等级徽章**，点击任意候选或部件直连 3D 视口 / FLTK 聚焦 / ADB 查看器。 | 保持单文件简洁（按图拆分小组件，每文件 ≤ 250L），不引入 ECharts/Plotly 等重型依赖。 |

**Step 5 验收标准**：
- 覆盖 3 类不同推进/构型（纯电固定翼、燃油涡扇/涡桨、eVTOL 悬停+巡航双 `Mode`）的真实端到端多物理筛选 → CST 3D 建模 → 原生 `MassProp+ParasiteDrag+VSPAERO(sweep+stab+lod)` → 动态模态特征值 & $V-n$ & CG 游移闭环；
- 真实 LLM（实盘模型）跑通一例非纯电或双模态概念设计并产出完整可复开 `.vsp3` 与 SVG 决策图表；
- 顶层工具仍 **≤ 9 个**，新增单元测试数 = **0**。

---

### Step 6 · 深度架构瘦身 + LLM 轮次/延迟压缩 + 人机协同与评审包交付（v4.1 细化）

**为什么现在做**：Step 4–5 已把原生引擎与通用航空多物理闭环做实，但真实 LLM 试点暴露出两大关键工程瓶颈：① 历史死 Op 与 `design/tools.py → model_tools.py` 双层包装占用近半数 Schema（`vsp_inspect` 2,918 B + `vsp_edit` 2,839 B），导致模型频繁调用 `tool_contract` / `python_api` 探查签名，且多分析与账本计算被迫串行逐轮往返（19 分钟尚未跑完收尾）；② 真实工程师日常迭代仍缺“人工改模增量感知”“设计树分支回滚”与“一键设计评审工程包交付”。

| 子项 | 做什么（低耦合高内聚 + Tool Consolidation + Context Engineering） | 减法与约束 |
| --- | --- | --- |
| **6A · 工具面减脂 + 单次并行全套分析批处理 + 模块瘦身** | ① **清理死代码与双层转接**：删除 [operation_schemas.py](../../agent/backend/app/agent3/design/operation_schemas.py)（527L）中未暴露给 `vsp_edit` 的历史建模 Op 及配套死校验（[validation.py](../../agent/backend/app/agent3/design/validation.py) 460L）；消除 [design/tools.py](../../agent/backend/app/agent3/design/tools.py) → [model_tools.py](../../agent/backend/app/agent3/model_tools.py)（497L）双层 Schema 转接，以公开工具作为单一定义源（当前含一等 `vsp_render` 共 10 个工具，总 Schema 约 9.5 KB，严格受控在 **≤ 15 工具 / ≤ 10,500 B**）；<br>② **Tool Consolidation（压缩 LLM 轮次）**：扩展现有 `vsp_analyze` 支持在同一冻结快照上**单次调用并行执行多模态列表**（如 `analyses: ["comp_mass", "parasite_drag", "vspaero_sweep", "vspaero_stability"]` + 可选 `wave_drag`），在浏览器 WorkerPool / Native Sidecar 并行求解并返回统一摘要；支持 `design_ledger` 单次调用完成 `buildup + dynamics` 联动合成，将 6–7 轮串行往返压缩至 **1 次调用**；<br>③ **消除无效探查 + 顺手补齐**：在 `agent/skills/` 前置极简非机型绑死的《多物理闭环调用速查》（精确参数键名、CST/ModeMgr/`vk.batch()` 惯用法）；在 [sizing_opti.py](../../agent/backend/app/engineering/sizing_opti.py) 燃油分支补充 `bsfc_kg_kw_hr`（涡桨/活塞）等效 TSFC 换算；合并 `agent3/engineering/`（1,465L）与 `agent3/design/` 重复代码，拆分原 `skills.py`（782L，现 [skill_registry.py](../../agent/backend/app/agent3/skill_registry.py) / `skill_parser.py` / `skill_custom.py`）与前端 [agentStore.ts](../../web/frontend/src/domain/agent/agentStore.ts)（已替代原 `useAgentThread.ts`）。 | 公开工具受控在 **≤ 15 个**（当前 10 个）、总 Schema **≤ 10,500 B**、`unavailable_actions == []`；新建/拆分文件严格 ≤ 350L，Python & TS 保持 0 环依赖。 |
| **6B · 人工改模自动增量感知（FLTK / 3D ↔ Agent）** | 在前端监听传统 FLTK 镜像 / 3D 视口的参数与拓扑变更，利用 Step 2 已落地的原生 `agentParmSnapshot` 计算相对上一轮对话的**结构化参数增量 Diff（< 500 B）**，自动随下一条用户消息透传给 Agent；用户手动拖完机翼或改完尾翼安装角后直接追问，Agent 零冗余探测即可精准响应。 | 只传变更项（`(geom, group, parm, old -> new)`）与修订号，绝不塞整棵模型树污染上下文。 |
| **6C · 设计树血缘 + 复合脚本 + 视觉自检** | ① 为 Ledger 候选增加 `parent_candidate_id` 与变更决策摘要，在 [DesignTreePane.tsx](../../web/frontend/src/features/engineering-deck/DesignTreePane.tsx)（已替代原 `LedgerPanel.tsx`）展示轻量分支树，支持任意分叉对比与一键回滚；<br>② 引导 Agent 采用 **Programmatic Tool Calling**（单次 `vsp_python` 完成「CST 写入 → 拓扑构建 → `vk.trim()` 配平」），大幅改模后用原生三视图/Cp 渲染做视觉几何干涉自检。 | 复用现有 SQLite 迁移框架（向后兼容历史库，`test_safe_migrations.py` 全绿）；严禁引入 E1–E9 启发式中间件。 |
| **6D · 一键导出设计评审工程包** | 在前端交付栏与后端导出路由新增“导出设计评审包（`.zip`）”：零重算直接打包当前采纳候选的 `.vsp3`、`.des`、可复现 `vspkit .py`、选配 CAD（STEP/STL/Cart3D `.tri`）、关键 SVG 图表与自包含 Markdown/HTML 工程评审报告（完整记录任务指标、约束/重量/操稳/Pareto 结果与每项证据 SHA-256 溯源链）。 | 纯聚合既有不可变 Artifact 与 Ledger 快照，不引入额外渲染服务或重型 PDF 依赖。 |

**Step 6 验收标准**：
- `measure_tool_schemas.py` 实测：**≤ 15 工具（当前 10 工具含一等 `vsp_render`）、总 Schema ≤ 10,500 B、`unavailable_actions == []`**；
- **真实 LLM 端到端全闭环基准（压实延迟）**：使用同一实盘模型（`deepseek-v4.1-flash`）从零跑完完整非纯电概念设计全闭环（`airfoil` → CST 3D 建模 → `vsp_analyze` 并行多模态批处理 → `buildup + loads_weight + dynamics + mission_closure` → 导出设计评审包），独立 OpenVSP 复开 `.vsp3` 校验无误，且**全闭环完整收尾（不再超时）**、有效工具轮次显著压缩；
- 真实浏览器 E2E：人工在 FLTK 镜像改动翼展/重心后直接追问，Agent 首轮零冗余探测识别精确 Diff；设计树分支对比/回滚与设计评审包 `.zip` 导出并独立复开全通过；
- 新增单元测试数 = **0**。

---

### Step 7 · 测试与 E2E 终极极简收口

**为什么放在最后收口**：等 Step 4–6 全部稳定后，一次性把全仓碎片化历史 E2E 与过时前端 mock 单测彻底清仓，建立长期低维护成本、高信噪比的唯一真实验证体系。

| 类别 | 清理与保留清单 | 目标效果 |
| --- | --- | --- |
| **收敛为 4 条互补黄金 E2E** | 合并 [web/frontend/scripts/e2e/](../../web/frontend/scripts/e2e) 现有 16 个脚本（~4,970L）为 4 条零重叠黄金套件：<br>1. **`e2e-modeling-interop.mjs`**：自由拓扑、`AdvLink/VarPreset/Mode/.des`、CST 翼型、`vk.batch()`、FLTK/3D 人工改模增量感知、传统 Python 控制台 1:1 复现；<br>2. **`e2e-aero-mdo-ledger.mjs`**：通用多推进筛选（电/油/eVTOL）、`NeuralFoil`→CST、Class II 重量/CG 游移/$V-n$、原生 `MassProp(Ixx..Iyz)+ParasiteDrag+VSPAERO(sweep+stab+lod)+WaveDrag`、动态模态特征值、FLTK `.polar` 纳管与失效链；<br>3. **`e2e-dual-executor-resilience.mjs`**：Browser WASM（SIMD + `liveApiBatch`）vs Linux Native OpenMP Sidecar 全模态数值一致性、断网续跑、Docker 重启持久化、设计树回滚与评审包导出；<br>4. **`e2e-agent-real-llm-suite.mjs`**：统一 12 用例分层真实大模型端到端评测（跨构型概念设计、人工改模钉死、52 件 AdvLink、不稳定修复、Pareto 3D 核验、反幻觉与独立 OpenVSP 复开验真）。 | 删除 11+ 个按开发阶段堆叠的历史 E2E 脚本（`agent-phase1/2`、`agent-step2/3`、`agent-engineering-ui`、`agent-platform-*`、`agent-memory-stress`、`agent-propulsion-coupling`、`universal-*`、`agent-concept-native-reopen`）及 `fixtures/stage1/`。 |
| **清理冗余前端 / C++ Mock 单测** | 按 [AGENTS.md](../../AGENTS.md) 规则，删除被上述真实浏览器 E2E 完全覆盖的内部 mock 单元测试：<br>• [web/frontend/src/modeling/](../../web/frontend/src/modeling) 下 14 个服务 mock 单测（~3,860L）；<br>• [web/frontend/src/api/](../../web/frontend/src/api) 下冗余 `wasmEngine` mock 单测（仅留无法被 E2E 稳定复现的极简二进制/并发边界）；<br>• `web/wasm/tests/error_drain_test.cpp`（保留真实引擎版 [error_drain_real_test.cpp](../../web/wasm/tests/error_drain_real_test.cpp)）。 | 消除脆弱 mock 维护税，测试资产 100% 指向真实用户与物理结果。 |
| **最小不可替代硬守卫（永久保留）** | ① [test_safe_migrations.py](../../agent/backend/tests/test_safe_migrations.py)（SQLite 升级与向后兼容）；<br>② [production_guard/run.cmake](../../web/wasm/tests/production_guard/run.cmake)（生产构建禁用测试宏）；<br>③ [check-native-modules.mjs](../../web/frontend/scripts/build/check-native-modules.mjs) + [audit_live_api.py](../../web/wasm/engine/audit_live_api.py)（上游 Python 与 live API 契约一致）；<br>④ [check-python-cycles.py](../../scripts/check-python-cycles.py)、前端 `typecheck / check:cycles / build`、[check-doc-links.py](../../scripts/check-doc-links.py)、[measure_tool_schemas.py](../../agent/evals/measure_tool_schemas.py)、[queue_turn_test.py](../../web/wasm/tests/queue_turn_test.py)；<br>⑤ [smoke.sh](../../deploy/docker/smoke.sh) + [browser-smoke.mjs](../../deploy/docker/browser-smoke.mjs)（Docker 部署冒烟）与极简二进制解码校验（VSPM / ADB）。 | CI 快速、稳定、零假绿，覆盖全部真实不可恢复风险边界。 |
