// Independent browser-side oracle: uses deployed OpenVSP WASM directly, not Agent3 tools/UI.
// Loaded only as a serialized function by the disposable fixture preflight driver.
export async function nativeOracle({ data, variant, solve, baselineName, fixture }) {
  const base = '/work/fixture'
  if (baselineName && !/^[a-z0-9][a-z0-9-]+\.vsp3$/.test(baselineName)) throw Error('Unexpected fixture file name')
  const inputPath = baselineName ? `/work/${baselineName}` : `${base}.vsp3`
  const decoder = new TextDecoder()
  const packet = (...values) => `${values.length};${values.map(value => {
    const text = String(value)
    return `${new TextEncoder().encode(text).length}:${text}`
  }).join('')}`
  const input = Uint8Array.from(atob(data ?? ''), ch => ch.charCodeAt(0))
  const { default: wasm } = await import('/wasm/vsp.js')
  const vsp = await wasm({ print: () => {}, printErr: () => {} })
  const { FS } = vsp
  const pending = new Map()
  let next = 1, ready = false, solver, active, failure
  const ops = []
  function drain() {
    try {
      const message = JSON.parse(vsp.take())
      for (const proc of (message.proc ?? [])) {
        if (proc.t !== 'spawn' || solver || !proc.cmd?.endsWith('vspaero')) throw Error('Unexpected process from fixture oracle')
        const files = FS.readdir('/work').filter(name => !['.', '..', 'fixture.vsp3'].includes(name))
          .map(name => ({ path: `/work/${name}`, data: FS.readFile(`/work/${name}`) }))
        solver = { setup: FS.readFile(`${base}.vspaero`, { encoding: 'utf8' }), exitCode: null, tail: '' }
        active = new Worker('/program.worker.js', { type: 'module' })
        active.onerror = event => { failure = Error(event.message || 'Program worker error') }
        active.onmessage = ({ data: message }) => {
          if (message.type === 'out') {
            solver.tail = (solver.tail + message.text).slice(-4000)
            vsp.processOutput(proc.id, message.text)
          } else if (message.type === 'exit') {
            solver.exitCode = message.code
            for (const { path, data } of message.files) {
              if (['.history', '.polar', '.lod'].some(suffix => path === base + suffix)) FS.writeFile(path, data)
            }
            vsp.processExit(proc.id, message.code)
          }
        }
        active.postMessage({ cmd: 'vspaero', args: proc.args, cwd: '/work', dirs: ['/work'], files })
      }
      for (const item of (message.out ?? [])) {
        if (item.type === 'engine_ready') ready = true
        if (item.t !== 'result' || !pending.has(item.id)) continue
        const waiter = pending.get(item.id)
        pending.delete(item.id)
        if (item.ok) waiter.resolve(item.value)
        else waiter.reject(Error(`${waiter.op}: ${item.error ?? 'native operation failed'}`))
      }
    } catch (error) { failure = error }
    for (const waiter of pending.values()) if (failure || performance.now() > waiter.deadline) {
      pending.delete(waiter.id)
      waiter.reject(failure ?? Error(`${waiter.op} timed out`))
    }
  }
  const timer = setInterval(drain, 10)
  function op(op, a = '', b = '', value = 0, timeout = 20000) {
    if (failure) throw failure
    ops.push(op)
    return new Promise((resolve, reject) => {
      const id = next++
      pending.set(id, { id, op, resolve, reject, deadline: performance.now() + timeout })
      vsp.call(id, op, a, b, value)
    })
  }
  const api = (name, shape, ...args) => op('liveApi', name, `${shape}\x1f${packet(...args)}`)
  const hash = async bytes => [...new Uint8Array(await crypto.subtle.digest('SHA-256', bytes))].map(x => x.toString(16).padStart(2, '0')).join('')
  const poseNames = ['X_Rel_Location', 'Y_Rel_Location', 'Z_Rel_Location', 'X_Location', 'Y_Location', 'Z_Location',
    'X_Rel_Rotation', 'Y_Rel_Rotation', 'Z_Rel_Rotation', 'Trans_Attach_Flag', 'Rots_Attach_Flag', 'Abs_Or_Relitive_flag']
  const dimNames = ['TotalProjectedSpan', 'TotalSpan', 'TotalArea', 'TotalChord']
  const pinned = new Map()
  async function parameter(id, group, name, refresh = false) {
    if (refresh || !pinned.has(id)) pinned.set(id, (async () => {
      const ids = await op('geomParmIDs', id)
      return Promise.all(ids.map(pid => op('liveParmInfo', pid)))
    })())
    const parms = await pinned.get(id)
    return parms.find(parm => parm.name === name && (parm.groupName === group || parm.group === group)) ?? null
  }
  async function geoSnapshot() {
    const tree = await op('model')
    const geoms = tree.geoms
    const byId = new Map(geoms.map(row => [row.id, row]))
    const matches = geoms.filter(row => row.name === 'Wing' && row.type.toLowerCase() === 'wing')
    if (matches.length !== 1) throw Error('Fixture must have exactly one named main wing')
    const wing = matches[0]
    const parts = await Promise.all(geoms.map(async row => {
      const path = [row.name]
      let parent = byId.get(row.parent)
      while (parent) {
        path.unshift(parent.name)
        parent = byId.get(parent.parent)
        if (path.length > geoms.length) throw Error('Cyclic fixture geometry tree')
      }
      const pose = Object.fromEntries(await Promise.all(poseNames.map(async name => [name,
        (await parameter(row.id, name.includes('Attach') ? 'Attach' : 'XForm', name))?.value ?? null])))
      const origin = await op('origin', row.id)
      const count = await op('liveNumMainSurfs', row.id)
      const samples = count ? await Promise.all([[0, .25], [.37, .23], [.74, .65]].map(([u, w]) =>
        op('liveCompPnt01', row.id, `0,${w}`, u))) : []
      return { path, type: row.type, origin, samples, pose }
    }))
    parts.sort((a, b) => JSON.stringify(a.path).localeCompare(JSON.stringify(b.path)))
    const dims = Object.fromEntries(await Promise.all(dimNames.map(async name => [name, await parameter(wing.id, 'WingGeom', name)])))
    return { parts, wing, dims }
  }
  try {
    const started = performance.now()
    while (!ready && !failure && performance.now() - started < 15000) await new Promise(resolve => setTimeout(resolve, 25))
    if (!ready) throw failure ?? Error('OpenVSP engine not ready')
    FS.mkdirTree('/work')
    FS.chdir('/work')
    if (!fixture) {
      FS.writeFile(inputPath, input)
      await op('readFile', inputPath)
    }
    async function readSnapshot(path) {
      await op('snapshot', path)
      return FS.readFile(path)
    }
    function encode(bytes) {
      let text = ''
      for (const byte of bytes) text += String.fromCharCode(byte)
      return btoa(text)
    }
    if (fixture === 'aft-cg' || fixture === 'ambiguous') {
      await op('addGeom', 'WING')
      const wing = (await op('model')).geoms[0]
      await op('liveSetGeomName',wing.id,'Wing')
      if (fixture === 'ambiguous') {
        const second=await op('addGeom','WING')
        await op('liveSetGeomName',second.id,'Wing')
        const bytes=await readSnapshot('/work/ambiguous.vsp3')
        return {data:encode(bytes),sha256:await hash(bytes),snapshot:await op('model')}
      }
      for (const [name,value] of Object.entries({TotalSpan:3,TotalArea:1.5}))
        await op('liveParmSet',wing.id,`WingGeom\x1f${name}`,value)
      const [settings] = await api('FindContainersWithName','Vs','VSPAEROSettings')
      for (const [name,value] of Object.entries({Xcg:2,Sref:1.5,bref:3,cref:.5,RefFlag:0,MachStart:.073,Vinf:25,Rho:1.225,WakeNumIter:5}))
        await op('liveParmSet',settings,`VSPAERO\x1f${name}`,value)
      const bytes=await readSnapshot('/work/aft-cg.vsp3')
      return {data:encode(bytes),sha256:await hash(bytes),snapshot:await geoSnapshot()}
    }
    if (!variant && !solve) {
      const response = { snapshot: await geoSnapshot(), source_sha256: await hash(input) }
      if (baselineName) {
        const frozen = await readSnapshot('/tmp/webvsp-analysis.vsp3')
        response.frozen = { bytes_b64: encode(frozen), sha: await hash(frozen) }
      }
      return response
    }
    const flow = { MachStart: .15, BetaStart: 0, ReCref: 1_000_000, Sref: 543, bref: 72, cref: 6.3,
      Xcg: 0, Ycg: 0, Zcg: 0, WakeNumIter: 5, RefFlag: 0 }
    if (variant) {
      const { wing, dims } = await geoSnapshot()
      const setValue = (id, parm, value) => op('geomSetParm', id, parm.id, value)
      if (variant.startsWith('z')) {
        const z = await parameter(wing.id, 'XForm', 'Z_Rel_Location')
        await setValue(wing.id, z, z.value + Number(variant.slice(1)) / 10)
      } else {
        if (variant === 'span8') {
          await setValue(wing.id, dims.TotalProjectedSpan, dims.TotalProjectedSpan.value * 1.08)
          const area = await parameter(wing.id, 'WingGeom', 'TotalArea', true)
          const chord = await parameter(wing.id, 'WingGeom', 'TotalChord')
          await setValue(wing.id, chord, chord.value * dims.TotalArea.value / area.value)
        }
        const tree = await op('model')
        await op('liveSetSetName', '', 'Audit wing only', 3)
        for (const row of tree.geoms) await op('liveSetSetFlag', row.id, row.id === wing.id ? '1' : '0', 3)
        const [container] = await api('FindContainersWithName', 'Vs', 'VSPAEROSettings')
        for (const [key, value] of Object.entries({ ...flow, GeomSet: -1, ThinGeomSet: 3, CpSliceFlag: 0 })) {
          await op('liveParmSet', container, `VSPAERO\x1f${key}`, value)
        }
      }
      await op('liveUpdate')
      const bytes = await readSnapshot('/work/variant.vsp3')
      return { data: encode(bytes), sha256: await hash(bytes) }
    }
    const mesh = 'VSPAEROComputeGeometry', sweep = 'VSPAEROSweep'
    const bind = async (analysis, values) => {
      await op('liveAnalysisDefaults', analysis)
      for (const [key, value] of Object.entries(values)) {
        const type = await op('liveAnalysisInputType', analysis, key)
        if (![1, 2].includes(type)) throw Error(`Unsupported analysis input: ${key}`)
        const suffix = type === 1 ? 'Int' : 'Double'
        await op(`liveAnalysisSet${suffix}`, analysis, packet(key, value))
        const [read] = await op(`liveAnalysisGet${suffix}`, analysis, key)
        if (read !== value) throw Error(`Native analysis setting rejected: ${key}`)
      }
    }
    const sets = { UseModeFlag: 0, GeomSet: -1, ThinGeomSet: 3 }
    await op('setVspFileName', `${base}.vsp3`)
    await bind(mesh, sets)
    await op('liveAnalysisRun', mesh, '', 0, 60000)
    const meshBytes = FS.readFile(`${base}.vspgeom`)
    await bind(sweep, { ...sets, ...flow, NCPU: 1, AlphaStart: -2, AlphaEnd: 2, AlphaNpts: 3, BetaEnd: 0, BetaNpts: 1,
      MachEnd: .15, MachNpts: 1, ReCrefEnd: 1_000_000, ReCrefNpts: 1, StopBeforeRun: 0 })
    const root = await op('liveAnalysisRun', sweep, '', 0, 150000)
    if (!root || solver?.exitCode !== 0) throw Error(`No completed run, exit=${solver?.exitCode}; ${solver?.tail ?? ''}`)
    const children = (await op('liveResultValues', root, 'ResultsVec')).value
    const result = []
    for (const id of children) if (await op('liveResultName', id) === 'VSPAERO_History') {
      const fields = ['FC_AoA_', 'FC_Beta_', 'FC_Mach_', 'FC_ReCref_', 'CLtot', 'CDtot', 'CMytot', 'L/D', 'log10( MaxResidual )']
      result.push(Object.fromEntries(await Promise.all(fields.map(async key => [key, (await op('liveResultValues', id, key)).value.at(-1)]))))
    }
    result.sort((a, b) => a.FC_AoA_ - b.FC_AoA_)
    if (JSON.stringify(result.map(row => row.FC_AoA_)) !== '[-2,0,2]') throw Error('Wrong native solver case grid')
    const polar = FS.readFile(`${base}.polar`)
    const history = FS.readFile(`${base}.history`)
    return { source_sha256: await hash(input), mesh_sha256: await hash(meshBytes), exit: solver.exitCode,
      setup: solver.setup, cases: result, history_sha256: await hash(history), polar_sha256: await hash(polar), polar: decoder.decode(polar) }
  } catch (error) {
    throw Error(`${error.message}; recent native operations: ${ops.slice(-8).join(', ')}`)
  } finally {
    clearInterval(timer)
    active?.terminate()
  }
}
