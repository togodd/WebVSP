# Slice B 零 Blueprint 可插拔交接

2026-12-03。前置视觉切片见 [Slice A](UNIVERSAL_SLICE_A_HANDOFF.md)。本切片实现声明式组合与可追溯证据，不把几何元数据登记解释为尚未实现的 Stage 1 几何原语已接通。

## 改动与合同

- [TopologyGraph](../../agent/backend/app/engineering/domain/topology.py)仅保存逻辑角色、原生 geom_id、父子/关节/净距引用，检查未知引用、父节点环、姿态及执行器引用；不建立独立几何真源。
- [EvidenceBundle](../../agent/backend/app/engineering/domain/evidence.py)逐项记录适用域、收敛、假设与缺失项，验证候选 SHA 一致；[ValidityEngine](../../agent/backend/app/engineering/validity.py)由已激活 Trait 生成每个 EvidenceItem 的适用域与缺项，[项目证据入口](../../agent/backend/app/agent3/evidence.py)保留锁定版本校验。
- [CapabilityRegistry](../../agent/backend/app/engineering/capabilities.py)校验 SemVer、JSON Schema、权限和成本类别；几何原语保留未接通元数据，不虚报成熟度。
- [PackRegistry](../../agent/packs/registry.py)自动发现 Trait/Blueprint，禁止脚本、可执行文件及符号链接；显式锁定 PyYAML，使用 SafeLoader 子类，拒绝自定义对象构造、别名及重复键。规则与方法卡不执行任何代码。
- [包定位](../../agent/backend/app/engineering/pack_loader.py)兼容宿主与容器；[启动组装](../../agent/backend/app/bootstrap.py)验证全部已安装包。[知识工具](../../agent/backend/app/agent3/tools_impl.py)复用 name 字段，公开 `pack_catalog` / `pack_load`；逗号分隔 Trait ID，无需 Blueprint。
- [EngineeringTaskStore](../../agent/backend/app/agent3/task_state.py)原子锁定 `{id,version,sha256}`；[运行守卫](../../agent/backend/app/agent3/tools.py)在恢复后调用前重新核对锁定内容，禁止已变化的包继续执行。
- [Dockerfile](../../deploy/docker/agent.Dockerfile)复制 `/app/packs/` 并赋权；[评测源冻结](../../agent/evals/evaluation_source.py)的 digest/freeze 两个目录元组均包含 `agent/packs`，有[独立回归](../../agent/evals/test_evaluation_source.py)。

首批 4 个 Trait：`wing_body_blending`、`image_reference_alignment`、`vtol_rotor_duct`、`supersonic_area_rule`。Slice B 无预设 Blueprint。`wing_body_blending` 明确同一 WING 不可拆入厚薄双集合，并要求独立实体使用互不重叠集合。涵道的 `sigma_geom` 与 `sigma_duct` 保持区分；Stage 2 物理能力仍须另行实现。

数值约束取交集，互斥策略/方法前提及同 ID 不同定义均报 `PACK_RULE_CONFLICT`，列出双方 `pack_id@version`；适用域按 method/axis 取最窄交集，空域列入 `unavailable_methods` 并生成逐项警告。审计、失效模式、必问项及缺失模板按 ID 去重。

## 回放与门禁

[专项测试](../../agent/backend/tests/test_universal_slice_b_packs.py)覆盖脚本拒绝、能力依赖、集合策略与数值冲突、适用域交集、包锁定检查点续跑、评测源摘要和冻结副本，以及真实 Chromium/WASM 零 Blueprint 回放。

核心回放动态组合 `wing_body_blending + image_reference_alignment`，先验证依赖与规则，再用通用 WING/FUSELAGE 原语构建 5.2 m 展长、0.7 m 弦长及 3.4 m 机身的候选。保存 `.vsp3`，独立引擎验证输入 SHA、原生 ID 与参数一致，最后绑定 TopologyGraph 与逐项 EvidenceBundle。几何项为 `native_reopen_verified`；视觉项仍为 `unscaled_concept`；气动项为 `analytical_polar/unconverged`，保持缺项，未伪造求解收敛。

Schema 为 **15 tools / 27,850 B**，紧凑 HTTP 请求 SHA `9a248f131a8c1ef1d19823c945530ec6a2cb8386b4e217127c6f3c84bbe9b6a2`。Docker COPY/chmod 已静态核对，未发布或替换运行容器。评测单测 41 passed。

一次零 Blueprint 原生回放的冻结 SHA：`e61267a3ea726d022f7c64cc88faab7dad3d5719e794f6127ac4ec4d6204cb0b`。独立重开保留 2 个原生部件，展长 5.2 m、机翼面积 3.64 m²、弦长 0.7 m、机身长度 3.4 m 的读回一致，外部网络请求为 0。此次 JSON 可从 `/tmp/webvsp-slice-b-replay.json` 查看；再次重放会因原生随机 ID 得到不同 SHA，测试在单次重放内核对字节与独立读回。

最终合并门禁（临时 home、无部署数据）：

| 门禁 | 结果 |
| --- | --- |
| uv sync --locked --extra dev / ruff | 通过 |
| Slice A/B、合同和检查点专项 | 46 passed，后追加运行期锁定/YAML 拒绝两项通过 |
| 后端全量 | 536 passed，106.72 s |
| 评测单测 | 41 passed |
| Schema | 15 tools / 27,850 B |
| 前端 typecheck / cycles | 通过，227 个生产模块无循环 |
| 前端单测 | 91 文件 / 806 passed |
| 前端 lint / python-live / build | 通过，lint 保留已有 warning |
| 文档链接 | 66 Markdown，0 缺失目标 |
| Python 运行时循环 | 138 模块，0 环 |
| git diff --check / 禁改目录 | 通过；src/、Libraries/、agent/.data/ 无改动 |

Stage 1/Stage 2 尚未在此交接中验收，成熟度表保持原状态。
