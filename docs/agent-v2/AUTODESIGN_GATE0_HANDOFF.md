# Gate 0 交接：文档基线、Schema 缓冲与专业科学计算包

2026-12-04 · 基线提交 `3ff5e618`（Stage 0 Phase 3/5/6、Slice A/B、Stage 1、Stage 2 已合入）· 状态：**Gate 0 完成**；E2/E9 仍为 `deterministic implementation passed / real provider acceptance pending`。

本交接只覆盖 Gate 0：统一文档状态、无损压缩工具 Schema、把已有手写算法集中替换为 `scipy` / `networkx`，并保持全部 Stage 2 解析基准与既有后端测试不退化。未修改 `src/`、`Libraries/`、`agent/.data/` 或 `web/wasm/engine/live_api_table.inc`；未提交、推送、合并 `main` 或覆盖 `webvsp-local`。

## 1. 改动文件与锁定依赖

| 文件 | 改动 |
| --- | --- |
| `agent/backend/pyproject.toml` | 新增 `scipy>=1.14,<2`、`networkx>=3.3,<4`；保留 `numpy`、`pillow` 等既有约束 |
| `agent/backend/uv.lock` | 由 `uv add` / `uv lock` 重算并锁定；无手工编辑 |
| `agent/backend/app/agent3/model_tools.py` | 无损精简 14 个顶层工具描述；`knowledge` 显式覆盖 skills / packs / vision / KB / memory |
| `agent/backend/app/agent3/task_tools.py` | 精简 `ask_user` 描述，保留 2–3 选项、长度上限与 `required=false` 语义 |
| `agent/backend/app/engineering/physics.py` | 删除手写有界最小二乘迭代，改用 `scipy.optimize.lsq_linear`（BVLS）并保留最小范数快路径 |
| `agent/backend/app/engineering/domain/propulsion.py` | Kahn 判环与手写可达性 BFS 改为 `networkx.DiGraph` / `nx.is_directed_acyclic_graph` / `nx.descendants` |
| `agent/backend/app/engineering/domain/topology.py` | 父链判环改为 `networkx.DiGraph` + `nx.is_directed_acyclic_graph` |
| `agent/backend/app/engineering/propulsion_network.py` | 手写 DFS/记忆化改为 `nx.all_simple_paths`，枚举到第 2 条路径即短路 |
| `agent/backend/app/engineering/mission.py` | 极曲线分段线性循环改为 `numpy.interp`，保留严格单调与越界拒绝 |
| `agent/backend/app/engineering/network_mission.py` | 极曲线改为 `numpy.interp`；`active_paths` 改用 `networkx` |
| `agent/backend/app/engineering/vision.py` | `PIL.ImageDraw.floodfill` 填洞改为 `scipy.ndimage.binary_fill_holes` |
| `agent/backend/tests/test_universal_stage2_physics.py` | 新增 5 项替换回归：冗余+活跃边界、并行路径/深层环路、拓扑父链、极曲线插值、scipy/networkx 生效与精度 |
| `docs/agent-v2/UNIVERSAL_AIRCRAFT_PLATFORM_DESIGN.md` | 修正 `27,770 B / 230 B` 过时描述，更新 Gate 0 实测与阶段状态 |
| `docs/agent-v2/PLATFORM_REBUILD.md` | 记录 Gate 0 结果、专业包底座与 E2/E9 pending 状态 |
| `docs/agent-v2/AUTODESIGN_GATE0_HANDOFF.md` | 本交接（新增） |

**精确锁定版本**（`uv.lock` 按 Python 解析标记分别锁定；同一锁文件、同一命令）：

| 环境 | scipy | networkx | numpy |
| --- | --- | --- | --- |
| Python 3.11（本机 `uv sync --locked --extra dev`） | **1.17.1** | **3.6.1** | 2.4.6 |
| Python 3.12（Docker `python:3.12-slim` 基线） | **1.18.1** | **3.7** | 2.5.5 |

锁文件同时保留两个解析分支，因为 scipy 1.18 要求 Python ≥ 3.12，而项目仍声明 `requires-python >= 3.11`。`uv lock --check` 与 `uv sync --locked --extra dev` 均通过。未引入 `pymoo`；按计划留待 Stage 3。

