# Agent V2 里程碑执行规范

2026-11-30 恢复上一轮已批准的 M0–M5 路线。该文件取代旧方案中的执行顺序；技术验收以原生证据为准，未编译或未实测能力不能标为完成。独立裁判评分保持 null，被测模型保持 deepseek-v4.1-flash，不推送本地提交。

## 三、分阶段实施与 Git 管理计划（6 个里程碑 M0–M5）

为了保证后续执行 Agent **不跳步、不偷懒、每步可独立编译测试回滚**，建议在全新干净分支（或整理当前 `refactor/agent-v2-native`）上按以下 **6 个原子里程碑** 依次推进，每个里程碑对应 1–3 个清晰的 Git Commit 并通过明确门禁：

### Milestone 0：架构纠偏与地基清理（预计 2 commits）
- **目标**：清理第二轮引入的 `:8091` 双端口弯路与遗留 Bug，建立干净、零隐患的工程地基。
- **具体修改**：
  1. 移除 `compose.yaml` 的 `8091:81` 端口、`deploy/docker/nginx.conf` 的 `listen 81`、`sandbox.html` / `sandbox/client.ts` / `sandbox/frame.ts` 的跨端口逻辑，恢复单端口部署契约；
  2. 修复 [CMakeLists.txt](file:///home/togo/WebVSP/web/wasm/engine/CMakeLists.txt#L85) 中 `vsp_worker` 的 `-sPTHREAD_POOL_SIZE=2`，补齐 [engine.cpp](file:///home/togo/WebVSP/web/wasm/engine/engine.cpp#L596-L615) 的 `#ifdef VSP_WASM_GUI` 保护与条件变量即时唤醒；
  3. 修复 `workspace_restore` 审批策略、将快照句柄缓存挂载到持久化 `HostSession`、解除 3 MiB 硬编码限制（提升至 32 MiB 并加流式/惰性落盘）。
- **门禁**：`vsp_wasm_smoke`、`production_guard`、前后端单测与 `./deploy/docker/smoke.sh` 单端口全绿。

### Milestone 1：双池隔离运行时 + 同源温热 Python 沙箱（预计 2–3 commits）
- **目标**：让隔离建模/查询与重型求解互不阻塞，安全、免审批、毫秒级运行全量 1,013 个 OpenVSP Python API + `numpy`/`scipy`。
- **具体修改**：
  1. 重构 [isolated/pool.ts](file:///home/togo/WebVSP/web/frontend/src/agent/isolated/pool.ts) 为 `designPool`（快速常驻）+ `solverPool`（重型求解，出队才计超时），拆分 [bridge.ts](file:///home/togo/WebVSP/web/frontend/src/agent/bridge.ts) 为三车道调度；
  2. 实现同源路径级 CSP（仅放行 `/pyodide/`）+ 移除 `indexedDB/BroadcastChannel/caches` 的常驻温热 `sandbox.worker.ts`，开启沙箱内 `numpy`/`scipy` 加载，跑完自动生成候选 `.vsp3` 与几何摘要；
  3. 补齐浏览器 e2e 测试（验证在同源单端口下：1013 API 可用、`scipy.optimize` 可用、`/api` 与 `/ws/host` 与 `indexedDB` 100% 被拒、超时取消后池自动恢复）。
- **门禁**：新增同源沙箱与双池并发 e2e 在开发模式（`:5173`）与生产 Docker（`:8090`）双通过。

### Milestone 2：全面解锁 OpenVSP 建模原语与八合一求解器（预计 3 commits）
- **目标**：彻底打通 OpenVSP 的气动、阻力、波阻、操稳导数、质量惯量、叶素、子曲面与全翼型能力。
- **具体修改**：
  1. 改造 [analysis_ops.cpp](file:///home/togo/WebVSP/web/wasm/engine/analysis_ops.cpp)：放开 `Set`/`GeomSet` 覆盖限制，开放 `ParasiteDrag` 部件明细、`WaveDrag`、`SurfaceIntersection`、`VSPAEROSinglePoint`、`FeaMesh`；新增 `batchSetParms`；
  2. 扩展声明式 `vsp_design`：支持 NACA 4/5/6 系 + CST + 双凸/楔形 + `.dat` 坐标翼型、`add_control_surface`（`SS_CONTROL` + 控制面组自动绑定）、`add_parm_link`、`set_geom_set`、`set_mass_props`、`transform_geometry`；
  3. 扩展隔离求解层（`isolated/solver.ts` + `analyses.ts`）：支持 `vspaero_sweep` 全 6 分量 + $\beta/M/\delta$ 扫描 + `.lod` 展向载荷 + `.adb` 缓存 + 激励盘/桨叶、**`vspaero_stability`（`vspaero -stab` 全静动导数与控制导数）**、`parasite_drag`、`wave_drag`、双模式 `comp_mass`、`blade_element`、`geometry_check`、`export_cad`（IGES/STL/OBJ/DegenGeom）。
- **门禁**：用真实 OpenVSP 模型在无头 Worker 中独立验证 8 类分析输出与解析真值/原生 CLI 输出一致；`audit_live_api.py` 零问题。

### Milestone 3：离屏工程四视图渲染、流场查看联动与人机共驾（预计 2 commits）
- **目标**：结束 Agent “盲视”历史，打通 3D 视口、流场查看器与对话工作台的双向深度交互。
- **具体修改**：
  1. 在 `web/frontend/src/viewport/` 新增离屏四视图渲染器（俯/侧/正/等轴测 + 尺寸网格 + CG/NP 标点 + 控制面高亮），接入后端 `vsp_render_views` 工具与 [media.py](file:///home/togo/WebVSP/agent/backend/app/agent3/media.py) 多模态图像块；
  2. 打通隔离求解 `.adb` 一键唤起 `ResultsViewer.tsx` 查看 3D $C_p$ 与尾迹；支持工程图表卡片渲染；
  3. 在 `vsp_inspect` 中接入实时视口 `selected_geometries` 与用户手动 GUI 编辑增量感知；升级审批卡为“四视图对比 + 参数/指标 Diff”。
- **门禁**：前端构建、循环依赖检查（`check:cycles`）与浏览器真实四视图 PNG 生成/展示 e2e 通过。

### Milestone 4：通用飞行器多学科内核、自动配平与沙箱寻优（预计 2–3 commits）
- **目标**：把工程能力从“小电动固定翼初筛”升级为覆盖常规/飞翼/鸭式/BWB/跨超声速/旋翼/eVTOL 的专业多学科闭环系统。
- **具体修改**：
  1. 重构 `agent/backend/app/domain/` 与 `app/engineering/`：实现通用全构型约束分析、带高度/马赫衰减的推进模型、多航段任务积分与 $MTOW$ 迭代闭合（含显式透明文献先验库）；
  2. 实现多学科数据回填（`ParasiteDrag + WaveDrag + VSPAERO → Mission`）、真实控制面配平求解器 `vsp_trim_solve`、以及基于 `MassProps + VSPAERO -stab` 的 6-DOF 动稳定性模态计算；
  3. 实现 `vsp_design_study` 隔离池内参数扫描 / 定目标反解 / 有界气动操稳寻优工具，并同步升级精炼配套工程配方 Skills。
- **门禁**：单元测试覆盖固定翼、飞翼反弯+升降副翼配平、鸭式、跨声速客机波阻、复合翼 eVTOL 悬停-巡航闭合及 6-DOF 模态特征值教材算例（误差 <1%）。

### Milestone 5：18 工具收敛、确定性物理审校闭环与 12 用例基准验收（预计 2–3 commits）
- **目标**：彻底清除 53 工具与正则披露历史包袱，用物理审校闭环与严苛基准完成端到端验收并部署 Docker。
- **具体修改**：
  1. 将 Agent 绑定工具收敛为 **18 个正交工具**（保留历史存储/API 向后兼容），删除 `ToolDisclosureMiddleware`（含 `'777|eCRM'` 正则）与 `TodoListMiddleware`，合并 4 套限流为单一持久化 `RunBudget`；
  2. 将 [final_verify.py](file:///home/togo/WebVSP/agent/backend/app/agent3/final_verify.py) 升级为**确定性量纲/物理符号/收敛回执审校器 + 最多 1 轮自动自修闭环**；支持按阶段可选调节 `reasoning_effort`；
  3. 建设 **12 用例通用飞行器评测集**（串行隔离执行、独立无头 WASM 复算校验、四视图归档、关键用例 $n=3$ 重复测稳定性），完成全套回归与 Docker 生产部署。
- **门禁**：`AGENTS.md` 列出的全部 12 项构建/单测/静态检查/Docker smoke 全绿；12 个基准算例工程准确性与效率达标，输出真实可复现实验报告。

---



执行修正：增加一个 pthread 备用线程不能证明所有原生调用不存在死锁；需要实际执行证据。科学计算包在脚本运行前加载，失败后不能自动重跑已有副作用的脚本。同源沙箱需要测试网络、持久化存储及宿主消息能力，单纯删除全局对象不能当作安全证明。VSPAERO 的线性势流结果不构成失速预测；展向载荷只能提示需进一步验证的高载荷区域。

M2 原生名称修正：OpenVSP 3.55.0 已废弃 `VSPAEROSinglePoint`，单工况使用 `VSPAEROSweep` 且 Npts=1；有限元网格分析注册名为 `FeaMeshAnalysis`。FEA 执行必须显式指定冻结模型中的结构 ID。几何检查没有配置 interference cases 时不能报告检查通过。多维扫描按独立工况重新打开冻结模型，最多 41 个工况，控制偏转作用于真实原生控制组。
