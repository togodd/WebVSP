# Stage 3.7 → Stage 4 → Stage 5 执行记录

批准日期：2026-12-01。基线 `357933a6`。按顺序执行，各小步独立提交。
此记录接续 [Stage 3 报告](STAGE3_REPORT.md) 和 [V2 执行记录](../AGENT_V2_PROGRESS.md)。

## 执行顺序与门禁

1. **3.7.1**：VLM 默认仅薄面；显式 hybrid 保留厚薄耦合；修正失败建议。
2. **3.7.2**：配平差分复制数组；study/trim 继承冻结模型集合；默认 trim wake=8；增强失败诊断。
3. **3.7.3**：ParasiteDrag settings 映射原生 inputs、类型和读回校验；拒绝未映射设置。
4. **3.7.4**：Python 回执去重并保持 <3.5 KB，完整证据保留 Artifact；补齐工具和领域技能速查。
5. **3.7.5**：扫角覆盖允许超集；稳定性独立校验；仅复测 C3。
   C3 验收：acceptance.passed、trim 收敛、正 CD、寄生阻力 SI 工况读回；
   model_calls≤16、local_tool_s≤210、renderer RSS<1.2 GiB；总耗时<180s 为目标。
6. **4.1**：C3 达标后复测 C6/C12，结合已通过 C1；新缺陷修根因并仅复测受影响用例。
7. **4.2**：C2/C4/C5/C7 → C8/C9/C10/C11；汇总 C1–C12 质量、耗时、内存、Trace 对账。
8. **5.1**：前后端全量静态/单测，Python-live、API audit、链接、循环、production guard、queue turn。
9. **5.2**：python-console-real、dual-wasm-stability、agent-engineering-ui、agent-optimization-run 四套 E2E。
10. **5.3**：保留生产数据，Docker build/up/smoke；:8090 同源验证 VLM/稳定性/trim/寄生阻力。

## 3.7.1

VLM/thin 在翼身模型上仅分配薄翼面集，GeomSet=-1；hybrid 显式分配厚薄两个集。
返回 excluded_thick_bodies 和原因，显式集合保持有效。失败提示引用翼面专用集。
验证：Python-live 全部通过（新增纯翼、混合 VLM/thin、hybrid、显式集合、无翼拒绝）；
后端 native digest 16 项通过。真实求解性能/正阻力在 3.7.5 的 C3 上验证，不以 mock 证明。

## 3.7.2

有限差分使用独立数组；study/trim 默认继承冻结模型集合，显式值优先且拒绝空/重复集合。
Trim 默认 wake=8；报告记录实际集合。错误保留关键早期行、完整尾行与工况，
study 失败额外附带集合、迎角、控制组；修复错误双冒号。
验证：7 项后端数值/集合/错误回归、2 项前端诊断回归、ruff、typecheck、生产构建通过。
数值测试在解析线性气动模型上执行实际生成的 Newton-Secant 代码；WASM 真配平留待 C3。

## 3.7.3

ParasiteDrag 的 settings 按原生输入类型映射，拒绝未知字段、非整数枚举和 settings/inputs 冲突。
大气与手动 Re/L 模式显式区分，拒绝在对应模式不起作用的工况；Mach-only 转为原生 Mach 速度模式。
执行后同时校验分析 inputs 和实际 FC_Alt/FC_Vinf/FC_Sref/FC_Mach 等原生结果。
其他非 VSPAERO 分析不再接受被丢弃的 settings。补齐 SI 枚举和工况技能说明。
验证：110 项既有设计/分析测试、新增后端契约回归（共 17 digest 测试）、
3 项前端映射/模式/实际结果负对照、typecheck、ruff 通过。真实工况在 C3 复核。

## 3.7.4

Python 回执去掉重复几何细节、源码/标准输出膨胀，保留候选 ID、哈希、紧凑几何/参考量。
完整 stdout/value/几何/model_summary 保存为 native_python_json Artifact，并返回 python_evidence。
内部 study 路径保留完整输出供可信报告解析，避免压缩破坏配平结果。
工具/技能补齐 VLM/hybrid/panel、集合继承、概念扫角与尾涡步数、CG 平移适用范围、SI 寄生阻力。
验证：102 项设计/生成数值回归、ruff、生产构建通过；长中文输出大小与完整证据恢复负对照通过。

## 3.7.5

扫角按相同快照/参考量/工况聚合并要求覆盖目标点，允许更密的有效超集；稳定性继续独立检查至少 7 个收敛历史。
新增超集、拆分扫描、不同快照不能拼接、稳定性发散负对照，16 项评测测试通过。

C3 复测额外定位并关闭三处集成遗漏：模型目录截断至 360 字符导致关键签名/单位说明不可见；
完整 Python Artifact 未加入 artifact_get 可读类型；trim 的残差变量 base 覆盖源文件路径。
保留 native 工具完整描述、补齐实际模型可见描述测试、项目范围 Artifact 读取测试和全模板配平回归。
同时纠正镜像控制面物理对称/原生增益符号说明和质量局部坐标/存储模式入口。
相关后端 167 项与 ruff 通过；前两次失败原始证据保留，不计为通过。

第三次单点 C3 验收通过，详见 [结构化结果](STAGE37_C3.json)：13 次模型调用；
本地工具累计 97.828 s；Agent 回合 176.755 s；含页面启动/独立重开等总耗时 234.121 s。
<180 s 目标只在 Agent 回合达成，端到端目标未达；不把 provider 等待算作本地计算。
真实 trim 4 次评估：CL=0.399986、Cm=-0.0000907、CD=0.030271；集合继承 -1/3。
寄生阻力 SI 输入及实际工况读回通过；保存后独立重开、几何、迎角覆盖和内存门禁通过。


## 4.1 · 金丝雀修复与复测（进行中）

C6/C12 的失败记录保留，尚未宣称通过：

- `/tmp/webvsp-stage4-canary-v4`：C6 因评测期间误重建 dist、旧哈希 Worker 资源消失而取消，
  该次不能用于验收；C12 工程校验与 Trace 通过，但误读 airfoil_profile 返回结构，Python 失败率 20%。
- `/tmp/webvsp-stage4-canary-v5`：C6 即时回读翼展 +8%，独立重开仅 +4.834%，且一次错误 API 调用；
  C12 工程与 Trace 通过，但 points=17 越过 21..400 的 SDK 约束，两者均未通过可靠性门禁。

大型模型的独立重开脚本原先逐参数等 8 ms 轮询；现在每批 64 项，仍读取相同的全部原生字段。
真实 Chromium 对 v5 的原始 C6 产物逐字段比较，几何和 VSPAERO 设置完全相同，重开耗时 9.295 s。
没有跳过独立引擎、原生参数、受保护部件或保存文件检查。
确定性缩放核验同时证明：使用原生 TotalProjectedSpan → TotalChord 整翼 setter，保存重开后
span_ratio=1.08、area_ratio=1.00，受保护部件/安装姿态/拓扑门禁通过。
见 [缩放与批量重开证据](STAGE4_RESCALE_CHECK.json)。
