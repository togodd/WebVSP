// Closure-free independent oracle: reopen actual saved bytes using native operations.
export async function nativeReopen(b64) {
  const { default: load } = await import('/wasm/vsp.js')
  const vsp = await load({ print: () => {}, printErr: () => {} })
  const pending = new Map()
  let id = 0, ready = false
  const timer = setInterval(() => {
    for (const m of JSON.parse(vsp.take()).out ?? []) {
      if (m.type === 'engine_ready') ready = true
      if (m.t === 'result' && pending.has(m.id)) {
        const p = pending.get(m.id); pending.delete(m.id); clearTimeout(p.timer)
        m.ok ? p.resolve(m.value) : p.reject(Error(m.error))
      }
    }
  }, 8)
  const call = (op, a = '', b = '', n = 0) => new Promise((resolve, reject) => {
    const i = ++id
    const timeout = setTimeout(() => { pending.delete(i); reject(Error(`Native reopen ${op} timeout`)) }, 30000)
    pending.set(i, { resolve, reject, timer: timeout }); vsp.call(i, op, a, b, n)
  })
  try {
    const deadline = Date.now() + 15000
    while (!ready && Date.now() < deadline) await new Promise(r => setTimeout(r, 20))
    if (!ready) throw Error('Reopen engine timeout')
    vsp.FS.mkdirTree('/work')
    vsp.FS.writeFile('/work/reopen.vsp3', Uint8Array.from(atob(b64), c => c.charCodeAt(0)))
    await call('readFile', '/work/reopen.vsp3')
    const model = await call('model'), geometry = []
    for (const g of model.geoms) {
      const parameters = [], airfoils = []
      for (const p of await call('geomParmIDs', g.id)) {
        const v = await call('liveParmInfo', p)
        if (['TotalSpan','TotalArea','TotalChord','Length','Sym_Planar_Flag','Sweep','Sweep_Location','Twist','X_Rel_Rotation','Y_Rel_Rotation','Z_Rel_Rotation'].includes(v.name)) parameters.push(v)
      }
      if (g.type.toLowerCase() === 'wing') {
        const surfaces = await call('geomXSecs', g.id)
        for (const [surface_index, surface] of surfaces.entries()) for (const [section_index, section] of surface.xsecs.entries()) {
          const values = {}
          for (const p of await call('xsecParmIDs', section)) {
            const v = await call('liveParmInfo', p)
            if (['Camber','CamberLoc','ThickChord'].includes(v.name)) values[v.name] = v.value
          }
          airfoils.push({ surface_index, section_index, shape: await call('liveXSecShape', section), ...values })
        }
      }
      geometry.push({ ...g, parameters, airfoils })
    }
    const settings = {}
    const containers = await call('liveApi','FindContainersWithName','Vs\x1fVSPAEROSettings')
    if (containers.length===1) for (const id of await call('liveApi','FindContainerParmIDs',`Vs\x1f${containers[0]}`)) {
      const p=await call('liveParmInfo',id)
      if(['Sref','bref','cref','Xcg','Ycg','Zcg','RefFlag','Vinf','Rho','MachStart','BetaStart'].includes(p.name)) settings[p.name]=p.value
    }
    return { vspaero_settings: settings, geometry_count: geometry.length, geometries: geometry, oracle_version: 'native-reopen-with-airfoils-v2' }
  } finally {
    clearInterval(timer)
    for (const p of pending.values()) clearTimeout(p.timer)
  }
}
