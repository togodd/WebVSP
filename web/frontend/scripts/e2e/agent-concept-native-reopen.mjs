// Closure-free independent oracle: reopen actual saved bytes using native operations.
export async function nativeReopen(input) {
  const { b64, bounds, include_links, pose_requests = {} } = typeof input === 'string' ? { b64: input } : input
  const { default: load } = await import('/wasm/vsp.js')
  const vsp = await load({ print: () => {}, printErr: () => {} })
  const pending = new Map()
  let id = 0, ready = false
  const timer = setInterval(() => {
    for (const m of JSON.parse(vsp.take()).out ?? []) {
      if (m.type === 'engine_ready') ready = true
      if (m.t === 'result' && pending.has(m.id)) {
        const p = pending.get(m.id); pending.delete(m.id); clearTimeout(p.timer)
        if (m.ok) p.resolve(m.value)
        else p.reject(Error(`${p.op}: ${m.error}`))
      }
    }
  }, 8)
  const call = (op, a = '', b = '', n = 0) => new Promise((resolve, reject) => {
    const i = ++id
    const timeout = setTimeout(() => { pending.delete(i); reject(Error(`Native reopen ${op} timeout`)) }, 30000)
    pending.set(i, { resolve, reject, timer: timeout, op: `${op} ${a}` }); vsp.call(i, op, a, b, n)
  })
  // Keep the same native reads, but bound the queue and amortize the polling
  // interval across a batch instead of paying it for every parameter.
  const readParameters = async ids => {
    const rows = []
    for (let start = 0; start < ids.length; start += 64)
      rows.push(...await Promise.all(ids.slice(start, start + 64).map(id => call('liveParmInfo', id))))
    return rows
  }
  const api = (name, shape, ...args) => call('liveApi', name,
    `${shape}\x1f${args.length};${args.map(value => `${new TextEncoder().encode(String(value)).length}:${value}`).join('')}`)
  try {
    const deadline = Date.now() + 15000
    while (!ready && Date.now() < deadline) await new Promise(r => setTimeout(r, 20))
    if (!ready) throw Error('Reopen engine timeout')
    vsp.FS.mkdirTree('/work')
    vsp.FS.writeFile('/work/reopen.vsp3', Uint8Array.from(atob(b64), c => c.charCodeAt(0)))
    const opened = await call('readFile', '/work/reopen.vsp3')
    if (!opened.ok) throw Error('Independent native reopen failed')
    const model = await call('model'), geometry = []
    for (const g of model.geoms) {
      const parameters = [], airfoils = [], subsurfaces = [], xsecs = []
      const native_parameters = await readParameters(await call('geomParmIDs', g.id))
      for (const v of native_parameters) {
        if (['TotalSpan','TotalProjectedSpan','TotalArea','TotalChord','Length','Diameter','NumBlade','Sym_Planar_Flag','Sweep','Sweep_Location','Taper','Twist','X_Rel_Location','Y_Rel_Location','Z_Rel_Location','X_Rel_Rotation','Y_Rel_Rotation','Z_Rel_Rotation'].includes(v.name)) parameters.push(v)
      }
      for (const id of await call('liveSubSurfs', g.id)) {
        subsurfaces.push({ id, type: await call('liveSubSurfType', id), name: await call('liveSubSurfName', id) })
      }
      if (g.type.toLowerCase() === 'wing') {
        const surfaces = await call('geomXSecs', g.id)
        for (const [surface_index, surface] of surfaces.entries()) for (const [section_index, section] of surface.xsecs.entries()) {
          const values = {}
          for (const v of await readParameters(await call('xsecParmIDs', section))) {
            if (['Camber','CamberLoc','ThickChord'].includes(v.name)) values[v.name] = v.value
          }
          const shape = await call('liveXSecShape', section)
          const cst = shape === 13 ? { cst_coefficients: { upper: await api('GetUpperCSTCoefs','L',section), lower: await api('GetLowerCSTCoefs','L',section) } } : {}
          airfoils.push({ surface_index, section_index, shape, ...values, ...cst })
        }
      }
      if (['fuselage', 'stack'].includes(g.type.toLowerCase())) {
        const surfaces = await call('geomXSecs', g.id)
        for (const surface of surfaces) for (const section of surface.xsecs) {
          const values = {}
          for (const p of await readParameters(await call('xsecParmIDs', section))) {
            if (['Width','Height'].includes(p.name)) values[p.name] = p.value
          }
          // OpenVSP exposes the same physical dimensions directly even when the
          // section parameters are named Ellipse_Width / Ellipse_Height.
          const width = await call('liveXSecWidth', section).catch(() => null)
          const height = await call('liveXSecHeight', section).catch(() => null)
          const shape = await call('liveXSecShape', section)
          const edit = shape === 11 ? { edit_curve: { u: await api('GetEditXSecUVec','L',section), points: await call('liveEditXSecCtrl',section,'1') } } : {}
          xsecs.push({ id: section, shape, Width: width, Height: height, ...values, ...edit })
        }
      }
      const mainSurfaces = await call('liveNumMainSurfs', g.id)
      const totalSurfaces = await api('GetTotalNumSurfs', 'I', g.id)
      const bounding_boxes = []
      if (bounds) for (let surface = 0; surface < mainSurfaces; surface++) {
        const [min, max] = await Promise.all([
          call('liveGeomBBoxMin', g.id, '1', surface),
          call('liveGeomBBoxMax', g.id, '1', surface),
        ])
        bounding_boxes.push({ min, max })
      }
      const extended = {}
      if (g.type.toLowerCase() === 'gear') {
        extended.bogies = []
        for (const id of await api('GetAllBogies','Vs',g.id)) extended.bogies.push({ id, parameters: await readParameters(await api('FindContainerParmIDs','Vs',id)) })
      }
      if (g.type.toLowerCase() === 'stack' && native_parameters.some(p=>p.name==='GeomIOType'&&p.value!==0)) {
        extended.engine_faces = Object.fromEntries(await Promise.all(['InletFace','InletLip','OutletFace','OutletLip'].map(async face=>[face,await api('GetEngine'+face+'XSecID','S',g.id)])))
      }
      geometry.push({ ...g, parameters, native_parameters, airfoils, subsurfaces, xsecs, ...extended,
        ...(bounds ? { bounding_boxes } : {}),
        instance_count: mainSurfaces > 0 && totalSurfaces % mainSurfaces === 0 ? totalSurfaces / mainSurfaces : null })
    }
    const settings = {}
    const settingsId = await call('liveVSPAEROSettingsID')
    for (const p of await readParameters(await api('FindContainerParmIDs','Vs',settingsId))) {
      if (p.group === 'VSPAERO' && ['Sref','bref','cref','Xcg','Ycg','Zcg','RefFlag','Vinf','Rho','MachStart',
        'BetaStart','ReCref','GeomSet','ThinGeomSet','WakeNumIter'].includes(p.name)) settings[p.name] = p.value
    }
    const controls = []
    for (const id of await api('GetControlSurfaceGroupIDVec', 'V0')) {
      const parameters = []
      for (const value of await readParameters(await api('FindContainerParmIDs', 'Vs', id))) {
        if (value.name === 'DeflectionAngle' || value.name === 'ActiveFlag' || /^Surf_.*_Gain$/.test(value.name)) parameters.push(value)
      }
      controls.push({ id, name: await api('GetVSPAEROControlGroupNameByID', 'S', id), parameters })
    }
    const actuator_disks=[]
    for(const id of await api('GetActuatorDiskIDVec','V0')) actuator_disks.push({id,geom_id:await api('GetActuatorDiskGeomID','S',id),parameters:await readParameters(await api('FindContainerParmIDs','Vs',id))})
    const sets=[]
    const count=await call('liveNumSets')
    if(!Number.isInteger(count)||count<3||count>1000) throw Error('Invalid native set count')
    for(let i=3;i<count;i++) sets.push({index:i,name:await call('liveSetName','','',i),geometry_ids:(await call('liveGeomSetAtIndex','','',i)).sort()})
    const poses = {}
    for (const [logical, request] of Object.entries(pose_requests)) {
      const joint = geometry.find(g => g.id === request.geom_id)
      if (!joint) throw Error('Missing declared native joint '+logical)
      const angle = joint.native_parameters.find(p => p.name === 'JointRotate' && p.group === 'Hinge')
      if (!angle) throw Error('Missing native joint angle')
      const readbacks = {}
      try {
        for (const [pose, value] of Object.entries(request.poses_deg)) {
          await call('setParm', angle.id, '', value)
          readbacks[pose] = {}
          for (const [child, geom] of Object.entries(request.children)) {
            const parameters = await readParameters(await call('geomParmIDs', geom))
            const val = name => {
              const row = parameters.find(p => p.name === name && p.group === 'XForm')
              if (!row) throw Error('Missing absolute native pose '+name)
              return row.value
            }
            const rotation = ['X','Y','Z'].map(a => val(a+'_Rotation'))
            const ry = rotation[1]*Math.PI/180, rz = rotation[2]*Math.PI/180
            const row = { position_m: ['X','Y','Z'].map(a => val(a+'_Location')), rotation_deg: rotation,
              direction: [Math.cos(ry)*Math.cos(rz), Math.cos(ry)*Math.sin(rz), -Math.sin(ry)] }
            const original = geometry.find(g => g.id === geom)
            const duct = geometry.find(g => g.id === original.parent && g.type.toUpperCase() === 'BODYOFREVOLUTION')
            if (duct && ['PROP','PROPELLER'].includes(original.type.toUpperCase())) {
              const throat = duct.native_parameters.find(p => p.name === 'Amin' && p.group === 'Design').value
              const diameter = parameters.find(p => p.name === 'Diameter' && p.group === 'Design').value
              row.clearance_m = (2*Math.sqrt(throat/Math.PI)-diameter)/2
            }
            readbacks[pose][child] = row
          }
        }
      } finally { await call('setParm', angle.id, '', angle.value) }
      poses[logical] = { geom_id: request.geom_id, axis: request.axis,
        poses_deg: request.poses_deg, children: request.children, readbacks }
    }
    const links = []
    if (include_links) {
      const count = await api('GetNumParmLinks', 'I0')
      for (let index = 0; index < count; ++index) {
        const id = await api('GetParmLinkID', 'N', index)
        links.push({ id, source: await api('GetParmLinkAParm', 'S', id), target: await api('GetParmLinkBParm', 'S', id) })
      }
    }
    return { poses, actuator_disks, named_sets:sets, control_groups: controls, vspaero_settings: settings, geometry_count: geometry.length, geometries: geometry, ...(include_links ? { links } : {}), oracle_version: 'native-reopen-all-parameters-sets-controls-poses-v6' }
  } finally {
    clearInterval(timer)
    for (const p of pending.values()) clearTimeout(p.timer)
  }
}
