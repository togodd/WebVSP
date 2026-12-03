# Stage 1 通用几何原语与原生复开交接

基线 `aedc42b1`，2026-12-03。实现仅位于浏览器 Python SDK、原生摘要/回执、受控注册表和回归代码；不修改 `src/`、`Libraries/`、`agent/.data/` 或生成表，无 commit/push。

## 实现与文件

- [组件库](../../web/frontend/src/python/python/vspkit_components.py)：`add_loft_body`、`add_multi_wing`、`add_flow_duct`、`add_ducted_rotor`、`add_joint`、`pose_joint`、`add_conformal_bay`、`audit_geometry`、`planar_slices`、`geometry_readback`。几何写入后读回参数、形状、父子关系、截面尺寸/控制点或包围盒；不匹配直接拒绝，不返回推测的几何。函数按原生模型长度单位工作。
- [vspkit 导出/发现](../../web/frontend/src/python/python/vspkit.py)与 [Worker 文件部署](../../web/frontend/src/python/pythonWorker.ts)：新组件可直接调用，并进入 `vk.help`/`vk.find_api`。用法见 [Python 文档](../../web/frontend/src/python/README.md)。
- [全类型摘要](../../web/frontend/src/agent/isolated/inspectionSummary.ts)：BOR 面积/几何扩张比，HINGE 轴/姿态/子件，STACK 截面/EngineModel/原生面站位 ID，CONFORMAL 内缩/裁剪/包围盒，COBRA 程序化参数和 GEAR/Bogie 容器。补齐原生 Propeller 类型别名、薄翼型/CST 与 Blend 模式；摘要有显式截断标记。
- [后端回执合同](../../agent/backend/app/agent3/engineering/contracts.py)：同步新增摘要与 CST 字段，保持 extra=forbid；[后端回归](../../agent/backend/tests/test_universal_stage1_geometry.py)用真实浏览器回执经过生产 InspectionReceipt 校验。
- [池化引擎](../../web/frontend/src/agent/isolated/engine.ts)：原生 GearGeom 析构不会释放 Bogie 容器，因此在重置模型之前排队执行 DelAllBogies 并确认清空，避免复开时因旧容器占用导致 ID 重映射。修复只作用于隔离引擎的旧模型清理。
- [CapabilityRegistry](../../agent/backend/app/engineering/capabilities.py)：仅对本阶段实测的七个 geometry.* 元数据标记 connected；physics.ducted_fan 仍为 false。
- [pack_load](../../agent/backend/app/agent3/tools_impl.py)：逐项 strip 逗号名称，保留非法空项的拒绝；[回归](../../agent/backend/tests/test_universal_slice_b_packs.py)同时覆盖无空格和带空格输入。
- [浏览器运行器](../../web/frontend/scripts/e2e/universal-stage1-native.mjs)、[五组夹具](../../web/frontend/scripts/e2e/fixtures/stage1/common.py)、[独立原生 oracle](../../web/frontend/scripts/e2e/agent-concept-native-reopen.mjs)、[摘要单测](../../web/frontend/src/agent/isolated/inspectionSummary.test.ts)及 [Python SDK 单测](../../web/frontend/tests/python-live/test-vspkit-components.py)。

## 五组生产构建预览证据

完整精简证据入仓：[JSON](evidence/universal-stage1-native.json)。原始回放含冻结字节、两份全原生参数目录及摘要，位于 `/tmp/webvsp-stage1-preview.json`。每组均先对保存字节计算 SHA，再在两个单独页面/引擎中校验输入 SHA 并读回，核对原生 geom_id、参数 ID/数值、截面形状/控制点及绝对包围盒；外部网络请求全部为 0。夹具显式约定坐标解释为 m、面积为 m²，没有调用虚构的原生全局单位设置器。

