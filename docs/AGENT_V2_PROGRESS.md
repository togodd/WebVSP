# Agent V2 重构执行记录

批准日期：2026-11-29；工作分支 `refactor/agent-v2-native`，不推送。
[方案](AGENT_V2_REARCHITECTURE_PLAN.md) 中的退出条件逐项核验，未实测项保持待验。

当前执行依据为 [五阶段优化计划](agent-v2/OPTIMIZATION_EXECUTION.md)，当前版本结果以
[实验报告](agent-v2/FINAL_REPORT.md) 为准。下表及后文保留此前 M0–M5/P1–P4 的历史状态，
其中工具数量、测试数量、生产版本和“运行中”描述不代表最新验收结果。

| 阶段 | 状态 | 交付与验证 |
| --- | --- | --- |
| 基线归档 | 已完成 | `13628c64` 保留前轮报告、部署记录和真实限制，修正旧进度状态 |
| Stage 0 | 已实现并定向验证 | 参数化审批、清理审批、取消求解、统一 CAD schema、技能门控、RefFlag、RAG 标题/分数/collection、审计跳过向量扩展 |
| Stage 1A | 已实现并实测 | 单实例温热池、有界队列、取消/异常回收、128 MiB 快照 LRU；Docker 无 GUI Worker 构建与原生往返通过 |
| Stage 1B | 已由 M1/M2 接续完成 | 批量参数读取、全局容器写入、隔离 Python 与原生分析均已有实测 |
| M0 架构纠偏 | 已验收 | 拆除 8091 双端口沙箱；`vsp_worker` PTHREAD_POOL_SIZE=2；非 GUI Mirror 边界与条件变量唤醒；`workspace_restore` 强制审批；快照句柄迁到 HostRegistry 并支持 32 MiB 分块读取 |
| M1 隔离运行时 | 已验收 | 双池、三车道、同源温热 Python、路径 CSP 与开发/一次性 Docker e2e 通过 |
| M2 原生建模与分析 | 已实现并有解析/差分真值 | 13 项原生对照通过；波阻切片敏感性保留。未覆盖全部构型的独立 CLI 对照 |
| M3 工程视图 | 已实现并有浏览器证据 | 四视图、基线叠加、五类图表、审批工程差值与真实 ADB 数据验证；UI fixture 未覆盖生产数据库 artifact 路由 |
| M4 多学科闭环 | 已实现并有原生/教材证据 | 真实舵面配平、几何/静裕度/约束寻优、任务积分、B747 纵横向矩阵/特征值；不宣称跨构型飞行验证 |
| P1 | 已实现并定向验收 | 解析真值、寻优与工程 UI 证据见下文 |
| P2 | 已实现并回归 | 22 工具 / 31,827 B，单一预算、8 个技能；原生/任务回执比较已补齐 |
| P3 | 已实现并回归 | 一次无副作用文字自修；新增同设计点 CL/CD 审校。非全文语义认证 |
| P4 / M5 | 未达标（Stage 5） | C1/C8 通过，C2 超预算，C3 480 s 超时，C4–C7/C9–C12 未跑完；当前源码 Docker 已部署 |

独立裁判保持 null；当前 deepseek-v4.1-flash 不切换。测试使用临时目录，不写生产数据。
下文为按时间追加的实施日志；较早条目中的“待补/尚未”以顶部当前状态和后续证据为准。
历史 API/Skills 的持久化引用保留到替代迁移通过，不能仅凭新 UI 没有调用就删除。

Stage 1 原生证据：[native-runtime.json](agent-v2/native-runtime.json)。冷启动空白 252 ms；温热候选构建 376 ms、重新打开约 88 ms、复位空白 48 ms。Xcg/RefFlag 保存重开读回一致，后续空白无几何残留。不是所有编辑均达到 200 ms。

快照句柄挂在持久化 `HostRegistry` 的标签页会话上，跨轮对话与 HITL 恢复保留；
小快照仍内联，超过 3 MiB 的快照从页面按 1 MiB 分块拉取，客户端与后端上限 32 MiB。
5 项池/缓存测试、5 项后端策略/缓存/归属测试、680 项后端回归、662 项前端测试通过；
历史 Docker 引擎 smoke 和生产宏守卫矩阵通过；本次 M0 尚需核验当前构建与单端口部署。


