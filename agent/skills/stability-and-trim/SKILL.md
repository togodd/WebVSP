---
name: stability-and-trim
description: 从同快照收敛扫描或明确气动导数估算纵向静裕度、中性点与线性零力矩根；核对参考CG、弦长、坐标轴和单位，区别稳定与可控配平。
version: 2.0.0
allowed-tools: []
---

# 纵向静稳定与配平

## 选择证据

stability_trim 消费 completed、参考量核验、全点收敛且物理筛查通过的孤立 run_id；也可使用用户给定 CLalpha、Cmalpha、CL0、Cm0 与 derivative_source。两种来源不能混用。run_id 分支使用 length_unit=native、x_axis=aft_positive；模型长度没有元数据证明时不要转成米。

力矩 Cm 必须是关于指定 CG/reference_chord 的正抬头系数。Xcg/Ycg/Zcg 是求解参考点，不是原生质量计算重心。参考点改变后重新求解或采用明确的力矩转换，不用旧 Cmalpha 证明新CG的稳定性。

## 线性关系

在同单位 alpha 下拟合 CL=CL0+CLalpha*alpha、Cm=Cm0+Cmalpha*alpha，工具统一输出每弧度导数。对于 CLalpha>0，SM=-Cmalpha/CLalpha；OpenVSP x向后时 x_np=x_cg+SM*c。x向前的用户导数采用相反坐标增量。Cmalpha<0 表示该线性定常模型纵向静稳定，不代表动态稳定。

Cm=0 的线性根 alpha=-Cm0/Cmalpha；只有落在采样范围内才不属于外推。巡航 CL 必须由 W/(qS) 得到，再检查该 CL 对应力矩和控制面能力。零力矩根不证明有足够升力、控制余量或可控配平。

## 失稳与迭代

若 Cmalpha>=0，先核对符号、坐标、参考量和收敛；再评估前移 CG 假设、尾翼面积/尾臂、布局或控制策略。无尾/鸭式不要机械增加常规平尾。改进后保持流动与归一化参考量一致公平比较；改变参考CG的试验必须明确这是不同力矩参考假设。

## 限制与交付

报告样点/范围、拟合优度、CLalpha/Cmalpha、CG/chord单位、SM、中性点、零力矩根与外推标记。横航向、动力学、推进/滑流、柔性、控制面效率与铰链力矩未覆盖。原生 MassProps 也只有在完整可信质量分布下才说明实际CG；有效实心密度示范不是装备完备飞机。
