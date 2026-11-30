---
name: stability-and-trim
description: 从同快照收敛扫描或明确气动导数估算纵向静裕度、中性点与线性零力矩根；核对参考CG、弦长、坐标轴和单位，区别稳定与可控配平。
version: 3.0.0
allowed-tools: []
---

# 纵向静稳定与配平

## 选择证据

vsp_analyze(action="static", arguments={...}) 消费 completed、参考量核验、全点收敛且物理筛查通过的孤立 run_id；也可使用用户给定 CLalpha、Cmalpha、CL0、Cm0 与 derivative_source。两种来源不能混用。run_id 分支使用 length_unit=native、x_axis=aft_positive；模型长度没有元数据证明时不要转成米。

读取或修改 VSPAERO 参考量时用 `vk.vspaero_settings()` / `vk.configure_vspaero(...)`；它们是容器参数，不是几何，不要对 `VSPAEROSettings` 调 geometry_inspect。保存前把改进后的 Xcg 写回 VSPAEROSettings 并重开候选核验。

力矩 Cm 必须是关于指定 CG/reference_chord 的正抬头系数。Xcg/Ycg/Zcg 是求解参考点，不是原生质量计算重心。参考点改变后重新求解或采用明确的力矩转换，不用旧 Cmalpha 证明新CG的稳定性。

## 线性关系

在同单位 alpha 下拟合 CL=CL0+CLalpha*alpha、Cm=Cm0+Cmalpha*alpha，工具统一输出每弧度导数。对于 CLalpha>0，SM=-Cmalpha/CLalpha；OpenVSP x向后时 x_np=x_cg+SM*c。x向前的用户导数采用相反坐标增量。Cmalpha<0 表示该线性定常模型纵向静稳定，不代表动态稳定。

Cm=0 的线性根 alpha=-Cm0/Cmalpha；只有落在采样范围内才不属于外推。巡航 CL 必须由 W/(qS) 得到，再检查该 CL 对应力矩和控制面能力。零力矩根不证明有足够升力、控制余量或可控配平。

## 失稳与迭代

先声明符号：x 向后为正、Cm 抬头为正、CL 向上为正。力矩转移为 Cm_CG=Cm_AC+CL*(x_CG-x_AC)/c。CG 在 AC 前方时，正升力贡献低头力矩；CG 在后方时才贡献抬头力矩。因此仅凭对称翼型 Cm_AC≈0，不能断言正升力一定抬头，也不能证明能配平。用明确的 CG/AC 与目标 CL 代入公式再解释。

对于 CG 在气动中心前方、需要正升力的稳定无尾设计，通常需正的 Cm_AC 或等效控制面抬头力矩抵消升力低头力矩；反弯翼型或上偏升降副翼可能提供该贡献，实际符号/幅值须由极曲线或同参考求解证明。不要把反弯一概写成负 Cm0，也不要把任意 NACA 2xxx 称为反弯翼型。整机 Cm0、翼型 Cm_AC 与特定 CG 下巡航力矩不能混为同一个量。

若 Cmalpha>=0，先核对符号、坐标、参考量和收敛；再评估前移 CG 假设、尾翼面积/尾臂、布局或控制策略。无尾/鸭式不要机械增加常规平尾。改进后保持流动与归一化参考量一致公平比较；改变参考CG的试验必须明确这是不同力矩参考假设。

后掠/洗出本身不证明中性点移动方向、纵向配平或航向稳定。没有 Cn_beta 等相应证据时，航向稳定结论写为未评估，不能由“无垂尾”直接宣布负稳定性。

## 限制与交付

报告样点/范围、拟合优度、CLalpha/Cmalpha、CG/chord单位、SM、中性点、零力矩根与外推标记。横航向、动力学、推进/滑流、柔性、控制面效率与铰链力矩未覆盖。原生 MassProps 也只有在完整可信质量分布下才说明实际CG；有效实心密度示范不是装备完备飞机。

## 原生控制面配平与模态

用 vsp_trim_solve 同时求 CL=任务所需值、CMy=0，输入冻结 snapshot_ref、真实 active control_group_index、alpha/deflection 上下界与求解预算。每个评估都重新打开源并实际执行 VSPAERO；收敛残差门禁通过后才返回候选。声明式 add_control_surface 可指定 deflection_mode；vsp_python 的 vk.add_control_surface 用 mode='elevon' 一次建立俯仰/滚转两组。历史模型的镜像控制面增益未必产生对称俯仰响应：先读取每个 Surf_*_Gain，验证小幅正负偏转的实际 ΔCL/ΔCm/ΔCl；不要仅凭组名称其为升降舵。工具不擅自改混控增益。原生 DeflectionAngle 与正升降舵方向必须用实际导数描述。

vsp_design_study 支持最多两变量网格或带显式 constraints 的有界最小/最大，以及一变量有括区的目标反解。用 inspect 得到的有效 parameter_ref 和 native limits。改变几何/控制偏角时从冻结源重开，避免累积漂移；仅迎角变化复用几何。缓存等价采样点并执行原生回读。目标未达容差、预算不足、残差未通过时报告失败，不能把最后一次迭代称为最优。

vsp_dynamic_modes 必须使用同一冻结模型的 native_analysis_json MassProps 与 -stab 证据，且所有基准/扰动工况收敛。显式给定模型 m/ft、求解密度单位、声速、机体坐标推力。MassProps CG 必须等于气动力矩参考点；不满足需重算。原生正惯性积先组成负非对角惯性张量，再旋转到前/右/下机体轴。CFx/CFz 需反号；CMl/CMm/CMn 已是机体轴，p/q/r 导数也已按机体轴定义，不再反号。Alpha/Beta 是每弧度，p/r 按 b/(2V)、q 按 c/(2V) 无量纲化。只采用 Mach 导数，避免与 U 导数重复计入。

输出九状态 u/v/w/p/q/r/phi/theta/psi 矩阵、特征值、阻尼、周期与无量纲状态参与度。位置积分器省略，保留中性 yaw。-stab 没有提供 alpha-dot 时显式置零；通用内核允许有来源的 alpha-dot。未包含控制律、气动弹性、推进动态，不把局部线性模态扩展为全包线稳定证明。

flight settings 可显式覆盖 MachStart/Vinf/Rho/Xcg/Ycg/Zcg 与参考尺寸，须统一速度、密度及长度单位；显式 Sref/bref/cref 要 RefFlag=0。求解器验证实际 history 值，不只信输入。普通研究的几何变更仍逐次重开和重建，不能承诺跨几何缓存或任意有约束全局最优。

目标 metric 支持 cl/cd/cmy/ld、static_margin、TotalArea/TotalSpan。几何 metric 必须给 metric_geometry_id；纯几何目标不启动 solver。static_margin 由两个收敛迎角的 −ΔCm/ΔCL 得到，每个变量点消耗两个原生评估，alpha_step_deg 明确间隔。constraints 每项为 {metric, lower?, upper?}，必须给至少一个界，输出选点必须在 tolerance 内满足全部界；不是全局最优或失速验证。