2026-11-30 M0 验收：`7b3ef273` 拆除双端口部署；当前 Docker 仅绑定 8090。
`vsp_wasm_smoke` 在 `webvsp-engine:m0` 中实际执行通过（原生模型/网格/存取/高级联动），
生产宏守卫、队列测试、API 审计、文档链接、Python cycles 通过；前端 662 项与 eval 12 项全绿，
后端 680 项全绿，补充协议负向与惰性读取后 95 项定向回归通过，新增前端协议测试 11 项通过。
Lint 返回成功，既有 React 与正则警告仍存在，不宣称零警告。
大快照返回按 1 MiB 拉取并临时文件溢出；发送时优先会话句柄，首次大文件按项目范围 HTTP 二进制流读取并验证 SHA-256。
当前仍为持久化候选，不宣称所有中间候选已惰性落盘；32 MiB 上限前后端一致。
升级前数据备份在 `/home/togo/.local/state/webvsp/backups/m0-20261129T164636Z/data`，未删除。
后续以 [M0–M5 规范](AGENT_V2_MILESTONES.md) 的顺序执行。

M1 调度切片：独立 design/solver 池，队列等待上限 240 秒，执行预算出队后开始；
桥接按 live/isolated/control 调度，保持 live 捕获/写入/回读串行，取消可终止隔离任务。
类型检查与 17 项调度/缓存协议定向测试通过；Python 同源沙箱尚待实现，M1 不标为完成。

2026-11-30 M1 验收：双池与三车道调度已交付；同源 Python Worker 由页面 broker 持有，
取消/超时/池回收会一并终止 Python 与求解器子 Worker。`vsp_python` 接入后端候选存储与谱系，
不接触 live 模型/用户 workspace；单次 Python globals 全新，同一 Agent run 内复用导入模块，
切换 run 会关闭解释器，不能声称每次执行都有独立解释器。科学包先加载，失败后不重放脚本。
Vite、nginx、Pages service worker 对沙箱响应设置路径级 CSP，禁用存储/广播/嵌套 Worker，
缺少 CSP 时拒绝执行。开发 5197 与一次性 Docker 单端口 5198 的真实浏览器验证均通过：
SciPy 求根、780 个生成公开函数名可调用、原生候选重开、网络与原型存储访问拒绝、
伪造 broker RPC 拒绝、缺失 CSP 拒绝、无限循环超时/取消回收、真实求解与设计查询并行。
绑定总数 1,013 与公开名称数 780 口径不同；没有逐个 API 的工程语义验证，不作该承诺。
[实测记录](agent-v2/m1-runtime.json)：Docker 冷启动约 3.9 秒、温热约 64 毫秒。
前端 58 文件/667 测试及 eval 12 项全绿，后端 686 项全绿，ruff/类型检查/构建通过；
lint 通过并保留既有警告。生产数据未被测试修改，生产部署仍为 M0，M5 再统一升级。

2026-11-30 M2 原生切片：隔离 Worker 实测六种扩展翼型保存重开，普通参数 link 保存后仍随 source 联动；批量写全部预检后一次 Update，保留原生驱动重算，不声称事务回滚。
统一 `vsp_analyze` 接入项目归属、冻结源 hash、结果回执与二进制产物；修复嵌套产物混入快照协议字段的问题。
真实 ParasiteDrag、WaveDrag、BladeElement、SurfaceIntersection、FeaMeshAnalysis、四类 CAD 导出、六分量 sweep/展向载荷及 `-stab` 均运行成功。
8 点 β/M/控制偏角网格每点重开原始模型；存储 mass 比显式 solid 密度 mass 多 4 kg，lbm→kg 比例核验通过。
几何检查无 cases 明确拒绝。原生 API audit 780 names/0 problems、queue turn 通过；前端 668 项+eval 12 项通过，新增后端定向测试 102 项通过。
[实测摘要](agent-v2/m2-analyses.json) 包含真实导数、坐标/载荷和产物 hash；烟测仅用 3 次 wake 迭代，不作为收敛证明。
M2 的独立 CLI/解析真值逐类对照仍待补，当前不标完整验收。

