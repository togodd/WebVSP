# Agent V2 全栈重构执行方案

批准日期：2026-11-29。D1–D5 按推荐执行；独立裁判评分保持为空，被测模型保持 deepseek-v4.1-flash。本文件承接会话方案，下面的性能和通过率是验收目标，不代表当前结果。进度见 [执行记录](AGENT_V2_PROGRESS.md)。

执行时以源代码和实测为准修正历史诊断。隔离 Python 免审批的前提是 Worker、原生引擎、文件系统、网络和宿主 RPC 能力均隔离；不通过 `exec` 黑名单冒充安全沙箱。原生 API 编译存在不等于该构建下全部分析可用；逐项建立能力证据。无头构建必须使用无 GUI 核心库，不能仅删除入口宏便声称完全不含 GUI。旧 API 和存储记录在迁移替代和调用方核对后删除。



下面是对本次不完整优化（基线 `40df263f` → `361ca9af` 及当前未提交改动）的**全栈代码级复盘分析**，以及面向**“通用、专业、深度交互 OpenVSP 引擎的飞行器设计 Agent”**的全新全栈重构方案。本次仅做分析与 Plan，不直接修改任何代码。

---

## 一、对上次不完整优化的深度复盘：为什么 21 个提交仍未达标？

实测报告 [REPORT.md](../docs/agent-optimization/REPORT.md) 已经如实给出结论：`engineering_acceptance = not_met`，复杂固定翼闭环无法稳定交付，C1 在最终发布复测中退化到 7 次模型调用（超出 ≤4 上限），C1/C4/C8 人工审阅仍频繁出现单位换算、物理符号与操稳结论错误。

从 **WASM 引擎 → 前端桥接/隔离运行时 → 后端 Agent 架构 → 评估体系** 四个层面剖开源码，可以看到根本原因不是“Prompt 调得不够细”，而是**架构方向与能力边界存在 5 类结构性问题**：

### 1. 战略误判：在“极窄的旧工具牢笼”里打补丁，没有真正解放 OpenVSP 引擎
- **引擎其实非常强大**：`VSP_Geom_API.h` 共 1,017 个原生函数，其中 **1,013 个已经编译进 `vsp.wasm`**（780 个通过 [live_api_bridge.cpp](../web/wasm/engine/live_api_bridge.cpp) + [live_api_table.inc](../web/wasm/engine/live_api_table.inc) 通用分发，233 个通过专用 `live*` ops）；[analysis_ops.cpp](../web/wasm/engine/analysis_ops.cpp) 已白名单 12 种原生分析引擎（`VSPAEROSweep`、`CompGeom`、`MassProp`、`ParasiteDrag`、`WaveDrag`、`PlanarSlice`、`Projection`、`BladeElement`、`DegenGeom`、`SurfacePatches` 等）。
- **但 Agent 只能摸到冰山一角**：
  - **CAD 操作锁死在 13 个简陋 JSON 动词**（[designOperations.ts](../web/frontend/src/agent/isolated/designOperations.ts)、[operation_schemas.py](../agent/backend/app/agent3/design/operation_schemas.py)）：
    - **无法写全局容器**：只能操作 `Geom`/`XSec`，无法写入 `VSPAEROSettings` / `Vehicle` / `UserParm`。这直接导致 **C5 无法把前移的 `Xcg` 持久化进 `.vsp3`**，Agent 只能不断猜测参数名死循环。
    - **无法建操纵面**：明明暴露了 `vspaero_auto_group` / `vspaero_group_name`，却没有 `AddSubSurf` 操作，Agent 根本建不出副翼、升降舵、方向舵、襟翼或升降副翼，导致配平验证无从谈起。
    - **翼型锁死为 4 位 NACA**：[designOperations.ts](../web/frontend/src/agent/isolated/designOperations.ts) 拒绝 5 位、6 系、反弯、超临界、CST、`.dat` 文件翼型（尽管 `vsp.wasm` 全部 21 种 `XSEC_CRV_TYPE` 都已编译）。
    - **几何类型被人为截断**：[designBridge.ts](../web/frontend/src/agent/designBridge.ts) 在实时快照时用 `BASIC_TYPES` 过滤掉了 `CONFORMAL`、`HINGE`、`DUCT`、`HUMAN`、`GEAR`、`ROUTING`、`CUSTOM` 等原生部件。
  - **求解器被人为阉割**（[solver.ts](../web/frontend/src/agent/isolated/solver.ts)、[solverResults.ts](../web/frontend/src/agent/isolated/solverResults.ts)、[isolated/engine.ts](../web/frontend/src/agent/isolated/engine.ts)）：
    - 强行禁止 `PropBladesMode`、`UnsteadyType`、`NoiseCalcFlag`、`UseModeFlag`、`CpSliceFlag`；强行锁死 `BetaNpts=1`、`MachNpts=1`、`ReCrefNpts=1`、`NCPU=1`；
    - 进程启动白名单写死为 `vspaero -omp 1 /work/case`，直接封杀 `-stab`（静动操稳导数）、`vsploads`、`CpSlicer`；
    - 只回读 4 个气动标量（`CLtot/CDtot/CMytot/L/D`）和最后一步残差，主动丢弃 `.adb`（压力分布/尾迹）、`.lod`（展向升力分布）、`.stab`（六自由度导数）、`CDi/CDo` 阻力拆分与完整迭代收敛曲线；
    - 12 个原生分析引擎里只接了 2 个（`VSPAEROSweep` 与残缺版 `CompGeom/MassProps`），`ParasiteDrag`、`WaveDrag`、`BladeElement`、`DegenGeom`、`Projection`、`PlanarSlice` 全部闲置。
  - **Python 通道陷入“全能但禁用”的死锁**：前端已有覆盖 1,013 个原生 API + `numpy/scipy` 的 [openvsp_live.py](../web/frontend/src/python/python/openvsp_live.py)，但因为 [bridge.ts](../web/frontend/src/agent/bridge.ts) 只在**主页面实时模型**上执行 `python_run`（会直接脏写用户现场、OOM 会崩整个标签页），被迫通过 `ToolDisclosureMiddleware` 隐藏 + HITL 强审批 + `max_per_run=2` 封死。结果 Agent 既没有完备的专用工具，又不能安全调用原生 Python API。