| 回放 | 部件数 | 冻结 SHA-256 |
| --- | ---: | --- |
| duct_rotor | 3 | `8699156dbfd024ef40ecf9272189518e27eaa043c377692aa26c012adb8c1b6c` |
| joint_audit | 3 | `2a78be11a8b6849fbb7fed084415c34446bcc75fe7c576504b15ec2037f726bd` |
| stack_engine | 2 | `355940b6f51802041256d773ce0dbd9446c9fb31857df8e22db0787a9794838d` |
| loft_wing_bay | 3 | `a4a4c8bfbb267d80bb725295cc27ac2c3d0081b840f8c6a1a47ab3a0a7af43cc` |
| summary_types | 2 | `2d5fa0b88ecdc057c61d2f24058308638fe5402e4939c079d1e4e74bd980221b` |

1. **BOR + 两种 PROP**：Diameter=2 m，Chord=0.8 m，ThickChord=0.08。原生 `A0=Ae=3.141592653589793 m²`、`Amin=2.9436928776161353 m²`、`AminW=0.3469114567635072`；`sigma_geom=1.0672284046608562`。转子 Diameter=1.875981967719769 m，径向桨尖间隙 0.03 m，限值 [0.02,0.04] m；−0.02 m 与 0.13 m 两个越界负例均在创建 PROP 前拒绝。PROP_BLADES 和 PROP_DISK/ActuatorDisk 均复开；盘参数 RPM=2500、CT=0.1、CP=0.03 与盘 ID 一致。组件继承 BOR 位置/朝向，只在已验证的原生喉道 AminW 安装。
2. **HINGE 双姿态与 3D 净距**：Y 轴 90°/0°。移动件包围盒分别为 `[-0.15,-0.15,-2]..[0.15,0.15,0]` 与 `[0,-0.15,-0.15]..[2,0.15,0.15] m`。GeometryAnalysis 原生网格最小距离分别为 3.8764137922504074 m、2.0 m，均无干涉并满足 ≥1 m；审计后恢复原角度。显式线段夹角 0°/45° 验证通过，未知姿态拒绝。
3. **STACK/GeomEngine + 非圆切片 + STACK_LOOP**：EngineModel 的 InletFaceIndex/InletLipIndex=0，OutletFaceIndex/OutletLipIndex=2；原生出口 U=1。7 个 PlanarSlice 面积为 `[0,0.8395850649648998,0.7107701381784515,0.6127912499999999,0.6126621503538968,0.6124409761744608,0] m²`。这些是 native_PlanarSlice_tessellated_estimate，绝不作为 STACK 的 A0/Amin/Ae。另一个闭合 STACK 的 OrderPolicy=1 已复开。
4. **混合截面放样 + 多段薄翼 + 腔体**：FUSELAGE 包含 SuperEllipse/GeneralFuse/EditCurve，编辑折线控制点逐点读回。WING 3.6 m 展长、2.78 m² 面积，同一 WING 保存 NACA6/Biconvex/Wedge/CST 四种站位，四个 Blend 模式与两组 elevon 增益读回。CST 上下系数 `[.1,.15,.1]` / `[-.1,-.15,-.1]` 复开一致。原生曲面端点割线夹角 29.05460409907714°。CONFORMAL 正内缩 Offset=0.04 m、U 裁剪 [0.2,0.45]，包围盒 `[0.552453467064877,-0.46,-0.36]..[1.3402560000000006,0.46,0.36] m`，位于父件包围盒内。
5. **COBRA、GEAR 与所有新增类型摘要**：COBRA 的 XradN=1.4、XlenA=2、YradN=0.6、ZradNL=0.4 等原生参数和 GEAR/Bogie ID/容器数值经过独立复开；前四组同样逐类型调用 inspectionSummary 并与独立原生参数比较。后端再用严格回执模型验证所有摘要。

每次新建模型的原生随机 ID 会改变文件 SHA；测试比较同一次保存的确切输入与独立读回，不把表中 SHA 当作所有重跑的固定常量。

## 几何诚实边界

