---
name: aircraft-conceptual-workflow
description: 飞行器从需求到概念交付的阶段选择：电动/活塞/涡桨/喷气，常规/鸭式/无尾/飞翼。用于多学科设计任务，不用于单次参数读写。
version: 4.0.0
allowed-tools: []
---

# 通用飞行器概念设计流程

## 明确任务与证据等级

记录载荷、MTOW（若未知则明确质量范围）、速度/高度、航程/续航、翼展/机场约束、推进和构型。质量用 kg，重量用 N，真实空速与地速分开。将用户需求、可调整假设和实测证据分别列出；不把输入任务航程写成已实现航程。

简单问题直接计算。多阶段任务用 task_workbench(action="update", arguments={...}) 保持依赖和预算；只问会改变方案或验证的关键未知量。用户未选择构型时可比较少量明确假设方案，不能替用户把估算假设升级成硬要求。

## 约束与初始闭合

先用 aircraft_sizing(action="constraints", arguments={...}) 检查失速翼载、巡航/爬升/盘旋与近似起飞滑跑；CLmax、CD0、e、AR 必须有来源或明确为假设。用 aircraft_sizing(action="estimate", arguments={...}) 做电能、BSFC 或 TSFC 单航段质量账本，空重含推进系统，避免重复计数。机型名称不提供隐含经验系数。

长航时/HALE 重点核对高度密度、雷诺数、推进能力随高度变化与能量质量；通航/运输机还需机组、系统、燃油与机场任务。没有通用的 UAV/运输机阈值能代替用户需求。

## 布局、迭代与分析

全新任务用 vsp_base(action="blank")；改现有模型先 vsp_inspect(action="live") 与 vsp_base(action="live")。复杂构型优先 vsp_python + 内置 vk 一次建立可检查候选，自动返回原生摘要；按需加载对应构型短技能。小改用 vsp_design；只有需要低层参数/站位时才查 vsp-parameters。复用最新 candidate_ref，避免从空白重复建模。

几何约束是原生读回，性能与稳定另有证据。需要气动时加载 vspaero-result-audit，用 atmosphere 生成一致流动条件，固定参考量后分析。静稳定/配平用 stability-and-trim；只有密度与单位明确才讨论质量重心。每个学科结果标出能力限制。

## 权衡与交付

先检查重量/能量闭合、几何和工况，再比较性能。相同参考量和目标点的 A/B 才能比较系数；改型不是自动的有效基线。保留用户保护对象、历史文件和授权范围。

另存文件使用 workspace_save_candidate，引用当次已验证回执的路径、durable SHA-256、候选摘要；给出满足/不满足/证据不足的需求表及下一步。未完成求解、质量或操稳校核应如实交付阶段结果。

## 深度原生闭环

使用 `vsp_analyze(snapshot_ref, options={analysis:...}, analyses=[...])` 选择 vspaero_sweep/vspaero_stability、comp_mass、parasite_drag、wave_drag、blade_element、surface_intersection、fea_mesh 或 export_cad；`analyses` 在同一冻结快照上批量运行多类分析并返回多份 digest。直接消费 digest；完整数据按 artifact_get query 取回，不因截断重复求解。多航段 mission 与 vsp_dynamic_modes 消费同快照证据。稳定配平先读控制增益，再 `vsp_trim_solve`，不能用线性零矩根取代可控配平。`vsp_design_study` 用读回参数 ID、边界和目标迭代；仅按实际通过的残差/容差称成功。

旋翼/复合翼/eVTOL 先做显式悬停、OEI和过渡筛选与多航段能源账本；WaveDrag 仅用于适用的超声速面积律范围，不验证跨声速 drag rise。交付同时给四视图、原生尺寸、气动力参考量、质量来源、任务闭合及未覆盖的操稳/结构问题。