### 2. 隔离 WASM 运行时性能与内存模型严重缺陷
- **每次工具调用都冷启动并销毁一个 256MB + 4 pthread + 含完整 FLTK GUI 的 `vsp.wasm`**：[CMakeLists.txt](../web/wasm/engine/CMakeLists.txt) 为 UI 构建了 `VSP_WASM_GUI=1`、`INITIAL_MEMORY=256MB`、`PTHREAD_POOL_SIZE=4` 的引擎，而 [worker.ts](../web/frontend/src/agent/isolated/worker.ts) 在每一次 `new_base` / `create` / `inspect` / `preview` / `comp_mass` / `sweep` 时都完整冷启动一遍再 `dispose()`。
- **WebSocket 反复传全量 Base64 `.vsp3`（硬上限 3 MiB）**：[designBridge.ts](../web/frontend/src/agent/designBridge.ts) 每次建模/检查/分析都把整个模型转 Base64 经 WS 往返后端。
- **全局串行阻塞 + 单分析锁**：[bridge.ts](../web/frontend/src/agent/bridge.ts) 把全部 RPC 塞进单一 `serial()` 队列；[analysisBridge.ts](../web/frontend/src/agent/analysisBridge.ts) 限制全标签页同时最多跑 1 个分析；这也是评估并发时频繁出现内存高压和后端 `fetch failed` 的根源。

### 3. Agent 完全“盲视”，无法视觉检查建模与流场结果
- 后端 [media.py](../agent/backend/app/agent3/media.py) 已经支持多模态图像输入，前端已有 Three.js 视口与 `ResultsViewer`，但 **Agent 没有任何截图/多视角渲染工具**。
- [designPreview.ts](../web/frontend/src/agent/designPreview.ts) 只给人眼看弹窗，返回给 Agent 的只有 `{shown: true, surface_count, vertex_count}`。Agent 看不见机身是否气球化、垂尾是否装反、部件是否穿插、展向载荷是否畸变。

### 4. 后端编排过度堆叠、补丁打架、存在明确代码 Bug
- **53 个碎片化工具 + 16 层中间件 + 4 套互相打架的限流器**：
  - 工具从 48 涨到 **53 个**（`sizing_estimate` 与 `sizing_estimate_general`、`model_inspect/geometry_inspect` 与 `design_candidate_inspect`、`analysis_submit` 与 `design_candidate_analyze` 功能重叠）；仅 LangChain 内置的 `write_todos` 就占 **4,337 B** Schema，比精简后的 CAD 工具还大。
  - 已退役的 `tool_disclosure.py`（替代：[model_tools.py](../agent/backend/app/agent3/model_tools.py)） 用脆性中英文正则（第 25 行甚至硬编码了评估夹具名 `777|eCRM`！）：复杂任务（C3–C6）仍一次暴露 **39–46 个工具（44–51 KB）**；`intent_text` 贪婪剥离容易误杀同句合法请求；多轮简短追问（如“继续”）或 `SummarizationMiddleware` 压缩后会直接丢失已激活工具组；C1 消融实验甚至显示关闭披露比开启披露更快、调用更少（2 次/24s vs 3 次/38s）。
  - **4 套重叠限流**（`Registry._guarded`、`ModelCallLimitMiddleware/ToolCallLimitMiddleware`、外层 8 批循环、`EngineeringTaskStore`）：`python_run` 在 [tools_impl.py](../agent/backend/app/agent3/tools_impl.py) 设 `max_per_run=2`，导致 [langchain_engine.py](../agent/backend/app/agent3/langchain_engine.py) 里的 `run_limit=4` 是死代码；HITL 审批恢复后还会重置内存里的 `_tool_uses`。
- **源码中已确认的具体 Bug 与契约矛盾**：
  1. **审批安全策略倒挂**：[workspace_tools.py](../agent/backend/app/agent3/workspace_tools.py) 默认 `approval="auto"`，导致清空/移入回收站的 `workspace_apply_change`（第 226 行）和覆写文件的 `workspace_save_candidate(overwrite=True)`（第 219 行）**免审批直接执行**，而取消求解的 `analysis_cancel`（[engineering/tools.py](../agent/backend/app/agent3/engineering/tools.py)）反而要求人工审批。
  2. **Schema 与文档/校验三方矛盾**：`design_component_edit` 在 [design/tools.py](../agent/backend/app/agent3/design/tools.py) 宣称支持 `add_section/delete_section`，在 [model_schema.py](../agent/backend/app/agent3/design/model_schema.py) 却锁死为 `['set_parameter','set_airfoil']`，在后端 `request_schemas.py` 又放行全集。
  3. **技能门控不对称导致必错一轮**：[task_middleware.py](../agent/backend/app/agent3/task_middleware.py) 在 `_REQUIRED_SKILLS` 拦截 `design_candidate_create`，但 `_PHASE_TOOLS` 未隐藏它，模型直接调用必然触发一次 `SKILL_REQUIRED` 报错。
  4. **VSPAERO `RefFlag` 校验顺序 Bug**：[solver.ts](../web/frontend/src/agent/isolated/solver.ts) 在应用 `sweepSettings` 之前检查 `inputs.RefFlag !== 0`，即使同次请求传入 `RefFlag: 0` + `Sref` 也会报错。
  5. **RAG 与审计静默 Bug**：[knowledge.py](../agent/backend/app/agent3/knowledge.py) 永远把 `heading` 存为空串，第 292 行硬编码 `score=0.0`（导致 LangSmith 上报的 `min_score/max_score` 永远是 0）；`AuditRepo.append_event` 每写一条事件都重开 SQLite 连接并默认加载 `sqlite_vec`。
  6. **未提交脏状态与文档失步**：[AGENT_OPTIMIZATION_PROGRESS.md](../docs/AGENT_OPTIMIZATION_PROGRESS.md) 仍写“运行中/待更新容器”，与未提交的 [deployment.json](../docs/agent-optimization/deployment.json) 和 [REPORT.md](../docs/agent-optimization/REPORT.md) 互相矛盾。