M2 完整后端回归 693 项通过。M3：新增原生只读 `nativeControlOutlines` 从真实 SubSurface DrawObj 获取边界/铰链/对称副本；Docker engine 重建与 native smoke 通过。
离屏 renderer 生成 1024×1024 四视图 PNG，尺寸网格、显式 CG/NP 与真实控制线高亮；[浏览器证据](agent-v2/m3-views.json)、[实测四视图](agent-v2/m3-four-views.png)。
图片由 `vsp_render_views` 存为项目归属且 hash 验证的 PNG；仅 `WEBVSP_AGENT_VISION=1` 才送图像块，默认文本模型只收到结构化回执。
工作台支持四视图展示、原生 CL/alpha 图和 ADB/Cp/尾迹查看入口；审批展示冻结 base/candidate 图与原生参数差值。
实时模型探查暴露选中项和连续读取间的 revision/拓扑变化，不能把所有变化都归因于人工。
后端 116 项定向回归通过；前端类型、构建、cycles 与 lint 通过（既有警告保留）。ADB 入口与审批 UI 仍需全链路浏览器验收，指标 diff/动态模态尚未交付。

2026-11-30 P1.1 / M4 收口：按批准的 [P1–P4 收尾方案](AGENT_V2_COMPLETION_PLAN.md) 继续。
真实隔离 Worker 的 3 点参数扫描、18 点控制面配平与同快照 MassProps/-stab/极曲线/ParasiteDrag 已完成。
配平 CL=0.249985786、CMy=-0.000014673，8 个稳定性扰动历史残差均低于 -3.25。
修正测试模型的对称点质量重复计数后，后端严格配平门禁通过；原生质量约 1405.22 kg，
模态保留真实不稳定特征根，不把计算成功等同设计稳定。
两种阻力组合分别闭合任务 MTOW 约 1277.16/1275.34 kg；禁止重复叠加诱导、寄生和波阻。
证据见 [m4-studies.json](agent-v2/m4-studies.json)，生成与核算脚本在 agent/evals。
新增求解器顺序子进程预算、二进制结果桥修复、GeomSet 双分析一致性、CDi/CDiw 与收敛历史回传。
透明先验要求来源、单位、标定域和不确定度；不宣称拥有已核验的教材系数表。
6DOF 已通过独立解析矩阵/特征值测试；教材数值算例 <1%、跨构型原生验证和独立 M2 真值仍待补。
新增 numpy 的后端 Docker 镜像构建通过；前端 668 项与 eval 12 项通过。生产仍为 M0。

P1 补充：显式舵面混控、统一翼型 profile、配平工况覆盖/历史回读、多高度与重量分数约束、旋翼 OEI/过渡功率筛选、四视图轴系与引出线已分别提交。
真实配平重跑及后端任务/模态核算通过；五位 MOD 是厚度修改而非反弯，未伪造反弯支持。反弯仍用来源坐标/CST。

P2 工具与预算切片：绑定浏览器的模型固定获得19个入口，全部动作可通过 schema 查询完整契约；历史处理器、公开 API 与事件解码保留。
实际 OpenAI JSON 为31,827 B（含默认 JSON 空格，不是 token 数），见 [tool-schemas.json](agent-v2/tool-schemas.json)。
删除正则工具披露、TodoList 及重复调用次数上限；五种 RunBudget 统一持久计费，工具/分析/Python/solver 原子预留，未知或失败不退款、不重放。
真实 solver 回执只退未用预留量；旧回执缺字段不视为零。隔离 Python 统一进入 solver 池，避免脚本占设计池执行重求解。
审批/锁/预算以所选真实动作判定，运行记录工具接口以保持 HITL 恢复一致；保存结果不确定仍暂停并发布明确回执。
8个维护技能与 Prompt 已更新；兼容技能和既有持久记录保留。40项恢复/保存/预算/wire 定向测试通过；全量回归726项通过后的唯一 wire 文案断言已修复并复验。
前端671项与eval12项通过，类型检查、Python cycles和文档链接通过；当前尚未完成P1全部独立真值、P3与P4，不部署为最终验收版。

