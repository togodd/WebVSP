import { nativeReopen } from './agent-concept-native-reopen.mjs'

// The provider evaluation and the provider-free replay use identical E8 geometry.
export function conventionalFixture({ fin = false, twist = 0, wakeIterations = 8 } = {}) {
  return `
import json
w=vk.add_wing('Wing',4,2.2,taper=.5,sweep_le_deg=15,twist_tip_deg=${twist})
t=vk.add_wing('Tail',1.5,.4,x=2,airfoil='0012')
b=vk.add_fuselage('Body',3,.25,.3)
vk.add_control_surface(t['geom_id'],'Elevator',.2,.8,.25,mode='pitch')
lifting=[w,t]
${fin ? `
v=vk.add_wing('Fin',.65,.22,taper=.65,sweep_le_deg=20,x=2.1,z=.14,airfoil='0012',sym='none',rotate_x=90)
vk.add_control_surface(v['geom_id'],'Rudder',.2,.8,.28,mode='yaw')
lifting.append(v)
for g,m in [(w,5),(t,1),(v,1),(b,5)]: vk.set_mass_props(g['geom_id'],mass_kg=m)
` : ''}
vsp.SetSetName(3,'Lifting surfaces')
for g in lifting: vsp.SetSetFlag(g['geom_id'],3,True)
vk.configure_vspaero(mode='vlm',ThinGeomSet=3,Sref=2.2,bref=4,cref=.6,RefFlag=0,MachStart=.1,ReCref=1e6,Vinf=30,Rho=1.225,Xcg=.45,WakeNumIter=${wakeIterations})
print(json.dumps({'twist':vsp.FindParm(w['geom_id'],'Twist','XSec_1')}))
`
}


// E5-style tailless wing with a real elevon pitch/roll mix.
export function taillessFixture() {
  return `
import json
w=vk.add_wing('Wing',4,2.2,taper=.4,sweep_le_deg=25,twist_tip_deg=-2,airfoil='0012',sym='xz')
vk.add_control_surface(w['geom_id'],'Elevon',.15,.85,.25,mode='elevon')
vk.set_mass_props(w['geom_id'],mass_kg=10,cg=(.3,0,0))
vsp.SetSetName(3,'Lifting surfaces')
vsp.SetSetFlag(w['geom_id'],3,True)
vk.configure_vspaero(mode='vlm',ThinGeomSet=3,Sref=2.2,bref=4,cref=.6,RefFlag=0,Xcg=.3,MachStart=.1,ReCref=1e6,Vinf=30,Rho=1.225,WakeNumIter=8)
print(json.dumps({'wing':w['geom_id']}))
`
}

export async function reopenModel(context, origin, b64, { bounds = false } = {}) {
  const tab = await context.newPage()
  try {
    await tab.route('**/__reopen__', r=>r.fulfill({body:'<!doctype html>',contentType:'text/html',headers:{
      'Cross-Origin-Opener-Policy':'same-origin','Cross-Origin-Embedder-Policy':'require-corp'}}))
    await tab.goto(origin+'/__reopen__')
    return await tab.evaluate(nativeReopen, { b64, bounds })
  } finally {
    await tab.close()
  }
}