- COBRA 在当前原生实现没有 XSecSurf；它使用半径、幂次、前后体长度参数。四族截面编辑属于 FUSELAGE/STACK，不能假称 COBRA 拥有这些截面。对称开关可能覆盖单侧半径，读回不符会拒绝，夹具显式解除对应对称约束。
- BOR 的 sigma_geom=Ae/Amin 只描述几何，不是 Stage 2 的 sigma_duct=Ae/Adisk；未实现任何涵道效率/推力验证。
- 原生 CONFORMAL 的正 Offset 为内缩；复杂曲线重蒙皮可能超出父件包围盒，组件会拒绝并要求调整 inset/trim。包围盒包含关系是必要检查，不能证明完整曲面包含、可用容积或结构强度。
- audit_geometry 的净距来自 GeometryAnalysis 原生三角网格，仅适用于声明的部件对和 sample_poses；不证明连续运动无碰撞。端点割线角度不等于全曲边重合。SurfaceIntersection/CAD 交线工具继续保留，未把本阶段的网格净距验证表述为精确 CAD 交线或全运动包络验证。
- 同一个 WING/BlendWingSect 不拆入两个几何集。几何与外形可追溯不替代气动、推进或结构证据。

## 复现和门禁

Schema：**15 tools / 27,850 B**，紧凑 HTTP JSON SHA `9a248f131a8c1ef1d19823c945530ec6a2cb8386b4e217127c6f3c84bbe9b6a2`，余量 150 B。无新增顶层工具。

```sh
SAME_ORIGIN=1 npm --prefix web/frontend run build
npm --prefix web/frontend run preview -- --host 127.0.0.1 --port 5197 --strictPort
# 另一终端；按本机安装位置设置 WEBVSP_TEST_CHROMIUM。
TMPDIR=/tmp WEBVSP_TEST_PAGE=http://127.0.0.1:5197 \
  node web/frontend/scripts/e2e/universal-stage1-native.mjs \
  web/frontend/scripts/e2e/fixtures/stage1 /tmp/webvsp-stage1-preview.json
```

未设置 WEBVSP_TEST_PAGE 时，回归脚本自行启动临时本地 Vite 资产服务器；backend pytest 的五组回归走此模式，仍禁止外部网络。可用 WEBVSP_STAGE1_CASE=case4 等单独诊断一组，正式五组验收必须不设置此过滤器。浏览器上下文与 Agent home 均为可丢弃的测试资源。

最终全量门禁（临时 Agent home，TMPDIR=/tmp）：

| 门禁 | 实测结果 |
| --- | --- |
| 前端 typecheck | 通过 |
| 前端 check:cycles | 227 个生产模块，0 环 |
| 前端 lint | 通过，保留现有 warning |
| 前端单测 | 92 文件，814 passed |
| test:python-live | 全部套件通过，包含组件导出/发现、写入前拒绝与边线退化检查 |
| 前端 build | 通过；native modules/constants 一致；保留现有大 chunk 提示 |
| 后端 ruff | 通过 |
| 后端 Schema | 15 tools / 27,850 B |
| 后端全量 | 538 passed，246.39 s；含五组真实浏览器复开和严格回执校验 |
| agent/evals | 41 passed |
| 生产构建预览 | 五组通过，每组两次独立原生复开，外部请求 0 |
| 文档链接 | 67 Markdown，0 缺失目标 |
| Python 运行时循环 | 138 模块，0 环 |
| git diff --check | 通过 |
| 禁改路径核对 | src/、Libraries/、agent/.data/、live_api_table.inc 无改动 |

日志：`/tmp/webvsp-stage1-backend.log`、`/tmp/webvsp-stage1-frontend-tests.log`、`/tmp/webvsp-stage1-build.log`、`/tmp/webvsp-stage1-preview.log`；Schema 报告 `/tmp/webvsp-stage1-schema.json`。临时预览服务在证据导出后关闭，未发布、提交、推送或替换部署。
