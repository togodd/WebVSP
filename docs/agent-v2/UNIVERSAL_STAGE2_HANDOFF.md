# Stage 2 通用多学科物理与跨构型评测交接

基线 `41f81f53`，2026-12-03。新增能力经现有 `flight_mechanics` 分发，保持 **15 个顶层工具 / 27,959 B**；Schema 余量 **41 B**。没有机型专属物理函数，没有修改原生源码、生成表或部署数据，没有 commit/push。

## 实现与改动文件

完整逐文件清单见 [改动清单 JSON](evidence/universal-stage2-files.json)。主要入口如下：

| 范围 | 文件与行为 |
| --- | --- |
| 领域合同 | `agent/backend/app/engineering/domain/{mission,propulsion,mass,adapters}.py`：来源假设、单位白名单/区间、逐段任务、DAG/引用/效率/供能、失效案例、质量/惯性/重心包线及旧 MissionInput 适配。`domain/__init__.py` 统一拒绝 NaN/Inf；`domain/evidence.py` 增加逐项 fidelity。 |
| 物理计算 | `agent/backend/app/engineering/{physics_models,physics,propulsion_network,network_mission}.py`：类型合同、涵道动量、Polhamus、质量/CG、有限幅控制分配、混动供能与燃油/电池同步质量闭合。 |
| 接通与证据 | `agent/backend/app/engineering/capabilities.py` 注册真实输入/逐项输出 Schema；`agent/backend/app/agent3/design/{physics_tool,multidisciplinary}.py` 绑定项目 artifact、冻结字节哈希和原生气动回执，先验证全部工况再积分。 |
| 工具兼容 | `agent/backend/app/agent3/{concept_tools,model_tools,tools_impl,evidence}.py`：复用工具动作、压缩描述、Blueprint 加载/锁定与适用域；`app/engineering/mission.py` 与 concept_tools 高度上限升为 50 km。atmosphere.py 未修改。 |
| Pack | `agent/packs/registry.py`：启动组合/拓扑校验、Blueprint SHA 与 Trait 一起锁定；新增五个 Trait 目录及八个 Blueprint，见下节。 |
| 回归 | `agent/backend/tests/test_universal_stage2_{physics,blueprints}.py`；更新 Slice B 的启动冲突断言、Stage 1 的 Stage 2 capability 接通断言。 |
| 原生矩阵 | `agent/evals/fixtures/stage2/{geometry_matrix.json,build_geometry.py}`，复用 Stage 1 真实 Chromium/WASM 运行器和双重独立复开 oracle。构建适配器仅按原生组件类型分发。 |
| 交接 | 本文、`PLATFORM_REBUILD.md` 与 `evidence/universal-stage2-*.json`。 |

调用示例：`flight_mechanics(action="physics", method="contract", parameters={"capability":"physics.ducted_fan"})` 查询精确运行期合同，然后使用 `method="ducted_fan"` 和结构化 `parameters`。另外五个计算 method 为 `propulsion_network`、`mission`、`mass_cg`、`control_allocation`、`vortex_lift`。旧 `action="mission"` 与 MissionInput 继续兼容。新能力的输入合同不复制进顶层 provider Schema。

`parameters.snapshot_ref` 解析项目内冻结模型并校验真实字节 SHA；拒绝直接声明一个未核验的 snapshot_sha256。原生质量只能来自项目内 `native_mass_ref`，不接受把用户输入标成 native_comp_mass。无绑定的解析夹具在 EvidenceItem 内显式标为 `unbound_analytical_fixture`，不能当作原生几何证据。

## 独立解析基准

[完整实测误差 JSON](evidence/universal-stage2-physics.json)记录数值、参考值和绝对/相对误差。以下各行均是通用 SI 工程夹具，不使用机型名称选择系数。

| 能力组 / 基准 | 实测值 | 独立参考与绝对误差 |
| --- | ---: | --- |
| 涵道 1D 动量，T=1000 N、rho=1.225、Adisk=2 m²、sigma_duct=0.5 | 理想 14285.714285714284 W；轴功率 18601.190476190473 W | sigma=0.5 退化为开式盘 `T sqrt(T/(2 rho A))`；FM=0.8、间隙效率=0.96；两项误差 0 W |
| 推进网络 + 混动任务，10 kW 轴输出 1 h、油电各半、motor eta=0.8、BSFC=0.3 kg/kWh | 电能 6249.999999999992 Wh；耗油 1.4999999999999967 kg | 6250 Wh / 1.5 kg；误差 8.19e-12 Wh / 3.33e-15 kg |
| 同步质量闭合，电池 250 Wh/kg、可用 0.9、保留 0.1、固定质量+载荷=110 kg | 电池 30.8642014751 kg；燃油 1.6666679382 kg；MTOW 142.5308713207 kg | 6250/(250×0.9×0.9)、1.5/0.9；质量误差分别 3.94e-6 / 1.27e-6 / 7.12e-6 kg，小于 1e-5 kg 收敛容限 |
| 6×8 控制分配，单位阵加两列冗余通道 | 最大指令误差与加权残差均 8.88e-16 | 最小范数解 `[1,2,1,2,3,4,1,2]`；另有非对角耦合限幅解析解及不可配平拒绝 |
| Polhamus，alpha=30°、Kp=2、Kv=3 | CLp=0.75；CLv=0.6495190528383289 | 0.75 / 3sqrt(3)/8；误差 0 / 1.12e-16；超出声明的 25° 系数域会报警 |
| 质量/CG 与结构惩罚 | 惩罚 4 kg；MTOW 18 kg；CGx=0.2222222222 m；Iyy=19.1111111111 kg m² | 点质量平行轴与显式线性弯矩系数；误差均 0。前向为正，fwd=0.375 m、aft=-0.125 m |