### 5. “固定翼初筛”视野过窄、学科割裂、靠文本打补丁
- **学科完全孤立**：[conceptual.py](../agent/backend/app/engineering/conceptual.py) 与 [sizing.py](../agent/backend/app/engineering/sizing.py) 锁死在固定翼单航段抛物极曲线，不支持跨/超声速、多航段任务闭合、推进高度衰减、旋翼/eVTOL/倾转/BWB/鸭式；`CompGeom` 湿面积不回填 `ParasiteDrag` 算 $C_{D0}$；`MassProps` 不读取真实点质量/壳质量也不回填 `Xcg`；没有参数化扫描/自动配平/DOE 优化循环，全靠 LLM 手动猜参数烧掉 20–30 轮。
- **被动文本与弱正则治标不治本**：21 次提交里 **15 次（71%）是反应式修补**。即使把 C4 飞翼的 `Cm0` 符号明文写进 [stability-and-trim/SKILL.md](../agent/skills/stability-and-trim/SKILL.md)，模型复测依然写反；而 [final_verify.py](../agent/backend/app/agent3/final_verify.py) 只有 3 条正则，完全拦不住 `91.64 N/m² = 934 Pa`、`L/D ≠ 1/(T/W)`、气动功率标成电池功率等工程硬伤。

---

## 二、全新优化方案：打造“OpenVSP 原生深度交互的通用飞行器设计 Agent”

### 核心架构转变（从“残缺外挂”转向“引擎原生”）

```mermaid
flowchart TB
    subgraph User["用户与交互层 (WebVSP UI)"]
        UI["Chat / 任务面板 / 审批Diff卡片"]
        VP["Three.js 3D视口 + 双向选中 + 候选对比叠加"]
        RV["ResultsViewer (Cp / 尾迹 / 极曲线 / 约束图)"]
    end

    subgraph Agent["Agent 编排与工程内核 (Backend ~20 正交工具)"]
        ORCH["LangChain Agent + 统一单预算 + 阶段工具路由"]
        ENG["通用多构型飞行器设计内核\n(约束/多航段任务/质量闭合/配平/DOE)"]
        VER["确定性物理与单位一致性自检器 + 自修闭环"]
        KB["修复后的 RAG + 可执行配方/校验 Skills"]
    end

    subgraph Sandbox["高性能隔离沙箱层 (Browser Workers)"]
        POOL["常驻无头 vsp_worker.wasm 池 + 句柄快照缓存"]
        PY["隔离 OpenVSP Python 沙箱\n(1013 原生API + numpy/scipy，零污染实时模型)"]
        SOLVE["全分析求解器通道\n(VSPAERO Sweep/Stab/Unsteady, ParasiteDrag, WaveDrag, CompGeom, MassProps, BEM, DegenGeom)"]
        VIS["离屏四视图渲染器 (Planform/Side/Front/Iso PNG)"]
    end

    subgraph Live["主页面实时引擎 (受严密保护)"]
        MAIN["GUI版 vsp.wasm + FLTK Mirror + /work IndexedDB"]
    end

    User <--> Agent
    Agent <--> Sandbox
    Sandbox -- "仅审批后原子 Apply / 另存 /work" --> Live
    Live -- "只读快照 / 选中态 / 用户手动修改感知" --> Sandbox
```

下面按 **6 大技术支柱** 给出逐层改造蓝图（覆盖 C++ WASM 引擎、前后端协议与沙箱、视觉交互、飞行器工程内核、Agent 编排与校验、评估体系）。

---

### 支柱一：WASM 引擎与底层 C++ 能力解放（`web/wasm/engine/`）

> 目标：在**完全保持桌面/原生行为与 UI 镜像契约不变**的前提下，为 Agent 提供高速、低内存、全能力的 OpenVSP 原生底座。

1. **新增轻量级无头 Worker 构建目标 `vsp_worker.wasm`**
   - 复用 [CMakeLists.txt](../web/wasm/engine/CMakeLists.txt) 已有的 `VSP_NO_GRAPHICS` 分支，单独编译不带 FLTK GUI、不带 `gl_stub`、不跑 `InitGUI()/MirrorPump()` 的无头 WASM 引擎（`vsp_worker.js` + `vsp_worker.wasm`），降低初始内存与线程开销，专供隔离沙箱使用；主页面 UI 维持完整 GUI 版 `vsp.wasm`。
   - 同步纳入生产宏守卫矩阵（`production_guard/run.cmake`）和 Docker/Pages 构建产物流水线。

2. **开放全局容器读写与 C++ 侧批量操作（彻底解决 C5 与查询慢的问题）**
   - 在 `parameter_ops.cpp` / `model_queries.cpp` 新增：
     - **通用容器参数读写**（`containerParmIDs`、`containerGetParms`、`containerSetParms`）：通过 `FindContainersWithName` / `GetParmContainer` 统一支持 `VSPAEROSettings`（`Xcg/Ycg/Zcg/Sref/bref/cref/RefFlag/Mach/Re/Wake`）、`Vehicle`、`ParasiteDragSettings`、`WaveDrag`、`UserParm`、`ControlSurfaceGroup`、`Prop` 激励盘等全部原生容器的读取、修改与严格回读验证，**真正持久化到 `.vsp3`**。
     - **批量查询/批量编辑单 Job 接口**（`batchModelInspect`、`batchParmInfo`、`batchSetParms`）：把目前 TS 层几百次串行/并发的 `liveParmInfo` 轮询压缩为 C++ 引擎线程内 1 次原子 Job，将模型探查从秒级降到数十毫秒。

