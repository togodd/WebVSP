---
name: vsp-modeling-recipes
description: 原生 OpenVSP 常规/飞翼/鸭式/双尾撑/客机布局、部件放置、附着、单垂尾与建模迭代。包括四位翼型、POD/PROP、多段站位；不推断性能或原生长度单位。
version: 2.0.0
allowed-tools: []
---

# 原生参数化建模配方

## 构型先于参数

常规机先机身、主翼、水平尾翼、单垂尾；飞翼不额外创建平尾，后掠、洗出、CG和配平须分别验证；鸭式前翼位于主翼前方，失速顺序不能从几何推断；双尾撑按父子关系放置尾撑和尾翼。运输机 WING/FUSELAGE/POD/PROP 的名称、位置和附着必须读回，不能将某 UAV 的比例套到客机。

长度单位由用户或原模型来源声明。OpenVSP 通常 x 向后、z 向上，但局部/世界坐标与旋转后的轴不同。不要把部件 origin 当作前缘或 quarter chord；用几何尺寸、原点和包围盒核验位置，尾臂从主翼到尾翼四分之一弦估计并声明方法。tail_sizing 使用 V_H=S_h*l_h/(S*MAC)、V_V=S_v*l_v/(S*b)，这些系数是设计输入，不是稳定性证据。

## 原生操作模板

```json
[{"kind":"add_geometry","ref":"body","type":"FUSELAGE","name":"Fuselage"},
 {"kind":"set_parameter","target":{"ref":"body"},"parameter":{"name":"Length","group":"Design"},"value":1.8},
 {"kind":"add_geometry","ref":"main","type":"WING","name":"Wing","parent":{"ref":"body"}},
 {"kind":"set_parameter","target":{"ref":"main"},"parameter":{"name":"TotalSpan","group":"WingGeom"},"value":3},
 {"kind":"set_airfoil","target":{"ref":"main"},"section":{"surface_index":0,"section_index":0},"naca4":"2412"}]
```

从 design_new_base 或 design_snapshot 取得的 base_ref 建立候选；只有同一批中已声明 ref 可被后续操作引用。编辑现有候选用 design_component_edit，其 operations 仅接受参数/翼型编辑，新增拓扑仍用候选创建流程。named target 必须大小写不敏感地唯一。

## 放置、附着与垂尾

查 XForm 的 X_Rel_Location、Y_Rel_Location、Z_Rel_Location 和旋转，明确 Abs_Or_Relitive_flag；不要把相对坐标增量当世界增量。单垂尾查 Sym_Planar_Flag（Sym）并取消不需要的 XZ 镜像，再旋转到竖直平面。读实际参数目录，不能凭记忆猜 group。附着件可能跟随父部件一次；修改主翼后先核验 origin/包围盒，不再对已随动的吊舱重复加同一偏移。没有用户要求时不改父子关系或附着模式。

机身默认截面可能在缩放后显得鼓胀：检查 Length、各站位 XLocPercent、Ellipse_Width/Ellipse_Height。先检查可见表面和尺寸，再调整真实截面，不能以模型名称代替外形核验。

## 多段与推进部件

用 design_candidate_inspect 获取 surfaces 与 xsecs，WING 的 station 0 是根翼型，panel i 位于 i-1 到 i。add_section/delete_section/set_section_shape 改拓扑后重新查询站位。PROP/POD 属于允许的原生几何类型；桨叶、旋转方向、盘的气动模型仍须查实际参数和求解配置，创建 PROP 不等于已模拟推力。

四位 NACA 用 set_airfoil；五位和六系 designation 操作未实现，不能拿四位参数冒充。set_section_shape 可选择原生截面类型，具体六系参数须核对当前目录并通过读回证明，不能承诺未提供的统一翼型接口。

## Single-panel wings resolve the station for you

Single-panel WING panel fields can resolve to station 1; the readback entry includes section_resolution and resolved_section. Root airfoil station 0 remains real. Readback differs when a driver recomputes a requested field: use the effective value, inspect the selected drivers, then repair the cause. Never retry the same request just to change labels.

## 形状与证据核验

检查最终 TotalArea/TotalSpan、Sweep_Location 与 Sweep、根尖弦和扭转，以及 planform 前后缘和包围盒；有 later drift 时不能声称请求值生效。后掠25°只有参考点为前缘时才是前缘后掠。多部件用 geometry_ids 批量 inspect 一次，不为每个标量重复读树。

geometry_comp_mass 是隔离原生 CompGeom/MassProps：湿面积不是翼平面面积；质量仅在显式 kg/m³ 有效实心密度下积分，不能替代机体设备/燃油/载荷账本。每次交付对应同一 candidate_ref 和快照哈希。

## 迭代与变体

用最新候选做 design_component_edit，返回新 candidate_ref 和 derived_from。DUPLICATE_CANDIDATE 表示已有相同版本，NO_DESIGN_CHANGE 表示没有变化；复用证据或报告阻塞，不能改标签重做同一工作。用户要求独立改型时分别从同一原始 base_ref 派生，历史文件不覆盖。

## 原生能力审计

已支持允许的 WING/FUSELAGE/POD/STACK/PROP/ELLIPSOID 与站位参数操作；四位 NACA 有专用读回，五位和六系 designation 仍不支持。Sym_Planar_Flag、推进部件姿态和附着是原生参数能力，必须通过实际目录和 readback 验证；没有原生证据时把该步骤列为未完成。几何创建不保证气动可用或任务达标。