同时覆盖：非法单位/区间、NaN、非守恒 power_split、悬空引用、未供电推力器、DAG 环、非法效率、失效节点；连续/峰值 C-rate 和节点功率、跨段累计峰值预算、OEI 断路、军推/加力双 TSFC、投载后质量跳变与电池质量保留、50 km 标准大气。RSS 输出自然静稳定、显式开环倍幅时间与饱和余量，不宣称控制器稳定化。

原生任务测试使用**明确标注的合成回执**测试证据协议，验证错工况、跨快照、伪造 source SHA 均在积分前拒绝；这些协议测试不是新的真实 VSPAERO 性能回归。几何矩阵另用真实 WASM，不 mock 原生结果。

## 9 Trait / 8 Blueprint 与真实复开矩阵

新增 Trait：`tilt_kinematics`、`vortex_lift_delta`、`low_observable_shaping`、`relaxed_static_stability`、`hybrid_energy_closure`。每个目录仅含 `pack.yaml`、`schema.json`、`rules.yaml`、`checks.yaml`、`validity.yaml`、`guidance.md`；与既有四项合计 **9**。全部 **36 对** Trait 组合、八项 Blueprint 启动组合、非法脚本/依赖/互斥 set_policy/数值交集冲突回归通过。Blueprint 文件只使用六个契约顶层键：`id/version/traits/capabilities/topology_skeleton/eval_case`。`knowledge.pack_load` 的 Blueprint 与 Trait SHA 均可持久化并在独立任务存储重开后核验。

真实回放精简数据见 [原生证据 JSON](evidence/universal-stage2-native.json)。每项保存 .vsp3、对确切输入计算 SHA、两个独立引擎读回参数 ID/值/父子/包围盒，并核对四类互斥合法集合；**全部外部网络请求为 0**。薄翼/Blend 属于整个 WING，不拆成薄/厚双集合；桨盘和内部腔体分别隔离。

<!-- native-table-start -->
| 构型 | 原生部件数 | 展长/长度 | 冻结 SHA-256 |
| --- | ---: | ---: | --- |
| conventional-fixed-wing | 3 | 1.666666666667 | `752fd88d53e980fc8f50d45dad628a390a5ebc3a1a85fcd1a8efe3fd68801209` |
| flying-wing-bwb | 1 | — | `c38f0c876b29509dbb95122844b60179a3d4101b9d06b4cb20ef0610e9bf2991` |
| quadrotor-multirotor | 5 | — | `014b7a282129cc3bd8b4bd826578b2a9d4816bd597565022075dbd4a8bac0744` |
| lift-cruise-evtol | 7 | 1.666666666667 | `4e209c69c7244db88fc937fb79073bba3516c449e6bb71b515a104ec0f4123b3` |
| vbot-ducted-vtol-like | 3 | — | `993866217b07583a258c2a4858016c93d14f5943ff373970ceb8e56cd255f16b` |
| f16-like | 4 | 0.661354581673 | `4a8cb0eb6c4c639d56417b7934fc0ceeb89998321c4e1ec4c48da17716757092` |
| mirage2000-like | 2 | 0.635793871866 | `c0dcfb74e2b897cf997bf5a0c09c03cce8b743eca96bf3992daad01d6e361449` |
| j20-like | 4 | 0.661764705882 | `1a32a2a000558cc24b02da291393cdf5ef7a643832ede18b346035c75904afcf` |
| free-combination | 3 | 1.750000000000 | `45430263edfbf344194e02e563811dbad69a20fc70fc45254b40671fbdafd913` |
<!-- native-table-end -->

上述 SHA 随原生随机 ID 而改变，重跑核验同次冻结字节，不要求跨次建模 SHA 相同。涵道原生 A0=Ae=3.141592653589793 m²、Amin=2.9436928776161353 m²、sigma_geom=1.0672284046608562，转子直径 1.875981967719769 m、径向间隙 0.03 m；sigma_duct 使用 Ae 与转子盘面积重新计算。