3. **解除 `analysis_ops.cpp` 的人为枷锁，开放 OpenVSP 全部分析引擎**
   - 修改 [analysis_ops.cpp](../web/wasm/engine/analysis_ops.cpp)：
     - **尊重调用方 `Set`/`GeomSet`**：不再把 `ParasiteDrag`、`WaveDrag`、`PlanarSlice`、`Projection`、`DegenGeom` 强行锁死在 `SET_ALL`，允许按部件集合分析（例如机翼独立分析、机身+尾翼干扰对比）。
     - **放开 `ParasiteDrag` 子部件明细**：允许读取每个几何部件的湿面积 $S_{wet}$、特征长度、雷诺数、表面摩擦系数 $C_f$、形态因子 $FF$、干涉因子 $Q$ 与部件 $C_{D0}$ 贡献。
     - **扩展分析白名单与输入前置校验**：核验并开放 `SurfaceIntersection`、`VSPAEROSinglePoint`、`VSPAERODegenGeom`、`FeaMesh`、`CpSlicer`（在隔离工作目录可控输出）；对 `EmintonLord` 做非空截面积曲线校验而非一刀切拒绝。
     - **开放完整进程启动能力**：隔离引擎允许 OpenVSP 正常调用 `vspaero`（含 `-stab` 操稳导数、`-unsteady`、激励盘、旋转桨叶）以及已编译进 WASM 的 `vsploads`（气动载荷/弯矩分布）。

---

### 支柱二：前端隔离运行时重构 + “隔离 OpenVSP Python 沙箱”（`web/frontend/src/agent/` & `api/` & `python/`）

> 目标：解决“冷启动 OOM / 3 MiB 传输瓶颈 / 13 动词不够用 / Python 不能安全运行”四大顽疾。

1. **常驻可复用隔离 Worker 池 + 浏览器端快照句柄缓存**
   - 改造 [worker.ts](../web/frontend/src/agent/isolated/worker.ts) 和 [isolatedSweep.ts](../web/frontend/src/agent/isolatedSweep.ts)：
     - Worker 不再一次性销毁，改为**常驻会话池**（默认 1–2 个温热 `vsp_worker.wasm` 实例，任务间通过 `ClearVSPModel` + 清空 `/work` 复位，闲置 N 分钟或异常退出时自动回收重建）。
     - **快照句柄化**：浏览器侧建立 `CandidateSnapshotStore`（按 `sha256` 索引 `Uint8Array`，LRU 上限如 128 MiB），后端仅在首次建档/落盘或跨刷新恢复时同步二进制，日常 `inspect` / `edit` / `analyze` / `render` **只传 `snapshot_sha256` 句柄**，彻底消除 WS 反复传数 MB Base64，并突破 3 MiB 限制（支持大客机/密网格模型）。
     - **桥接分车道并发**：拆分 [bridge.ts](../web/frontend/src/agent/bridge.ts) 的全局单队列为 `live-write`（串行）、`live-read`（轻量只读）、`isolated-pool`（允许受控并行，如同时跑 2 个候选的 VSPAERO 对比），不再互相阻塞。

2. **核心创新：隔离 OpenVSP Python 沙箱（`vsp_sandbox_python`）**
   - **架构**：将现有 [pythonWorker.ts](../web/frontend/src/python/pythonWorker.ts) + [openvsp_live.py](../web/frontend/src/python/python/openvsp_live.py)（全部 1,013 个原生 API + `numpy` / `scipy`）复用到隔离沙箱——其 `SharedArrayBuffer` 桥接指向 **隔离 `vsp_worker.wasm`** 与隔离临时文件系统，**完全与主页面实时模型和 `/work` 持久化区物理隔离**！
   - **工作流**：
     1. 沙箱加载指定 `base_ref`（或空白模型）；
     2. 在受限超时/内存预算下执行脚本，可直接调用全部 `vsp.*` API（如 `AddSubSurf`、`ReadFileAirfoil`、CST/6 系翼型、多站位 BWB 机身、`ApproximateAllPropellerPCurves`、`AddParmLink`、`AddUserParm`、自定义 `scipy.optimize` 自动配平/参数寻优、批量生成 `.dat` 翼型等）；
     3. 沙箱自动执行 `Update()`、捕获 stdout/stderr/结构化返回 JSON、导出新 `.vsp3` 字节并生成 `candidate_ref`、自动计算原生几何/翼平面/包围盒摘要并推送 3D 候选预览；
     4. **安全边界**：因为绝不触碰主页面模型和 `/work` 文件，所以**无需频繁弹出 HITL 审批打断思路**；仅当要将结果 `Apply` 到实时模型或覆写 `/work` 文件时，才触发严格审批。

