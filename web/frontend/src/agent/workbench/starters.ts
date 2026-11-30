export type WorkbenchStarter = {
  id: string
  label: string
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
  const concept = {
    id: 'concept',
    label: l('从需求生成概念机', 'Design from requirements'),
    prompt: l(
      '帮我从任务需求设计概念机，先检查重量、航程、速度和布局约束。',
      'Help design an aircraft from mission requirements; first check mass, range, speed and layout constraints.',
    ),
  }
  const diagnose = {
    id: 'diagnose',
    label: l('诊断当前模型', 'Diagnose current model'),
    prompt: l(
      '检查当前 OpenVSP 模型，诊断重心、静稳定和配平；先核对模型单位与参考量。',
      'Inspect the current OpenVSP model and diagnose CG, static stability and trim. Verify units and references first.',
    ),
  }
  const optimize = selected ? {
    id: 'optimize-selected',
    label: l(`优化选中部件 · ${selected.name}`, `Optimize selection · ${selected.name}`),
    prompt: l(
      `分析当前选中的 ${selected.name}（${selected.type}，ID ${selected.id}）并给出有约束的优化建议；先读取实际尺寸与参考量，不要未经确认改实时模型。`,
      `Analyze the selected ${selected.name} (${selected.type}, ID ${selected.id}) and propose a constrained optimization. Read actual dimensions and references first; do not modify the live model without confirmation.`,
    ),
  } : undefined
  const aerodynamic = {
    id: 'aero',
    label: l('气动与阻力分解', 'Aerodynamics and drag'),
    prompt: l(
      '为当前模型计算气动极曲线和阻力分解，说明工况、参考量和适用边界。',
      'Compute a polar and drag breakdown for this model; state conditions, references and limits.',
    ),
  }
  const study = {
    id: 'study',
    label: l('参数约束优化', 'Constrained optimization'),
    prompt: l(
      '帮我优化当前构型，先确认目标、可变参数、约束和求解预算。',
      'Optimize this design; first establish objective, variables, constraints and solve budget.',
    ),
  }
  const exportCad = {
    id: 'export',
    label: l('翼型与 CAD 导出', 'Airfoil and CAD export'),
    prompt: l(
      '帮我替换翼型并导出 CAD，先确认翼型来源、目标部件和导出格式。',
      'Replace an airfoil and export CAD; confirm the profile source, target component and format.',
    ),
  }
  if (geometryCount <= 0) return [concept, diagnose, aerodynamic, study, exportCad]
  return [...(optimize ? [optimize] : []), diagnose, aerodynamic, study, exportCad]
}
