# WebVSP agent run trace：可观测性文献证据

**结论：先定义要区分的故障，再决定记录什么。** Trace 能把跨边界的记录串成可检查的执行路径；它不自动补齐未观测事件，不证明业务目标达成，也不把调用关系变成根因证明。下表将原文结论与对 WebVSP 的推论分开；后面的实验仅为建议，未执行。

## 证据矩阵

| 主题 / 一手文献或正式规范 | 原文支持 | 对 WebVSP 的含义与边界 |
| --- | --- | --- |
| **状态可辨别性** · Kalman，[Canonical Structure of Linear Dynamical Systems](https://doi.org/10.1073/pnas.48.4.596)，PNAS 1962，§1 | 在线性动态系统中，外部输入—输出关系一般只能唯一确定规范分解中的可控且可观部分（允许等价的状态坐标变换）。 | 借用「不同运行能否留下可区分记录」这一思想，不把线性系统秩检验套到随机、异步的 agent，也不声称可重建模型内部状态。 |
| **离散事件可诊断性** · Sampath 等，[Diagnosability of Discrete-Event Systems](https://doi.org/10.1109/9.412626)，IEEE TAC 1995；[作者机构收录的原文摘要](https://its.berkeley.edu/publications/diagnosability-discrete-event-systems) | 在给定离散事件模型和部分观测的假设下，用可见行为识别故障类别；论文建立可诊断性判据。核心问题是故障发生后，在有界的后续事件内，是否仍有未发生该类故障的路径与同一组观测相容。 | 定义候选故障、允许的行为、可见记录及观测窗口。若两种故障在该窗口内能产生同一证据，不能保证逐次唯一归因；应保留候选或标「未知」。 |
| **分布式追踪** · Sigelman 等，[Dapper](https://research.google/pubs/dapper-a-large-scale-distributed-systems-tracing-infrastructure/#page-content)，Google 技术报告 2010 | 以 span 组织跨组件活动，共享库埋点和采样是降低开销、扩大覆盖的设计取舍。 | 优先观察高价值的请求、工具、引擎和产物边界。只对已记录且正确关联的路径作结论；不能外推 Google 的采样率、成本或覆盖结果。 |
| **上下文传播** · [W3C Trace Context Level 1](https://www.w3.org/TR/2021/REC-trace-context-1-20211123/#trace-context-http-headers-format)，2021 Recommendation，§§3、5–6 | 规范定义 HTTP `traceparent`（版本、trace ID、调用方的 parent ID、flags）与可选的厂商状态 `tracestate`；`sampled` 不保证端到端采集。 | 复用 HTTP 关联格式不等于 Worker/Wasm 自动传递上下文；非 HTTP 边界须另行验证关联是否保留。传播字段不放敏感数据，也不用作身份或权限凭据。 |
| **跨度与日志** · OpenTelemetry [Tracing API：Span、Links、Status](https://opentelemetry.io/docs/specs/otel/trace/api/#span)、[Logs Data Model：时钟与关联字段](https://opentelemetry.io/docs/specs/otel/logs/data-model/#log-and-event-record-definition)（核心规范，Stable，个别小节另标状态） | Span 表示操作，含父关系、起止、事件、状态与 links；日志可带 `TraceId`/`SpanId`，`Timestamp` 是源端发生时间、`ObservedTimestamp` 是采集观察时间。 | 区分业务 run、逻辑调用、重试尝试和遥测 span 的粒度。使用明确的消息/依赖关系关联异步交接，别只靠时间排序；span 的 `Ok` 只说明该 span 所代表操作的完成，不自动验证业务目标。 |
| **Agent 过程评估** · Yao 等，[ReAct §2](https://arxiv.org/html/2210.03629v3#S2)，ICLR 2023；Ma 等，[AgentBoard §2.2](https://arxiv.org/html/2401.13178v2#S2.SS2)，NeurIPS 2024 | ReAct 区分模型生成的文本、动作与环境返回；AgentBoard 在终局成功之外，用预定义子目标衡量部分进展。 | 分开模型声明、运行时动作、环境响应；将可核验的子目标另计。轨迹可不同而结果等价；进度分数依赖子目标设计，不代替最终验收。 |
| **Agent 结果验证** · Zhou 等，[WebArena §3.2](https://arxiv.org/html/2307.13854v4#S3.SS2)，ICLR 2024 | 对改变环境的任务，用可执行的检查检验网页或底层数据状态的功能正确性，不要求逐步复刻参考轨迹。 | 用独立读回或产物检查评估几何、参数、求解结果等任务谓词；报告验证器覆盖的判据、容差和版本。代理说「已完成」、工具返回成功或某个文件存在，都不是语义验收。 |
| **模型自述的边界** · Turpin 等，[Language Models Don’t Always Say What They Think](https://par.nsf.gov/biblio/10542779/media/xml)，NeurIPS 2023，§§2–4、6 | 在原实验中，输入偏置信号可改变回答，却未体现在模型给出的解释里；对照能找出不忠实实例，不能证明解释忠实。 | 模型生成的解释是待核验的自述，不是内部推理的测量值，也不是根因证据。诊断优先依赖外部动作、回执和状态，不要求采集原始推理文本。 |
| **日志诊断的界限** · Oliner 与 Stearley，[What Supercomputers Say](https://doi.org/10.1109/DSN.2007.103)，DSN 2007；[机构索引中的原文摘要](https://api.openalex.org/works/https://doi.org/10.1109/DSN.2007.103?select=title,abstract_inverted_index) | 五套真实系统日志的研究发现，多数样本日志缺少重要运行上下文；作者将该信息概括为 operational context。 | 一条错误常是下游症状。时间邻近、错误级别、父子跨度乃至同一 run 内共现，只能帮助缩小范围；需额外状态或干预来区分候选原因。日志缺行不等于事件没发生。 |

## 实验注意点（未执行）

1. **制造同表象、不同成因的对照。** 例如同样在界面报「超时」：调用未被接收，或引擎已更新但回执未到；再加入「回执成功但读回不符」与正常对照。事先固定窗口、故障标签与允许的候选集合；用注入点记录或只读状态检查取得独立真值，不把标签泄露给诊断者。也要测试本来就不可区分的对照，要求报告「未知」，而不是猜一个根因。
2. **用同一批运行做观测消融。** 配对盲评三种视图：A 仅最终状态/无关联日志，B 加结构化调用链，C 再加独立状态检查的可见证据；评分真值始终另存。固定初始模型、任务与判定规则，记录版本、预算和随机性配置，重复运行。把「轨迹回看」和「重执行」分开：看到已有记录不意味着可以重现并发、随机采样和外部状态，更不应重放有副作用的动作来查看日志。
3. **分开测诊断、验收与采集可靠性。** 按故障类报告混淆矩阵、正确定位比例、错误唯一归因比例及未知率（给出分母与不确定区间）；另计业务验收通过率、所需阶段证据的缺失率和采集成本（每 run 字节数、延迟开销）。不要以 span 数量或只在已采样 run 上的表现代替总体覆盖。若为诊断偏采失败样本，报告采样策略，不直接用样本比例估计线上故障率。
4. **把遥测自身当成可能失效的系统。** 单独考察记录未采集、已知丢失、重复、乱序、延迟和截断；仅在有证据时标注具体缺失原因，否则标「未知」。用源内顺序和实际消息关联建立偏序；跨端墙钟只辅助展示，不据其推断先因后果。默认保留结构化摘要和获准访问的证据引用，不把提示词、凭据、模型文件或原始工具载荷放入传播头或默认遥测。

**可报告的结论示例：**「在给定任务集、已知故障集合和观测窗口内，额外证据让两种超时从不可区分变为可区分。」不能据此声称「WebVSP 的所有运行状态可观察」或「trace 已证明生产事故根因」。

查证范围：W3C、OpenTelemetry 及 agent 研究查阅了规范或论文正文；Kalman 核对了 PNAS 可检索的正文段落及 DOI；Sampath、Oliner、Dapper 核对了出版记录及原文摘要/可检索段落，未逐页核读全文。