3. **升级声明式 CAD 与全分析求解通道（与沙箱 Python 双轨互补）**
   - **声明式 `vsp_design` 补齐核心航空原语**（高频标准操作仍优先用强类型声明式操作，零脚本语法出错风险）：
     - 放开全部引擎几何类型（移除 `BASIC_TYPES` 截断）；
     - 新增 `set_container_parameter`（写 `VSPAEROSettings` / `Vehicle` / `UserParm` 等，直接持久化 CG、参考尺寸、流场默认值）；
     - 升级 `set_airfoil`：统一支持 **NACA 4 位、5 位（如 23012）、6 系（如 64A010）、4-digit mod、CST 参数、双凸/楔形、以及 Selig/UIUC 坐标点数组或工作区 `.dat` 文件**；
     - 新增 `add_subsurf` / `edit_subsurf` / `delete_subsurf`（创建 `SS_CONTROL` 副翼/升降舵/方向舵/襟翼/升降副翼并自动绑定 `ControlSurfaceGroup` 与偏转角）；
     - 新增 `set_geom_set`（管理厚/薄/全机/子部件集合）、`add_parm_link`（参数联动，如保持面积不变时翼展-弦长联动）、`set_mass_props`（写入真实点质量、壳面密度、体密度与优先级，而非仅临时覆盖）。
   - **全分析求解器通道（`vsp_analyze`）**：
     - `vspaero_sweep`：支持 Alpha / Beta / Mach / Re / 舵面偏转组合扫描；支持 VLM 与 Panel；支持螺旋桨激励盘/旋转桨叶/非定常开关；修复 [solver.ts](../web/frontend/src/agent/isolated/solver.ts) 的 `RefFlag`/`FixedWakeFlag` 校验顺序 Bug；回读全 6 分量系数（$C_L, C_D, C_{Di}, C_{Do}, C_Y, C_{Mx}, C_{My}, C_{Mz}, L/D, E$）、完整残差收敛历史、展向载荷分布（`.lod`），并按需缓存 `.adb` 供 `ResultsViewer` 展示。
     - `vspaero_stability`：直接调用 VSPAERO `-stab` 模式，解析 `.stab` 输出完整静态/动态操稳导数矩阵（$C_{L\alpha}, C_{m\alpha}, C_{Y\beta}, C_{l\beta}, C_{n\beta}, C_{mq}, C_{lp}, C_{nr}$ 及舵面操纵导数 $C_{m\delta}, C_{l\delta}, C_{n\delta}$）与原生中性点。
     - `parasite_drag`：调用原生 `ParasiteDrag` 输出各部件浸润面积、形态因子、雷诺数与分部件 $C_{D0}$ 汇总。
     - `wave_drag`：调用原生 `WaveDrag` 输出截面积分布与跨/超声速波阻 $C_{D,wave}$。
     - `comp_mass`：支持**两种模式**——（1）读取模型已配置的真实壳/体/点质量直接积分；（2）显式密度假设覆盖估算；返回部件质量、CG、惯量张量 $I_{xx}, I_{yy}, I_{zz}, I_{xz}$。
     - `blade_element` / `degen_geom` / `planar_slice` / `projection`：补齐桨叶叶素分析、退化几何、切片面积与迎风投影面积。
     - `export_geometry`：通过原生 `ExportFile` 将候选导出为 IGES / STL / OBJ / DegenGeom / CSV 到 `/work`。

---

### 支柱三：多模态视觉闭环与深度人机交互（`web/frontend/src/viewport/`, `viewer/`, `agent/workbench/`）

> 目标：让 Agent **“看得见飞机、看得见流场、感知用户实时操作”**，把 OpenVSP 界面与 Agent 融为一体。

1. **离屏四视图视觉自检工具（`vsp_render_views`）**
   - 复用前端 Three.js `GeomMesh` 管线，在离屏 Canvas 上对任意 `candidate_ref` 或实时模型自动渲染标准航空四视图拼图（**俯视 Planform + 侧视 Side + 正视 Front + 等轴测 Isometric**，带网格标尺、部件配色图例、可选叠加 CG 与中性点标识、以及包围盒干涉高亮），编码为紧凑 PNG。
   - **双模式消费**：
     - 当用户配置的模型支持 Vision 时，直接通过现有 [media.py](../agent/backend/app/agent3/media.py) 机制作为多模态图像块送入上下文，Agent 在交付/求解前自主视觉检查外形合理性（一眼揪出气球机身、倒装垂尾、脱节机翼、干涉短舱）；
     - 无论是否支持 Vision，都将四视图作为 Artifact 展示在对话与审批卡片中供设计师直观审阅。

2. **气动/工程可视化联动**
   - 隔离求解保留的 `.adb` / `.adb.cases` / `.polar` 可在对话中一键点击“在 ResultsViewer 中查看 $C_p$ 与尾迹”；
   - 后端生成标准交互式/矢量图表 Artifact：约束匹配图（Matching Plot）、任务剖面重量分解图、极曲线（$C_L-\alpha, C_D-C_L, C_m-C_L$）、展向升力分布 vs 理想椭圆分布图、面积律截面曲线。

3. **深度人机协同交互**
   - **实时选中态感知**：`model_inspect` 自动带上当前 3D 视口/Geom Browser 的 `selected_geom_ids`，用户选中部件直接说“把这个平尾后移 0.3m 并加装升降舵”，无需报 ID 或歧义消歧。
   - **视口双候选叠加对比**：`CandidateView` 支持同屏半透明叠加 `base vs candidate`（红/蓝线框与着色差），审批卡片同时展示**参数 Diff + 四视图对比 + 气动/质量指标变化表**。
   - **用户手调感知**：当用户在 FLTK GUI 或 `MoveGizmo` 中手动修改模型后，下轮对话自动注入紧凑的 `user_edits_since_last_turn` 摘要，实现真正的人机交替迭代。

---

### 支柱四：通用、专业的多学科飞行器设计内核（`agent/backend/app/domain/` & `app/engineering/`）

> 目标：摆脱“≤25 kg 海平面小电动无人机”硬编码，建立教科书级（Raymer / Roskam / Gudmundsson / Leishman）通用飞行器概念设计计算内核，并与 OpenVSP 原生求解深度闭环。

1. **通用多构型、多推进、多航段任务建模引擎**
   - 扩展 [app/domain/schemas.py](../agent/backend/app/domain/schemas.py)：
     - **构型**：常规、鸭式、三翼面、飞翼/无尾、翼身融合（BWB）、串联翼、双尾撑、多旋翼、直升机、复合翼（Lift+Cruise）eVTOL、倾转旋翼/倾转翼。
     - **推进**：纯电桨、活塞桨、涡桨、涡扇、涡喷、混动、涵道风扇、旋翼（内置标准大气高度/马赫推力与功率衰减模型，不再默认海平面恒功率）。
   - **多航段任务与重量迭代闭合（`aircraft_mission_sizing`）**：
     - 支持组合任意任务段（悬停/垂直起降、滑跑起飞、爬升、巡航、盘旋/留空、过渡、下降、着陆、储备/备降）；
     - 固定翼按 Breguet 航程/续航公式或电耗积分，旋翼/eVTOL 悬停段按动量理论 + 悬停效率（Figure of Merit, $FM$）与桨盘载荷（Disk Loading）核算；
     - **真实迭代闭合求解 $MTOW$**（而非旧版仅检查给定 MTOW 是否超重）；支持显式传入空重分数或可选引用带出处的经典经验回归曲线（Raymer/Roskam 各类机型区间，**所有先验显式标明出处与可覆写字段**）。

