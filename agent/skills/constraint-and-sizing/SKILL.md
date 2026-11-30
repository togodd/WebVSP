---
name: constraint-and-sizing
description: 失速/巡航/爬升/盘旋约束、推进匹配和质量能源闭合。使用确定性 SI 工具与用户来源参数，覆盖全谱系固定翼；无通用小无人机经验阈值。
version: 3.0.0
allowed-tools: []
---

# 约束与质量能源闭合

## 最少输入与量纲

W=m*g，g=9.80665 m/s²。翼载 W/S 单位 N/m²，质量翼载 kg/m² 必须除 g。大气密度由 atmosphere 按所声明高度获取，速度是真空速；CLmax 与阻力极曲线是输入假设，不能由翼型代码证明。

一次 aircraft_sizing(action="constraints", arguments={...}) 返回多个 W/S 样点和主导约束；仅需手算时把公式合并为一个 calculate 多行赋值。不要每行发一个工具调用。

## 约束公式与可行域

失速上限 W/S <= rho*Vs²*CLmax/2。平飞 T/W=q*CD0/(W/S)+k*(W/S)/q，k=1/(pi*e*AR)；稳态盘旋诱导项乘 n²。小角度爬升另加 ROC/V。桨推进轴功率 P/W=(T/W)*V/eta_p，与电输入功率再差系统效率。

工具分别输出推力与功率的主导约束。可用推力/功率必须适用于每个高度和速度，不能拿海平面装机铭牌直接比较。CL 超过 CLmax 的样点不可行。近似起飞只算平均加速度地面滑跑，输入升力、摩擦、起飞速度比和平均速度比；没有越障、风或认证余度。

## 电动、螺旋桨燃油与喷气

aircraft_sizing(action="estimate", arguments={...}) 的三个明确方法：electric_energy 按电输入功率和可用电池能量；propeller_bsfc 的 BSFC 为 kg/kWh 轴能量；jet_tsfc 的 TSFC 为 kg/(N*s)，按固定 L/D 的指数燃油消耗。范围与持续时间同时给出时按较长任务段，须说明只用单航段等速无风方法。

空重质量/分数由用户给出，含机体、安装推进、已有系统，额外系统单独列；储能与载荷另计。reserve_fraction 明确计入能源。机型类别仅作记录，不自动选择经验空重分数或 SFC。既有 sizing_estimate 保留原窄方法兼容，新任务优先通用工具。

## 判读

账本总质量超过 MTOW 是该组假设不闭合，不是任务必然不可能。若 MTOW、CLmax、储能参数缺失，先给参数化界限或问决定性问题。避免用未经来源支持的“合理区间”判运输机、飞翼或长航时机不合格。报告假设、翼面积/展弦比、功率、能源质量、余量和未覆盖任务段。

## 多航段任务与显式先验

aircraft_sizing(action="mission", arguments={...}) 按 SI 积分 wing、hover 和 prescribed 三种航段并迭代 MTOW。常规、飞翼、鸭式、BWB、旋翼/eVTOL 仅是上下文标签，不会选择隐藏参数。推进模型需给出效率、额定功率/推力、密度指数/Mach衰减、BSFC 或 TSFC 及来源。燃油质量随航段衰减；电池质量保留到结束；储备作为额外能量/燃油比例。过渡段须显式轴功率；不可将悬停或匀速巡航公式冒充过渡动力学。

空重可选显式 kg、fraction，或有精确出处的 A*W0^C 回归，三者互斥。回归需说明来源版本/页码、kg/lbm、空重定义、标定质量范围、不确定度和修正因子；超范围拒绝外推。文献空重若包含不应包含的电池/载荷，不能直接套入当前账本。aircraft_sizing(action="priors", arguments={...}) 返回可选方法契约，不提供未经核验的文献表格数值。

航段 aero_evidence 可绑定项目中的 native_analysis_json：要求同快照、同物理 Sref/TAS/Mach/密度，所有极曲线样点收敛。vspaero_total 直接消费总 CD；若采用 parasite_plus_wake_induced_plus_wave，只把原生 CDiw 尾迹诱导阻力与 ParasiteDrag、WaveDrag 相加，不能再加入 VSPAERO 总 CD。寄生阻力输出必须显式 SI 标签；WaveDrag Sref 与原生模型配置一致且 Mach≥1.2。该线性超声速面积律近似不解决跨声速激波阻力上升，跨声速需有来源的总极曲线/高保真数据。不同高度或速度拆分航段并重新求解；禁止 CL 范围外插。

## 多工况与旋翼筛选

constraints 的 conditions 显式给各高度、weight_fraction 与工况，翼载网格统一为初始重量 W0/S；返回 T/W0、P/W0，不混用分段重量归一化。可用功率/推力不默认随密度衰减，要给明确安装性能。

rotor 输入桨盘面积、旋翼数量、figure_of_merit、装机与每旋翼功率；OEI 按失去旋翼后的活动面积和可用功率重新计算。transition 显式给机翼升力分担与速度，结果仅为准定常功率筛选，不证明过渡可控性、失效配平或认证安全。
