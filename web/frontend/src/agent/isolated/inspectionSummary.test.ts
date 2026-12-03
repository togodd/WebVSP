import { describe, expect, it } from 'vitest'
import { boundGeometrySummary, inspectGeometrySummary } from './inspectionSummary'
import type { ModelQueries } from './model'
import type { DesignParameter } from './types'

function fixture(type: string, groups: Record<string, Record<string, number>>, shape = 2) {
  const rows = Object.entries(groups).flatMap(([group, fields]) => Object.entries(fields).map(([name, value]) =>
    ({ id: `${group}/${name}`, name, group, groupName: group, value, active: true, type: 0, lower: -1e9, upper: 1e9 }) as DesignParameter))
  const model = {
    parameterIds: async () => rows.map(r=>r.id), getParms: async () => rows,
    getSurfaces: async () => [{ id: 'surface', xsecs: ['section'] }],
    geometryTree: async () => ({ geoms: [{ id: 'child', parent: 'g' }] }),
    containerParms: async () => [{ ...rows[0], name: 'NumAcross', value: 2 }],
    call: async (op: string) => {
      if (op==='liveSubSurfs') return []
      if (op==='liveNumMainSurfs') return 1
      if (op==='liveGeomBBoxMin') return [0,-1,-1]
      if (op==='liveGeomBBoxMax') return [2,1,1]
      if (op==='liveXSecShape') return shape
      if (op==='liveXSecWidth') return 2
      if (op==='liveXSecHeight') return 1
      throw new Error(op)
    },
    api: async (name: string) => {
      if (name==='GetUpperCSTCoefs') return [.1,.15,.1]
      if (name==='GetLowerCSTCoefs') return [-.1,-.15,-.1]
      if (name==='GetAllBogies') return ['bogie']
      if (/^GetEngine.*XSecID$/.test(name)) return 'section'
      throw new Error(name)
    },
  } as unknown as ModelQueries
  return inspectGeometrySummary(model, { id: 'g', type }, rows)
}

describe('native extended geometry summaries', () => {
  it('reports BOR native areas and sigma_geom, only in flowthrough mode', async () => {
    const fields={Diameter:2,Angle:0,Mode:0,A0:4,Amin:2,Ae:3,AminW:.3}
    const {summary}=await fixture('BodyOfRevolution',{Design:fields})
    expect(summary.dimensions).toMatchObject({...fields,sigma_geom:1.5})
    expect(summary.scope).toContain('not duct momentum')
    expect((await fixture('BodyOfRevolution',{Design:{...fields,Mode:1}})).summary.dimensions).not.toHaveProperty('sigma_geom')
  })
  it('reads HINGE axis, deflection, translation and native children', async () => {
    const {summary}=await fixture('Hinge',{Hinge:{PrimaryDir:1,JointRotate:90,JointTranslate:.2}})
    expect(summary.joint).toEqual({axis:1,angle_deg:90,translation:.2,children:['child']})
  })
  it('keeps STACK station geometry and EngineModel separate from area estimates', async () => {
    const {summary}=await fixture('Stack',{Design:{OrderPolicy:1},EngineModel:{GeomIOType:2,OutletFaceIndex:2},XSec:{XDelta:1,YDelta:0,ZDelta:0}})
    expect(summary.sections?.[0]).toMatchObject({id:'section',shape:2,width:2,height:1,parameters:{XDelta:1}})
    expect(summary.engine_faces?.OutletFace).toBe('section')
    expect(summary.engine_model?.OutletFaceIndex).toBe(2)
    expect(summary.dimensions).not.toHaveProperty('Amin')
    expect(summary.scope).toContain('PlanarSlice')
  })
  it('reads CONFORMAL inset and trim with native bounds', async () => {
    const {summary}=await fixture('Conformal',{Design:{Offset:-.03,UTrimMin:.2,UTrimMax:.8,UTrimFlag:1}})
    expect(summary.dimensions).toMatchObject({Offset:-.03,UTrimMin:.2,UTrimMax:.8})
    expect(summary.bounds?.[0].max).toEqual([2,1,1])
  })
  it('reads procedural COBRA without requesting nonexistent cross-sections', async () => {
    const {summary}=await fixture('Cobra',{Design:{XradN:1.4,XlenA:2,YradN:.6,ZradNL:.4}})
    expect(summary.dimensions.XradN).toBe(1.4)
    expect(summary.scope).toContain('no editable XSecSurf')
    expect(summary.sections).toBeUndefined()
  })
  it('reads GEAR bogie containers rather than treating them as geometry parameters', async () => {
    const {summary}=await fixture('Gear',{Gear:{GearConfigMode:0}})
    expect(summary.dimensions.bogie_count).toBe(1)
    expect(summary.bogies?.[0]).toEqual({id:'bogie',parameters:{NumAcross:2}})
  })
  it('reads CST coefficients and BlendWingSect driver modes on one WING', async () => {
    const {summary}=await fixture('Wing',{WingGeom:{TotalProjectedSpan:4,TotalArea:2},XSec_1:{InLEMode:1,OutLEMode:1,InTEMode:1,OutTEMode:1},XSecCurve:{ThickChord:.03}},13)
    expect(summary.airfoils?.[0].cst_coefficients).toEqual({upper:[.1,.15,.1],lower:[-.1,-.15,-.1]})
    expect(summary.drivers?.XSec_1).toMatchObject({InLEMode:1,OutLEMode:1,InTEMode:1,OutTEMode:1})
  })
  it('bounds large station summaries and marks the omitted coverage', async () => {
    const {summary}=await fixture('Stack',{EngineModel:{GeomIOType:0}})
    summary.sections=Array.from({length:32},(_,i)=>({...summary.sections![0],id:'station-'+i}))
    const bounded=boundGeometrySummary(summary)
    expect(bounded.truncated).toBe(true)
    expect(JSON.stringify(bounded).length).toBeLessThan(1800)
  })
})