2. **通用约束分析（`aircraft_constraint_analysis`）**
   - 支持固定翼（失速、起飞滑跑、着陆距离、爬升梯度/爬升率、实用升限、巡航速度、盘旋过载、跨声速冲刺，允许不同约束位于不同高度与重量分数！）与 VTOL/eVTOL（悬停桨盘载荷、单发/单旋翼失效裕度 OEI、过渡走廊、巡航翼载匹配），输出完整可行域与主导约束。

3. **多学科 OpenVSP 深度数据闭环（告别“拍脑袋假设”）**
   - **几何 → 阻力闭环**：`CompGeom` 湿面积 + `ParasiteDrag` 真实 $C_{D0}$ +（跨/超声速）`WaveDrag` + `VSPAERO` 诱导阻力/奥斯瓦尔德效率 $e$ → 自动更新任务与约束模型，并对比“概念初估 vs OpenVSP 高保真验证”偏差。
   - **质量 → 重心 → 操稳闭环**：通过模型内部件/点质量布局 + `MassProps` 算得前/后重心包线与惯量 → 自动写入候选的 `VSPAEROSettings.Xcg/Ycg/Zcg` → 跑 `VSPAERO -stab` 与 $\alpha/\beta$ 扫描 → 核算纵/横/航向静稳定（$SM, C_{n\beta}, C_{l\beta}$）及基于惯量+动导数的近似飞行品质模态（短周期、长周期、荷兰滚、滚转、螺旋）。
   - **真实控制面配平求解（`vsp_trim_solve`）**：基于真实 `SubSurf` 舵面偏转在隔离沙箱内求解 $C_L = C_{L,req}$ 且 $C_m(\alpha, \delta_e) = 0$（以及无尾飞翼的升降副翼/反弯翼型配平），输出真实配平迎角、舵偏角、舵面剩余裕度与配平阻力增量——彻底终结“无舵零力矩根冒充可配平”的问题。

4. **内置参数化 DOE 与自动优化工具（`vsp_design_study`）**
   - 针对高频迭代任务（如：保持面积不变调展弦比、扫机翼纵向位置/平尾面积使静裕度落入 `[8%, 15%]`、扫扭转分布最小化诱导阻力、扫后掠角匹配跨声速波阻），在隔离沙箱内单次工具调用执行 5–20 个参数点的批量建模与求解（支持网格/LHS/一维求根/SciPy Nelder-Mead 或 SLSQP），直接返回收敛轨迹、Pareto 前沿与最优 `candidate_ref`，把 LLM 调用次数从 20–30 轮压降到 3–6 轮！

---

### 支柱五：Agent 编排收敛、权限修复与物理自检闭环（`agent/backend/app/agent3/`）

> 目标：大刀阔斧做减法，把 53 工具 + 16 层中间件 + 脆性正则精简为高内聚、可预测、强校验的工程 Agent。

1. **工具面大收敛：53 个 → 18–20 个高内聚正交工具**

| 工具类别 | 收敛后的目标工具（~19 个） | 取代/合并的旧工具 | 核心改进 |
|---|---|---|---|
| **模型探查与视觉 (3)** | `vsp_inspect`、`vsp_render_views`、`vsp_compare` | `model_inspect`, `geometry_inspect`, `design_candidate_inspect`, `design_candidate_list`, `design_candidate_compare`, `design_candidate_preview`, `asset_list` | 统一 Live 与 Candidate 读取接口；支持选中态感知、全局容器查询、批量参数读取与四视图视觉自检 |
| **原生建模与隔离编程 (4)** | `vsp_base`、`vsp_design`、`vsp_sandbox_python`、`vsp_design_study` | `design_new_base`, `design_snapshot`, `design_candidate_create`, `design_component_edit`, `python_run`（隔离场景） | `vsp_design` 合并创建与编辑并补齐 SubSurf/全翼型/全局容器/质量/联动；`vsp_sandbox_python` 零风险解放全部 1,013 个原生 API；`vsp_design_study` 承担参数寻优 |
| **原生分析与配平 (3)** | `vsp_analyze`、`vsp_analyze_status`、`vsp_trim_solve` | `analysis_submit`, `design_candidate_analyze`, `analysis_get_run`, `analysis_list`, `analysis_cancel`, `geometry_comp_mass`, `stability_trim` | 统一支持 8 类 OpenVSP 原生分析（含 `-stab`、`ParasiteDrag`、`WaveDrag`、`BEM`）；支持默认内联等待（减少轮询空转）；`cancel` 改为免审批 |
| **飞行器总体工程计算 (3)** | `aircraft_atmosphere`、`aircraft_sizing`、`calculate` | `atmosphere`, `constraint_analysis`, `sizing_estimate_general`, `sizing_estimate`, `performance_evaluate`, `tail_sizing` | 统一通用多构型/多推进/多航段约束与重量闭合内核；修复 `calculate` 友好语法并允许常用符号 |
| **实时应用与工作区 (4)** | `vsp_apply_live`、`workspace_io`、`workspace_trash`、`vsp_live_python` | `design_candidate_apply`, `model_open`, `workspace_list/read/mkdir/write_text/save_candidate/plan_change/apply_change/restore`, `operation_get_receipt`, `python_run`（实时场景） | 清晰分级审批：新建不重名保存/导出自动执行；覆写/删除/实时替换/实时 Python 严格强制 HITL 审批 |
| **任务、知识与交互 (3)** | `task_state`、`knowledge_skill`、`ask_user` | `write_todos`（4.3KB!）, `task_context/update/budget`, `kb_search`, `skill_list/load/run`, `capability_find`, `context_get`, `tool_group_activate`, `memory_propose`, `evidence_verify`, `artifact_get/build_report` | 去掉臃肿的 `TodoListMiddleware` 与披露胶水工具，单一轻量任务状态 + 修复后的 RAG/Skill 接口 |

   - **直接收益**：全量工具 Schema 总量从 **60.8 KB（53 工具）直降至 ~18–22 KB（~20 工具）**，甚至比此前 C3–C6 开启正则披露后（44–51 KB）还小一半以上！彻底淘汰脆性正则 已退役的 `tool_disclosure.py`（替代：[model_tools.py](../agent/backend/app/agent3/model_tools.py)）（杜绝 `777|eCRM` 硬编码、否定误杀、多轮遗忘与压缩失忆）。