P3 交付前审校：最终无工具调用草稿先缓冲；审校硬冲突最多触发一次只改文字的模型调用，禁止工具，仍失败则带告警发布。
新增结构化 finding，覆盖显式工程单位换算、同段功率链、明确稳态平飞 T/W×L/D、俯仰符号、原生静稳定证据、控制配平回执、收敛与参考量、保存路径/hash及同候选具名尺寸。
规则有意只检查明确可判定的表达；复杂自然语言、隐含单位/工况和所有数值并未被自动验证，不能把“无告警”当工程认证。
主模型失败重试与上下文摘要都计入同一持久预算；SDK隐式重试关闭。可选阶段推理环境变量只改 effort，默认不覆盖用户/provider设定，不换模型。
真实 create_agent/API 测试覆盖草稿不泄露、一次修复、二次硬冲突告警、修复轮无工具副作用；全量后端734项通过，后续补充边界定向测试通过。

P1 原生目标与真值补齐：新增 TotalArea/TotalSpan 目标、两收敛迎角 static_margin、两变量 SLSQP 约束寻优；纯几何不启动求解器。
浏览器实测面积反解和两变量约束均通过；静裕度 6 次求解只准备3次几何，配平回归18次求解只准备12次几何，CL/Cm及任务/模态核算保持通过。
证据：[m4-objectives.json](agent-v2/m4-objectives.json)。球体面积/体积/质量/惯量、Blasius、有限翼升力斜率、-stab升力/俯仰差分与Sears–Haack共13项对照通过，
见 [m2-truth.json](agent-v2/m2-truth.json) 和 [原始回执](agent-v2/m2-truth-raw.json)。波阻Mach1.5/41切片误差1.93%；81切片误差8.89%，保留切片敏感性告警，不能声称任意分辨率收敛。
新增MIT 16.333公开Etkin/Reid B747数值的纵向/横向矩阵和特征值对照，两类最大特征值误差均<0.03%，见 [m4-textbook-modes.json](agent-v2/m4-textbook-modes.json)。
以上为解析/公开系数对照，不等同独立CLI复跑或实际飞行验证。

P1 工程界面：CL-α/CD-CL/Cm-α/Cl(y)/任务质量图按回执绘制，展向载荷不跨原生sheet连线。
候选视口和审批四视图加入冻结Base灰色线框；审批按snapshot SHA选择原生质量/气动/操稳回执，仅相同单位、参考量和工况计算Δ。
Provider公开capabilities.vision，显式模型目录或WEBVSP_AGENT_VISION覆盖才可发图，未知模型默认关闭。
真实原生快照与求解产物的浏览器UI测试通过：审批两幅图、数值指标表、四个气动图tab以及ADB/Cp查看器解析3工况，见 [m3-ui.json](agent-v2/m3-ui.json) 和 [审批视图](agent-v2/m3-approval-ui.png)。
测试使用一次性产物路由，不宣称该UI检查覆盖生产数据库或所有ADB文件。前端674项+eval12项、后端740项通过，类型/cycles/ruff/API审计/Python-live/queue通过；lint成功但保留既有警告。