Docker 可复现性：`deploy/docker/agent.Dockerfile` 使用 `uv sync --frozen --no-dev --no-extra dev --no-install-project`，直接消费同一 `uv.lock`。本机 Docker daemon 对 `files.pythonhosted.org` 的 HTTPS 出网被环境阻断（TLS EOF），带网络的完整镜像构建无法完成；改用 `buildx` 命名上下文挂载已锁定的 uv 缓存，在 `python:3.12-slim` 中执行同一 `uv sync --frozen` 命令（仅追加 `--offline` 以禁用被阻断的出网；使用本机缓存的 uv 0.11.23 二进制，Dockerfile 默认 0.11.10，二者读取同一 lock）成功构建依赖层，镜像内确认 `scipy 1.18.1 / networkx 3.7 / numpy 2.5.5`。同一 Python 3.12 锁定环境的目标回归为 **42 passed**（Stage 2 物理 + Slice A 视觉）。依赖锁定与 CPython 3.12 安装可复现；完整镜像构建仍受上述 daemon 出网限制。

## 2. 手写算法替换与解析基准误差

### 2.1 控制分配：`scipy.optimize.lsq_linear`

替换前是手写主动集/投影迭代（最多 1,000 次），替换后：

1. 先求无约束最小二乘 `np.linalg.lstsq`。若解落在 `[lo, hi]` 内，直接返回该唯一最小范数解，避免 BVLS 在冗余通道上返回基本可行顶点。
2. 否则调用 `lsq_linear(..., bounds=(lo, hi), method='bvls', tol=1e-14)`，状态非成功或非有限时保留 `CONTROL_ALLOCATION_NUMERICS`。
3. `require_trim` 不可行仍抛 `CONTROL_ALLOCATION_INFEASIBLE`。

| 基准 | 替换前 | 替换后 | 独立参照误差 |
| --- | --- | --- | --- |
| 6×8 单位+双冗余通道 | 手写迭代 | 无约束最小范数快路径 | `max|u-u_ref| = 8.88e-16`；`max|residual| = 8.88e-16` |
| 非正交 2×6、`a` 上界活跃 | 手写迭代 | BVLS | `b = 0.9999999999999996`，误差 `4.44e-16` |
| 3 轴 5 执行器、冗余+上界活跃 | 手写迭代 | BVLS | 与解析解 `[0.5, 2.5, 1, 1, 1]` 相差 `< 1e-12` |

全部基准仍 `< 1e-12`；`trim_drag_cost_n` 保持解析值 `40.0`。

### 2.2 推进 DAG、路径与拓扑：`networkx`

| 位置 | 替换前 | 替换后 | 语义/精度核验 |
| --- | --- | --- | --- |
| `domain/propulsion.py` 判环 | 手写 Kahn 拓扑排序 | `nx.is_directed_acyclic_graph` | 仍抛 `PropulsionNetwork edges must form an acyclic DAG` |
| `domain/propulsion.py` 可达性 | 手写 BFS | `nx.descendants`（逐 source） | 仍抛 `Nodes not supplied by an energy source: [...]` |
| `domain/topology.py` 父链 | 逐节点手写 while/seen | `nx.is_directed_acyclic_graph` | 仍抛 `Topology parent cycle` |
| `propulsion_network.py` 路径 | 手写 DFS+记忆化，>1 条即停 | `nx.all_simple_paths` + `itertools.islice(..., 2)` | 300 组随机 DAG 试验中有效网络路径签名 **0 不一致**；4 组失败节点场景一致；3 条并行路径只返回 2 条 |

现有错误语义（未知节点、自环、source 汇入、propulsor 扇出、未供能节点、重复边、失败工况引用）与校验顺序保持不变。

### 2.3 极曲线：`numpy.interp`

`mission._cd` 与 `network_mission._polar_cd` 的分段线性循环改为 `np.interp`；替换前先校验 CL 严格递增，替换后先检查查询点落在首尾区间内，越界仍拒绝。

| 随机极曲线点数 | `max|interp - 手写公式|` |
| --- | --- |
| 2 | `6.94e-18` |
| 5 | `2.78e-17` |
| 20 | `2.78e-17` |

误差为浮点舍入量级；严格单调与覆盖范围错误信息未变。新增回归覆盖 `0 / 0.25 / 0.5 / 0.75 / 1.0` 五个节点值及两侧越界拒绝。