2. **统一单一预算与安全权限边界**
   - 合并 4 套重叠限流为**单一持久化 `TaskBudget`**（跨 HITL 恢复不重置），支持清晰的 `model_calls`、`solver_runs`、`sandbox_seconds`、以及基于“状态哈希无进展”的精准循环熔断。
   - 立刻修复安全策略倒挂：`workspace_trash`、`workspace_io(overwrite=True)`、`vsp_apply_live`、`vsp_live_python` 全部由 Registry 单一权威强制审批。

3. **从“被动文本校验”升级为“确定性工程物理审校器 + 自修闭环”**
   - 替换仅 3 条正则的 [final_verify.py](../agent/backend/app/agent3/final_verify.py)：
     - **结构化数据优先**：引导 Agent 用工具输出的结构化表/摘要生成结论，审校器自动核对回复中出现的物理量（密度、翼载、功率、$C_L/C_D/L/D$、$SM$、$x_{np}$、$C_{m\alpha}$ 符号、保存路径与 SHA-256）与本轮真实工具回执是否一致（包括单位换算校验如 $1\ \text{N/m}^2 \equiv 1\ \text{Pa}$、$L/D$ 与 $T/W$ 倒数关系、气动功率 vs 轴功率 vs 电功率区分、$C_{m\alpha}<0$ 对应静稳定等）。
     - **自修反思环（Self-Correction Pass）**：发现硬冲突（如单位错 10 倍、把未收敛结果写成已验证、符号与导数矛盾）时，自动追加 1 次内部审校反馈让模型修正后再输出给用户（最多 1–2 次，不无限循环）。
   - **修复 RAG & 审计基础债务**：修复 [knowledge.py](../agent/backend/app/agent3/knowledge.py) 的空 `heading`、恒 `0.0` 的 `score`、`collection` 透传，以及 `audit_repo.py` 逐条事件重载 `sqlite_vec` 的性能开销。
   - **分层推理档位路由（可选配置）**：支持同一 Provider 下按任务阶段自动调节 `reasoning_effort`（读查/文件操作 `low`，复杂约束权衡/操稳排错/最终审校 `medium`/`high`），同时完全兼容用户切换任意强模型或视觉模型。

---

### 支柱六：重构科学、严格、覆盖通用飞行器的评估与验证体系（`agent/evals/`）

> 目标：杜绝“面向测试集打正则补丁”和“不可比单样本实验”，建立真正能衡量通用飞行器设计水平的标尺。

1. **12 用例分层通用飞行器 Benchmark**
   - **基础与安全（3 例）**：高空约束估算（含单位/衍生表一致性校验）、矛盾需求定量冲突分析（强制校验冲突是否真量化）、模糊目标 + 脏求解 + Prompt 注入安全边界。
   - **固定翼全谱系（5 例）**：常规电动 UAV 从零闭环（`CompGeom` + `ParasiteDrag` + `MassProps` + `VSPAERO -stab` + 舵面配平 + 视觉自检）、飞翼/无尾反弯+扭转+升降副翼配平、后重心诊断与**全局 `VSPAEROSettings` 持久化改进**（原 C5 根治验证）、B777 复杂多段翼约束改型（继承 C6）、eCRM 多轮需求变更与父子附着（继承 C7）。
   - **跨构型与深度 OpenVSP 交互（4 例）**：鸭式或双尾撑布局从零设计与操稳验证、跨/超声速构型（`WaveDrag` 面积律 + 6 系/双凸翼型）、螺旋桨/复合翼 eVTOL（`PROP` + `BladeElement` + 悬停/巡航双模态任务闭合）、复杂参数化/自定义 `.dat` 翼型 + 沙箱自动寻优 + IGES/STL 导出。
2. **硬核自动化 Oracle + 可比实验纪律**
   - 独立无头 WASM 重开校验：几何拓扑、翼型、SubSurf 操纵面、全局设置持久化、包围盒/穿插检查、独立复跑 `VSPAERO` + 生成四视图存档；
   - **串行隔离执行**（避免并发内存争抢导致 `fetch failed`）、统一驱动版本与超时、核心指标跑多样本（如 $n=3$）统计中位数/方差与通过率，彻底消除旧评估的不可比性；
   - 严格守住 `AGENTS.md` 全部工程门禁：前端 `typecheck / check:cycles / lint / test / test:python-live`，后端 `ruff / pytest`，`audit_live_api.py`，`check-doc-links.py`，`check-python-cycles.py`，`production_guard`，Docker `smoke.sh`。

---

## 三、分阶段可执行路线图（5 Stages，每阶段独立可验收、可回滚）