F-16-like 采用公开总体长度 15.06 m、展长 9.96 m；Mirage-like 14.36 / 9.13 m；J-20-like 20.4 / 13.5 m 为不确定公开估计。出处 URL 与不确定性存于 geometry_matrix.json。截面、站位、后掠及其他几何为明确假设的示意外形，**本阶段没有参考照片像素级轮廓匹配证据**。这些名字只选取声明式数据，不绑定任何保密气动、发动机、控制或 RCS 性能。逐项 EvidenceBundle 仅为 L1_geometry，保留气动/装机推进/RCS unknowns；低可探测 Trait 显式追加 electromagnetic_RCS 缺失项。

涵道构型另将原生读回的 Ae 与实际转子 Adisk 输入**通用 100 N 解析夹具**，核对 `sigma_duct=Ae/Adisk` 的 1D 公式；不会把 `sigma_geom=Ae/Amin` 当作推进参数，也不把该夹具结果称为 VBot 的性能。

## 门禁

Schema 报告：[紧凑 HTTP JSON 计量](evidence/universal-stage2-schema.json)。**15 / 27,959 B**，SHA `a92ed6a32d44c1b175273c716e4bf5e5d7601fad1fb73f4b162057276f9916a0`。全部公开动作仍可达。

| 门禁 | 最终结果 |
| --- | --- |
| 后端 ruff | 通过 |
| 四文件定向回归 | 61 passed，128.27 s |
| 后端全量（临时 home，TMPDIR=/tmp） | 566 passed，261.17 s；含 Stage 1 五组与 Stage 2 九构型真实复开 |
| agent/evals | 41 passed |
| 前端 typecheck / check:cycles | 通过；227 个生产模块，0 环 |
| 前端 lint | 通过，现有 warning 保留 |
| 前端单测 | 92 文件 / 814 passed |
| 前端 build | 通过；原生模块/Constants 一致，保留现有 chunk 大小提示 |
| 文档链接 / Python 循环 / diff 格式 | 73 Markdown 无缺失目标；147 Python 模块无环；git diff --check 通过 |
| 禁改路径 | `src/`、`Libraries/`、`agent/.data/`、`live_api_table.inc` 无改动 |

日志位于 `/tmp/webvsp-stage2-{targeted-final,backend-final,ruff-final,schema,evals,typecheck,fe-cycles,lint,frontend-test,build}.log`；最终原生原始回放保留在 pytest 临时目录，入仓 JSON 只保留 SHA、ID、量测和集合，不包含大体积冻结字节。

## 适用域与后续收口

- `ducted_fan` 为静态、均匀流一维动量；FM 与间隙折损必须显式给出。未验证内部粘性 CFD、唇口分离、安装干扰或风扇实测图谱。
- Polhamus 是低速大后掠翼一阶前缘吸力类比，显式系数域/迎角/Mach 报警；不包含涡破裂、大迎角失速分离、跨声速激波或独立校准的 Kp/Kv。
- 结构惩罚是显式带来源的一阶弯矩/展弦比/过载模型，不替代载荷通路或 FEM。CG 使用共同 SI 前/右/下坐标，变量质量满/空角点上限 12 项；不是任意动态油量管理轨迹的证明。
- 控制分配是局部线性有界最小二乘，返回六轴残差、指令/保守轴向余量及成本；不证明非线性飞控、气动弹性或闭环安全。OEI 推进余量与 OEI 可控性分开，后者仍需控制证据。
- 混动任务为准定常、无再生。多源在每个推力器端采用显式输出份额；每源到每端仅接受唯一激活路径，含歧义的并行路径拒绝。固定安装设备计入显式 empty_mass，不能从能量闭合推测结构重量。任意设计硬约束若本计算未提供相应证据，返回未验证且不报告 closed。
- 早期筛选允许有来源解析极曲线；原生翼任务必须先取得同一冻结 SHA、匹配速度/密度/Mach/参考面积且收敛的原生气动，禁止重复叠加 CD。变高原生翼段须拆分工况。原生悬停/垂直爬升缺少专门原生转子性能合同，明确拒绝；筛选悬停可用一维动量，垂直爬升须用有来源的 prescribed 功率模型。不存在把一维夹具伪装成原生气动的旁路。
- Legacy 反向适配保留原 aero/尺寸设定的显式兼容上下文；混动/失效/加力/投载等旧合同无法表示的语义拒绝，不做有损投影。
- Stage 0 遗留的 Phase 3 预算释放、Batch 3 沙箱 CSP、Docker 同源部署、真实 provider 金丝雀仍待各自部署/运行环境验收；本阶段离线回归未声称完成。当前 Schema 仅余 41 B，后续扩展继续复用合同查询。
