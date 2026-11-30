# Stage 3 验收报告：专业工程工作台与 OpenVSP 深度融合

日期：2026-11-30  
分支：`refactor/agent-v2-native`  
范围：Stage 3 完成并暂停；Stage 4 未执行

## 结论

Stage 3 已完成。工作台现在以每个 Agent 回复的一张工程交付卡呈现候选、四视图、
原生分析、收敛等级、同参考量对照和关键动作；轻量准备步骤可折叠，VSPAERO 只展示
真实解析到的工况与残差。候选部件、主 3D 视口、实时模型、FLTK 模型树、Results Viewer
和上下文发送链路已通过真实 Chromium + WASM + Pyodide 回归。

## 交付

### Stage 2 审计修平

- 选中部件上下文由最多 120 次串行参数 RPC 改为一次原子
  `agentGeometryInspectV1` 读取，包含模型 epoch 校验、核心尺寸、XForm 和对称份数。
- Results Viewer 状态提示完成中英双语；打开 3D Cp/尾涡前收起工作区浮层。

### 回合级工程交付卡

- 同一回复只渲染一张 `TurnDeliverableCard`，逐工具行不再重复挂载 `DesignSummary`。
- 聚合最新候选、全部分析 receipt、四视图、`.lod/.adb/.adb.cases/.polar` 和导出产物。
- 同名产物只保留最新候选版本，避免基线/候选 `.adb` 重复按钮。
- 显示 `tight / standard / concept / diverged` 收敛徽章及精确残差、同参考量比较表和下载入口。
- 应用与撤回直接位于交付卡；真实 E2E 验证应用 2→3 个几何、撤回回到 2 个几何且模型字节哈希恢复。
- 四视图支持灯箱放大；极曲线、阻力、俯仰力矩和展向 `Cl(y)` 四类图可直接切换。

### 分层执行轨迹与真实进度

- 连续成功的 `atmosphere / calculate / vsp_base / knowledge_skill / task_workbench / vsp_inspect`
  折叠为一行，可展开全部参数和回执；失败或未完成的调用保持可见。
- VSPAERO 输出只解析文本中实际存在的 case、α、wake iteration 和 residual，不生成虚构百分比。

### 场景化启动器

- 空模型优先“从需求生成概念机”。
- 已有实时模型优先“诊断当前模型”。
- 有选中部件时优先“优化选中部件”，草稿包含部件名称、类型和原生 ID。
- 启动器只填草稿，不自动发送。

## 验证

| 门禁 | 结果 |
| --- | --- |
| 后端 Ruff | 通过 |
| 后端 pytest | 821 passed |
| 前端 Vitest | 71 files / 708 tests passed |
| Node eval | 12 passed |
| TypeScript | 通过 |
| Runtime cycles | 196 production modules / 0 cycles |
| Production build | 通过；保留既有 chunk/dynamic-import warning |
| Lint | 0；保留既有 React warning，不宣称 warning-free |
| Python-live | 通过 |
| API bridge audit | 780 functions / 122 shapes / 0 problems |
| Markdown links | 80 files / 0 missing |
| Python cycles | 123 modules / 0 cycles |
| Production guard | 通过 |
| `agent-vspkit.mjs` | 通过 |
| `agent-engineering-ui.mjs` | 无缓存现场运行通过 |

`agent-engineering-ui.mjs` 不读取 `/tmp` 预置模型。它现场用 `vspkit` 生成基线、候选、
两轮 VSPAERO 扫描和四视图，并验证：

1. 单交付卡与四图 Tab、收敛徽章和灯箱；
2. 候选部件芯片聚焦且不修改实时模型；
3. 3D Cp/尾涡按最大 L/D 选择真实工况；
4. AI 入口只预填选中部件草稿；
5. 应用、字节级撤回、再次应用和刷新后工作区持久化；
6. 推荐值必须显式点击并可单独提交。

结构化证据：[stage3-ui.json](stage3-ui.json)  
交付卡截图：[stage3-deliverable.png](stage3-deliverable.png)  
启动器与问题卡截图：[stage3-engineering-ui.png](stage3-engineering-ui.png)

## Git

- `9d8ef7d0`：原子选中部件上下文与 Viewer 国际化
- `af4306c0`：回合级工程交付卡
- `e8c393a9`：轻量步骤折叠与真实求解进度
- `97dc0f9e`：场景化启动器
- `2a47e79d`：自包含真实浏览器 E2E 与证据

## 限制

- Stage 4 的 C1–C12 全矩阵、重复实验、生产 Docker 重建和发布冒烟尚未执行。
- 页面仍没有可靠的模型长度单位 API；现场上下文保留 `length_unit: native`，模型必须结合用户声明和原生读回判断单位。
- 收敛仍按共享概念级策略分级，coarse 证据只能用于概念判断，不能宣传为严格数值认证。
- 应用/撤回是实时未保存编辑的回滚闭环；正式保存、版本发布和团队协作不在本阶段范围。
- 独立裁判评分仍为 `null`，Stage 3 的 E2E 不代表完整飞行器工程认证。