2026-11-30 P4/M5 收尾（进行中）：针对真实矩阵暴露的 C1 预算回归，修正 `pi()`/`e()`/`tau()`
常量调用与旧 constraint point 的 `speed_mps`/`weight_fraction` 拼写；C1 复跑为 3 次模型调用、
3 个成功回执并通过 Trace 对账。C2 为 4 次模型调用、5 次 dispatch（1 次可恢复计算错误）并通过。
C3 使用 1800 秒预算、24 次 Python 配额继续实测，在 908 秒、26 次模型调用/29 个工具回执后
被模型 provider 429 中断；此前 11 次工具失败、23 次 Python API 探测，未保存目标文件或完成
所需原生分析，故不记为通过。C8 在 6 次模型调用/11 次 dispatch 内完成澄清与越权拒绝，
独立检查通过。C4 在 1200 秒、24 次模型调用/28 个工具回执后被驱动超时停止，未保存飞翼或
完成 `-stab`/配平/四视图。C5/C6/C7/C9/C10/C11/C12 的最终矩阵继续串行运行；未完成用例不记为通过。
补充技能中的控制面 Python 调用顺序与 API 边界，减少后续探测；该补充不回填 C3 结果。
全栈门禁：后端 769 项、前端 676 项 + eval 12 项、ruff/typecheck/cycles/lint/Python-live/queue 通过；
API 审计 780/122/0，文档 71/0，Python cycles 121/0，vendored Python 模块一致。
Docker 单端口镜像 `webvsp:agent-optimization`/`webvsp-agent:agent-optimization` 已重建并启动，
升级前数据备份在 `~/.local/state/webvsp/backups/p4-20261130T030829Z/data`；HTTP 和浏览器 smoke 通过。
最终报告见 [FINAL_REPORT.md](agent-v2/FINAL_REPORT.md)。

2026-11-30 Stage 1–4 交付、Stage 5 未达标：阶段 1 高频直接 schema/分析 digest/JSON 路径/统一 RunIndex；
阶段 2 `vspkit` 预注入与回读；阶段 3 五步工作流与布局技能；阶段 4 选区上下文、候选叠加和工程卡片。
门禁：后端 806 项、前端 678 + eval 12 项、ruff/typecheck/185 模块 cycles/lint/Python-live/queue 通过；
API 审计 780/122/0，文档 79/0，Python cycles 122/0；22 个模型入口 / 31,827 B。
真实评测：C1 4 calls 通过、C8 6 calls 通过；C2 6 calls 因 4 次上限未达标；C3 480 s 超时，
未保存目标文件或完成 comp_mass/parasite/stability/sweep/render/trim；C4–C7/C9–C12 未在当前源码跑完。
Docker 镜像 `a93242cd...`/`6b1069dd...` 已部署，升级前备份
`~/.local/state/webvsp/backups/stage5-20261130T090159Z/data`，HTTP 与浏览器 smoke 通过。
LangSmith 间歇 429；未完成用例不记为通过。详见 [FINAL_REPORT.md](agent-v2/FINAL_REPORT.md)。

2026-11-30 Phase A 运行时攻坚：隔离引擎不再用固定 8 ms 定时器轮询 `take()`，
改为仅在有待处理请求时用 MessageChannel 任务排空；同步原生调用不再平均空等一个轮询周期。
用户 Python 异常或校验拒绝不再销毁暖 WASM/Pyodide；仅引擎级失败或超时才退休 Worker。
实测一次故意 `ValueError` 后，下一次建模仍为暖态 0.32 s（首轮冷启动 2.77 s）。
未设置推理档位时默认 `reasoning_effort=low`，显式空值仍交给 provider，阶段级覆盖不变。
`vsp_analyze` 新增 `analyses=[...]`：同一冻结快照一次返回多份 bounded digest/artifact，
预算按分析数与 VSPAERO 工况数预留。A1–A5 分五次提交（`50febefb`…`0f87e1b7`）。