### 2.4 视觉填洞：`scipy.ndimage.binary_fill_holes`

`PIL.ImageDraw.floodfill` 改为 `binary_fill_holes`，两者都按 4 连通补内部孔洞并保留外部间隙。4 MP 上限、透明底白底合成、裁剪/翻转/最近邻旋转与掩码阈值均未改。

| 核验 | 结果 |
| --- | --- |
| 200 张随机 37×41 二值掩码，新旧掩码逐像素对比 | **0 个差异像素** |
| Slice A 视觉测试 | 全部通过 |

### 2.5 任务闭合：保留阻尼固定点并记录评估

已评估 `scipy.optimize.root_scalar(brentq/割线)` 与 `scipy.optimize.fixed_point`，**未替换**单变量 `close_mission` 与耦合 `close_network_mission` 的阻尼固定点循环，原因如下：

- `iterations` 是公开回执字段；现有记录是每次阻尼迭代的 `mtow_kg / residual_kg`，求根器的函数评估序列不能等价替代该审计轨迹。
- `maximum_mtow_kg` 越界保护依赖“提议值超出即停止”的现有逻辑；固定求根区间在空重回归、有效载荷/能量质量占优时可能同号，强行求根会改变失败语义。
- 残差含 `max(0, thrust)`、质量相关燃油、离散步长与回归空重，非光滑，且低 MTOW 端可能触发“消耗质量超过初始质量”异常。
- `close_network_mission` 是多变量耦合（MTOW + 各未定能源质量），阻尼步同时维持能量质量历史与越界保护。

因此本阶段对闭合循环只做极曲线数值路径替换，行为与全部既有测试保持等价；该取舍在此显式记录，不以未执行的求根替换冒充完成。

### 2.6 保持不动

`atmosphere.py`（1976 US 标准大气解析式）与 `units.py`（中英文航空单位正则）未改。

## 3. Schema 实测

`agent/evals/measure_tool_schemas.py` 输出：

| 指标 | 值 |
| --- | --- |
| 顶层工具数 | **15** |
| UTF-8 紧凑 JSON Schema | **27,574 B** |
| 28,000 B 门禁余量 | **426 B** |
| 27,650 B 阶段目标余量 | **76 B** |
| `unavailable_actions` | **`[]`** |
| `sha256` | `d1bad5bbf3d0f2fa479c9f05d5752c1003e2e156768364cf58af042c32cb1d90` |
| 默认分隔空格编码（参考） | 30,040 B |

压缩只改描述文本：工具名、参数、枚举、必填字段、`additionalProperties` 与执行层校验均未改。`knowledge` 描述现为 `Load skills, packs, references; run vision; search KB/sources; propose memory.`，显式覆盖 packs、vision 与 KB。

## 4. 门禁与状态

本机（2026-12-04，Python 3.11，临时 `WEBVSP_AGENT_HOME`）：

| 命令/门禁 | 结果 |
| --- | --- |
| `uv sync --locked --extra dev` | 通过；`uv lock --check` 通过 |
| `uv run ruff check app tests` | 通过，0 错误 |
| `measure_tool_schemas.py` | 15 tools / 27,574 B / `unavailable_actions=[]` |
| 指定 6 个 Stage 2/契约/多学科测试文件 | **126 passed** |
| `uv run pytest -q` | **577 passed**（263.71 s；含新增 5 项） |
| `agent/backend/.venv/bin/python -m pytest -q agent/evals` | **42 passed** |
| Python 3.12 / scipy 1.18.1 / networkx 3.7 目标回归 | **42 passed**（Stage 2 物理 + Slice A 视觉） |
| `python3 scripts/check-doc-links.py` | 77 个 Markdown 文件，0 断链 |
| `python3 scripts/check-python-cycles.py` | 147 个模块，0 运行时循环 |
| `git diff --check` | 通过（无空白错误） |

Stage 2 解析基准全部保持通过：涵道 1D 动量、混动同步闭合、6×8 控制分配与耦合限幅、Polhamus、质量/CG、旧 `MissionInput` 往返。

**E2 / E9 状态**：`deterministic implementation passed / real provider acceptance pending`。本次 Gate 0 未调用真实模型 provider，不将单元测试、评测器或旧报告表述为真实 provider 验收通过；E2/E9 的真实模型验收仍需在可用 provider 上单独执行。