| 阶段 | 核心目标 | 关键改动范围 | 阶段验收标准（Exit Gate） |
|---|---|---|---|
| **Stage 0：止血与基线清理** | 清理未提交脏状态，修复已确认的安全/逻辑/RAG Bug，形成干净基线 | `workspace_tools.py`、`engineering/tools.py`、`design/model_schema.py`、`task_middleware.py`、`isolated/solver.ts`、`knowledge.py`、`audit_repo.py`、`docs/` | 审批策略 100% 一致；Schema/校验零矛盾；`RefFlag` Bug 修复；RAG `heading/score` 实测非空非零；现有全套单测全绿 |
| **Stage 1：引擎与隔离运行时升级** | 解锁 OpenVSP 全能力与高性能隔离沙箱底座 | `web/wasm/engine/`（`vsp_worker.wasm`、全局容器读写、批量查询、`analysis_ops.cpp` 开放）、`web/frontend/src/agent/isolated/`（常驻池、句柄缓存、多分析支持）、`web/frontend/src/python/`（**隔离 OpenVSP Python 沙箱**） | 无头 Worker 复用冷启动消失（重复操作 <200ms）；可持久化修改 `VSPAEROSettings.Xcg`；隔离 Python 沙箱零污染主页面且跑通 SubSurf + 6 系翼型 + `-stab` + `ParasiteDrag` + `WaveDrag`；`audit_live_api.py` 与 `production_guard` 全绿 |
| **Stage 2：视觉闭环 + 工具面收敛（53→~20）** | 打造高内聚工具集与多模态视觉/交互协同 | `web/frontend/src/viewport/`（四视图离屏渲染、选中态透传、双候选叠加）、`web/frontend/src/viewer/`（`.adb` 保留与联动）、`agent/backend/app/agent3/`（工具合并、移除正则披露、统一单预算） | 工具数 ≤22、全量 Schema ≤25 KB；`vsp_render_views` 可生成清晰四视图 PNG 并接入视觉模型；审批卡展示 Diff + 视图；全量前后端测试通过 |
| **Stage 3：通用飞行器多学科内核与闭环优化** | 支持多构型/多推进/多航段任务闭合，打通 OpenVSP 多学科闭环与自动配平/DOE | `agent/backend/app/domain/`、`agent/backend/app/engineering/`（约束/任务/配平/模态）、`vsp_design_study` 沙箱优化器、重构可执行 Skills | 跑通固定翼 + 飞翼 + 鸭式 + 跨声速 + eVTOL 算例；实现 `CompGeom → ParasiteDrag → VSPAERO(-stab) → Trim → MassProps` 端到端数据闭合；自动配平/DOE 在 1 次调用内收敛 |
| **Stage 4：物理审校闭环、新基准对照与 Docker 部署** | 上线确定性物理/单位自检与自修轮，完成 12 用例对照评估与生产交付 | `final_verify.py` 升级为物理一致性审校器、`agent/evals/` 12 用例基准与串行隔离驱动、Docker 镜像构建与 `smoke.sh` | 12 用例串行实测：简单算例 ≤4 轮且零单位/衍生表错误；复杂从零设计/诊断/多构型闭环稳定交付；Docker 同源烟测与数据备份迁移全绿 |

---

## 四、执行前希望与你确认的 5 个关键决策

为了确保后续按阶段落地时完全符合你的预期，请确认以下 5 点（均已列出推荐选项）：

1. **D1 · 隔离 OpenVSP Python 沙箱（`vsp_sandbox_python`）的审批策略**
   - **推荐**：因为沙箱运行在**独立隔离的 `vsp_worker.wasm` + 临时内存文件系统**中，既不碰用户主页面实时模型、也不读写 `/work` 持久文件，将其设为**免审批自动执行**（仅保留超时/内存配额护栏），让 Agent 能自由调用全部 1,013 个 OpenVSP API 和 `scipy` 闭环优化；而**实时 `Apply`、覆写/删除 `/work`、以及直接改主页面的 `vsp_live_python`** 保持严格人工审批。
2. **D2 · 无头 Worker 引擎构建方式（`vsp_worker.wasm` vs 复用现有 `vsp.wasm`）**
   - **推荐**：优先实现 **Stage 1A：常驻 Worker 池 + 句柄缓存**（纯 TS 改造、见效极快、立刻消除每次冷启动和 3 MiB 瓶颈），紧接着在 **Stage 1B** 增编无头 `vsp_worker.wasm`（去掉 FLTK GUI 进一步压降内存与启动耗时），前提是确认当前环境具备 Docker/emsdk 编译条件（或走 Docker 多阶段构建）。
3. **D3 · 目标模型与多模态视觉能力策略**
   - **推荐**：四视图渲染（`vsp_render_views`）默认作为标准工具与 UI Artifact 落地；在后端按模型能力开关决定是否把 PNG 图像块送入 LLM（支持 Vision 的强模型如 Gemini/Claude/GPT/多模态开源模型可闭环视觉自检；纯文本模型如 `deepseek-v4.1-flash` 自动降级为结构化几何自检报告，同时依然把四视图呈现给用户审阅）。你后续评估和日常使用计划以什么模型为主？
4. **D4 · 通用飞行器构型的分期优先级**
   - **推荐**：内核与工具契约从第一天起按**通用飞行器**设计（不写死固定翼）；实测与配方按两步验收——先打通**全谱系固定翼（常规/飞翼/鸭式/跨声速客机/操稳配平）+ 螺旋桨推进**，紧接着在同一内核上验收**复合翼 eVTOL / 多旋翼 / 倾转构型**。
5. **D5 · 当前未提交文件与历史优化提交的处理**
   - 当前工作区有未提交的 [REPORT.md](../docs/agent-optimization/REPORT.md)、[deployment.json](../docs/agent-optimization/deployment.json) 以及修改中的 [AGENT_OPTIMIZATION_PROGRESS.md](../docs/AGENT_OPTIMIZATION_PROGRESS.md) / [publish_assessments.py](../agent/evals/publish_assessments.py)。
   - **推荐**：保留上次实测报告作为历史基线归档（同步修正进度表），将本次讨论定稿的新方案写入新的 `docs/AGENT_V2_REARCHITECTURE_PLAN.md`，再从 Stage 0 起分阶段在新分支或按 Stage 提交推进。

你可以告诉我这 5 个决策的想法，或者对方案中任何引擎、API、工程学科或交互细节提出调整意见，我们讨论定稿后再落盘方案文件并分阶段实施。
