export type WorkbenchStarter = {
  id: string
  label: string
  icon: "cube" | "wing" | "trim" | "rotor"
  prompt: string
}

type Localize = (chinese: string, english: string) => string

export function workbenchStarters({
  geometryCount,
  selected,
  l,
}: {
  geometryCount: number
  selected?: { id: string; name: string; type: string }
  l: Localize
}): WorkbenchStarter[] {
  const redesign = geometryCount > 0 && selected ? {
    id: 'optimize-selected',
    icon: 'trim' as const,
    label: l('优化选中部件', 'Optimize selected part'),
    prompt: l(
      `先回读选中的 ${selected.name}（${selected.type}，ID ${selected.id}）和全机参考量，再确认改型目标。在隔离副本上修改此部件，对比质量与气动并保存候选。`,
      `Read back the selected ${selected.name} (${selected.type}, ID ${selected.id}) and aircraft references, then confirm the design goal. Edit the part on an isolated copy, compare mass and aerodynamics, and save the candidate.`,
    ),
  } : {
    id: 'redesign',
    icon: 'cube' as const,
    label: l('模型改型对比', 'Compare redesign'),
    prompt: l(
      '基于已有 .vsp3 做改型。请先确认源文件、目标部件和约束，再对比基线与候选的质量和同工况气动，保存候选。',
      'Revise an existing .vsp3. Confirm the source file, target component and constraints, then compare baseline and candidate mass and aerodynamics at matched conditions and save the candidate.',
    ),
  }
  const concepts = [
    {
      id: 'concept',
    icon: 'wing' as const,
      label: l('固定翼设计', 'Fixed-wing design'),
      prompt: l(
        '设计一架常规固定翼飞机。先确认任务质量、巡航和航程约束，再建立候选并用 VLM 比较气动；报告工况、参考量和残差。',
        'Design a conventional fixed-wing aircraft. Confirm mission mass, cruise and range constraints, then build a candidate and assess aerodynamics with VLM. Report flight conditions, references and residuals.',
      ),
    },
    {
      id: 'tailless',
    icon: 'trim' as const,
      label: l('无尾翼配平', 'Tailless trim'),
      prompt: l(
        '为无尾飞翼设置副翼混控，回读俯仰与滚转增益。确认重心和目标 CL 后，检查六自由度操稳及配平，报告舵偏与残差。',
        'Set up elevon mixing on a tailless wing and read back pitch and roll gains. Confirm CG and target CL, then check six-DOF stability and trim and report deflection and residuals.',
      ),
    },
    {
      id: 'supersonic',
    icon: 'wing' as const,
      label: l('超声速波阻', 'Wave drag'),
      prompt: l(
        '建立薄翼型超声速三角翼，按明确的马赫数检查波阻与截面积分布，并导出投影 SVG 和模型 STL。',
        'Build a thin supersonic delta wing. Check wave drag and the sectional area distribution at a specified Mach number, then export a projection SVG and model STL.',
      ),
    },
    {
      id: 'evtol',
    icon: 'rotor' as const,
      label: l('旋翼悬停功率', 'Hover power'),
      prompt: l(
        '建立多旋翼 eVTOL，回读旋翼数量、盘面方向和机翼净距并导出 BEM。按明确的质量和效率假设，对比全旋翼和单旋翼失效时的悬停气动、轴和电功率。',
        'Build a multirotor eVTOL, verify rotor count, disk orientation and wing clearance, then export BEM geometry. State mass and efficiency assumptions and compare aerodynamic, shaft and electrical hover power with all rotors and with one inoperative.',
      ),
    },
  ]
  return geometryCount > 0 ? [redesign, ...concepts] : [...concepts, redesign]
}