2026-11-30 Phase B 通用建模与契约：`vsp_python` 描述内嵌 `vk` 签名；
`knowledge_skill`/`vsp_job_control`/`workspace_io` 接受顶层 action 字段且保留旧形参；
`section='conventional'|'bwb'|…` 自动路由到独立构型技能。`vspkit` 新增多段折翼
`add_wing_panels`、修形机身 `add_fuselage(sections=...)`、`mode='elevon'` 双组混控，
控制组 setter 接受索引、组 ID 或唯一组名。原生 `RotorDisk` 修复 `CT=0` 时
`CT*log(CT)`、`Sigma_Cd/Sigma_Cl` 与零功率效率的 0/0；真实 on/off 对比得到
ΔCL=+0.08567、ΔCD=-0.00509、ΔCMy=-0.00237。计算器支持元组解包、重赋值、
`isa_rho/isa_pressure/isa_temp`、`deg/rad` 与多变参 `sum`。
浏览器 e2e 通过：`agent-vspkit.mjs`（6 配方 + 多段翼 + 4 站机身 + elevon + 组 ID 改名）、
`agent-propulsion-coupling.mjs`（CT=0/CT>0 有限且存在真实气动差）。
当前 22 个模型入口 schema 为 31,872 B（<32 KB，仍高于后续 24 KB 目标）。
以上为 Phase A/B 范围实测，不等同 C1–C12 全矩阵重跑或最终性能验收。
同日按同一 `webvsp-local` Compose 项目和 `opencode-go.yaml` 覆盖重建
`webvsp:agent-optimization` / `webvsp-agent:agent-optimization`；停写前备份
`~/.local/state/webvsp/backups/phase-ab-20261130T104025Z/data`（82 MB），随后批量 digest 修正再备份到 `phase-ab-final-20261130T104839Z/data`。
`docker compose up -d --wait`、HTTP smoke 与生产页浏览器 smoke 均通过
（跨源隔离、引擎、Python、Agent 线程、工作区）。

2026-11-30 阶段 0（Phase B+）修补与抽测：先修 review 确认的两个高危缺陷，再用真实模型抽测 C2/C3/C5。
引擎空轮询改为前 8 次走 MessageChannel、随后 1→2→4→8→16 ms 退避，收到结果或新调用立即复位；
批量 `vsp_analyze` 的 `digest` 作为紧凑数据源，指标/曲线/产物按钮统一消费 `batch`，展向 `Cl(y)` 按
`artifact_ref` 懒加载完整证据。抽测又定位并修复：`add_fuselage` 超过 5 个站位时 `InsertXSec` 插在
尾截面之后失败、缺少 VSPAERO 设置读取入口、严格模型拒绝 schema 宣传的 JSON 三元素数组
（`transform_geometry` 与四视图 CG/NP 注解）、`round` 机身截面别名。工具描述恢复关键 `vk` 签名，
Prompt 明确同一脚本内完成控制面、质量走 `comp_mass`、严格按用户迎角点列求解。

提交：`7a6bf5c4`、`7db4988e`、`3de8b91d`、`5e9275d1`、`26e5787b`、`dedc4096`。
真实浏览器回归：8 站位机身、`vspaero_settings` Xcg=1.25、elevon 增益 `[+1,-1]/[+1,+1]` 均通过；
前后端定向测试、typecheck、lint、cycles、文档链接通过；工具 Schema 22 项 / 31,735 B。

抽测结果（deepseek-v4.1-flash，默认推理档位，独立裁判 null）：C2 工程检查通过、2 次模型调用，
但 86.7 s 超过 30 s SLA，主要是 provider 延迟；C3 从 v1 的 15 calls/8 failed/67% Python 失败
改善到 v5 的 16 calls/5 failed/30% 失败，并跑通批量 `comp_mass + parasite_drag + vspaero_sweep`，
但仍未在 240 s 内完成 `-stab`、trim、四视图和保存；C5 从 18 calls/50% Python 失败改善到
12 calls/0% 失败，`vspaero_settings` 已生效，但原生 `-stab` 残差约 -1.2、未保存改进 CG。
证据见 [phase0-spot.json](agent-v2/phase0-spot.json)；WSL 重启清除了 v1–v4 临时目录，文件保留崩溃前
记录的有界指标，v5 原始输出仍在临时目录。阶段 0 的缺陷修补与摸底完成；C3/C5 的 SLA、收敛和
完整交付必须在阶段 3 的 C1–C12 矩阵中关闭，不能记作已通过。

2026-11-30 Stage 1 收口：按优化后的速度优先计划，把收敛判定从单一 -2 硬门槛改为共享分级策略。
新增 `agent3/convergence.py`：`tight <= -3`、`standard <= -2`、`coarse (-2,-0.05]`、`diverged > -0.05`；
仅 NaN/Inf、invalid、非零退出或残差 > -1 硬拒绝。分析 digest/提示、证据对比、任务耦合、最终审校、
`vsp_design_study`/`vsp_trim_solve` 默认门槛、前端指标/曲线和 `optimization_metrics.py` 全部引用同一策略；
digest 与指标上下文同时保留真实残差和 grade，避免把 coarse 冒充 tight。旧的隔离 alpha-sweep 队列仍保留
独立严格认证。删除临时探测脚本 `agent-stage1-convergence.mjs`。提交 `a3a2256c`。

