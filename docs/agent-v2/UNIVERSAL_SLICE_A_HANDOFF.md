# Slice A 视觉闭环交接

2026-12-03。实现范围为逐图参考外形量测、有界比对、冻结原生文件独立复开；不代表气动、推进、结构或电磁验证。后续阶段见[总设计](UNIVERSAL_AIRCRAFT_PLATFORM_DESIGN.md)。工作区原有 Stage 0 改动保持保留，无 commit/push，无部署数据写入。

## 改动

- [依赖](../../agent/backend/pyproject.toml)与 [uv.lock](../../agent/backend/uv.lock)显式锁定 Pillow；附件解码不再依赖偶然安装的图像库。
- [逐图合同](../../agent/backend/app/engineering/domain/vision.py)：UV、尺度锚点、相机假设、裁剪/旋转/翻转、不确定度、三种尺度状态与分离的 IoU/尺度误差。每张图的标志点独立归属。
- [确定性量测](../../agent/backend/app/engineering/vision.py)：Pillow/NumPy 阈值与封闭外廓填充、包围框、17 个站位前后缘与弦长比例。图纸须显式裁剪掉文字及比例尺；尺度锚点始终用完整附件 UV。轮廓对齐采用保持长宽比的等比缩放。红色为仅参考图，蓝色为仅候选，重叠为灰色。
- [路由](../../agent/backend/app/models/capabilities.py)与[消息组装](../../agent/backend/app/agent3/langchain_engine.py)：主模型显式视觉授权或独立视觉模型，返回经过领域模型校验的 JSON；纯文本模型不接收图片字节。独立模型不得伪造人工确认。
- [视觉服务](../../agent/backend/app/agent3/vision_tools.py)：作用域检查、项目 artifact、SQLite 并发完成校验及最多 3 次完整比对。相同参考内容重新提取不会重置预算；达到预算返回历史最优候选与剩余误差。显式目标为 `min_view_iou - max_view_scale_error`。
- [阶段门控](../../agent/backend/app/agent3/vision_gate.py)在[工具入口](../../agent/backend/app/agent3/design/tools.py)阻止尺度未确认、闭环未完成及非最优冻结 SHA 的昂贵分析，也约束声明含 solver 的 Python。
- [后端渲染](../../agent/backend/app/agent3/design/render_tool.py)与[前端渲染](../../web/frontend/src/viewport/renderEngineeringViews.ts)：同视角的 `top_ortho` / `side_ortho` / `front_ortho` 黑白轮廓 PNG，无标注、网格或透视；保留原有工程四视图默认行为。
- [核心回归](../../agent/backend/tests/test_universal_slice_a_vision.py)及[原生浏览器 oracle](../../web/frontend/scripts/e2e/universal-slice-a-vision.mjs)。浏览器只访问临时本地 Vite 资产；禁止外部请求，不使用 provider 或部署 home。

为完成全量门禁，同时修正已有 Stage 0 工作树中的窄范围问题：[solver](../../web/frontend/src/agent/isolated/solver.ts)的未使用变量和 ArrayBuffer 类型，更新[集合诊断测试](../../web/frontend/src/agent/isolated/solverDiagnostics.test.ts)、[错误字段断言](../../web/frontend/src/agent/isolated/workerErrors.test.ts)和[原生分析断言](../../agent/backend/tests/test_agent3_native_digest.py)。显式重叠集合交由原生 preflight 诊断，断言不再期待静默改写。

## 单图完整回放

上传夹具为 400×300 PNG，机翼轮廓 200×100 px，独立比例尺 100 px=2 m。显式裁剪为图高 70%，保留图外尺度锚点，确定性读出展长 4 m、弦长 2 m。原生 `WING` 使用 Span/Root_Chord/Tip_Chord 驱动组建立矩形平面形，生成三视图轮廓及 `.vsp3`。

一次真实回放记录：

| 检查 | 结果 |
| --- | --- |
| 归一化 silhouette IoU | 0.996078431372549 |
| scale_error_frac | 0.0 |
| 冻结 SHA-256 | `73bab62e4383f0710e8e7b4eb2d37045dff9640121d3def29393c29408f5b41e` |
| 独立引擎重开 | 文件输入 SHA 一致；原生 ID、参数及包围框与首次读回一致 |
| 原生展长读回 | 4.0 m |
| 外部网络请求 | 0 |

SHA 是该次保存的文件哈希；OpenVSP 新建对象的随机 ID 会使另一次正确重放的 SHA 不同。测试在每次运行内验证自己的保存字节与独立重开，完整证据保存在临时项目内容寻址 artifact。可设置 `WEBVSP_SLICE_A_EVIDENCE=/tmp/webvsp-slice-a-replay.json` 导出本次 JSON。

## 调用与验收

不增加顶层工具。`knowledge(action="vision", name="reference_extract", reference=<JSON observation 或 observation 数组>)` 返回 `spec_ref`。`vsp_render` 的 `annotations.silhouette_view` 选择正交轮廓。随后 `knowledge(action="vision", name="visual_diff", reference=<JSON {spec_ref,snapshot_ref,render_refs:{attachment_id:render_artifact_ref}}>)`。

Slice A 完成时 Schema 为 **15 tools / 27,823 B**，请求 SHA `909b1310fc053c2cd2dba814f0a34bde06d0ac118a55a7d8311f61795264f43f`。后续 Slice B 枚举增量见其交接。

已运行：`uv sync --locked --extra dev`、ruff、专项 55 passed、后端全量 526 passed；前端 typecheck/cycles、91 文件 806 passed、lint（已有 warning）、`test:python-live`、build；文档链接与 Python 运行时循环均通过。新增封闭线稿回归与 Slice B 后的最终合并门禁记录于 [Slice B 交接](UNIVERSAL_SLICE_B_HANDOFF.md)。

边界：真实视觉 provider 连通尚未运行，独立路由用离线 HTTP transport 验证；透视相机求解、开放线稿补全与语义特征推断不属于确定性轮廓量测。高置信度仅描述外形。无尺度比例模型允许几何交付，物理分析须人工确认尺度。