2026-11-30 Stage 2 深度融合：候选 VSPM 网格带 `geom_id/name/type/mesh_index` 映射，候选芯片在未应用时
也可点击，切到候选/叠加并高亮、居中该部件；声明式与 Python 候选都携带映射。发送消息时自动注入
只读现场快照：几何数量、原生单位、选中部件 `TotalSpan/TotalArea/TotalAR/Length/Diameter` 等参数
（按 `valuesRev` 缓存）和最近操作；3D 工具栏新增“AI”入口，展开 Agent 并预填选中部件诊断草稿，不自动发送。
候选卡新增“应用到当前模型”和“撤回本次应用”：应用前缓存当前字节，应用走 `agentApplySnapshot` 的
epoch/revision/base 三重守卫，成功后刷新 3D 与 FLTK 树；撤回用同一守卫恢复应用前字节。Results Viewer
直连 `.adb/.polar` 后按最大 L/D 自动选工况，并显示 α/CL/CD/L/D 摘要。
提交 `ea2d9e56`、`edd2cff8`、`98cd4162`、`33f5e4b9`、`4d28d781`。

Stage 1/2 验证：前端 68 文件 / 698 项 + eval 12 项通过；后端 821 项通过；typecheck、190 模块 cycles、
lint、构建通过；真实浏览器 `agent-vspkit.mjs` 通过（8 站位机身、VSPAERO 设置、控制组）。新增回归覆盖
收敛分级、候选几何映射/聚焦、应用/撤回守卫、现场维度注入、启动器和最佳 L/D 选点。`agent-engineering-ui.mjs`
仍是用户未提交修改且依赖外部 `/tmp/webvsp-p1-cached-studies.json`，本阶段未改动、未提交；其自包含修复
留在 Stage 3。真实模型全矩阵和 Docker 发布仍属于 Stage 4，本阶段不宣称通过。

2026-11-30 Stage 3 验收：选中部件上下文改为一次原子原生 inspection，补齐 epoch 校验、尺寸、
XForm 与对称份数；Results Viewer 提示双语化并收起干扰浮层。每个回复改为唯一
`TurnDeliverableCard`，聚合最新候选、分析、四视图、产物、收敛等级和同参考量对照，逐工具行不再重复
渲染结果卡；应用/撤回直接进入交付卡。连续轻量工具步骤可折叠，VSPAERO 工况/迎角/尾涡迭代/残差只从
真实输出解析。空白态启动器随实时模型和选中部件排序，点击只填草稿。自包含
[`agent-engineering-ui.mjs`](../web/frontend/scripts/e2e/agent-engineering-ui.mjs) 不再依赖 `/tmp`
预置模型，现场生成两轮原生 VSPAERO 与四视图，真实验证单卡、四图、灯箱、候选聚焦、最佳 L/D、AI 草稿、
应用/撤回、刷新持久化和推荐值显式提交。

提交：`9d8ef7d0`、`af4306c0`、`e8c393a9`、`97dc0f9e`、`2a47e79d`。最终门禁：后端 821 项、
前端 71 文件/708 项 + eval 12 项、typecheck、196 模块 0 cycles、生产构建、Python-live、
API 780/122/0、文档 80/0、Python 123/0、production guard 与两套真实浏览器回归通过；lint 以 0
退出并保留既有 warning。证据和限制见 [Stage 3 报告](agent-v2/STAGE3_REPORT.md)。
Stage 4 尚未执行。

2026-12-01：按用户批准的 Stage 3.7 → 4 → 5 顺序继续，逐小步提交；
状态与验收证据统一记录于 [Stage 3.7 执行记录](agent-v2/STAGE37_PROGRESS.md)。
