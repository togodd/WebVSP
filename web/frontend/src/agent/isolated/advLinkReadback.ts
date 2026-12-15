import type { EngineCall } from './engineTypes'
import { createModelQueries, type ModelQueries } from './model'
import type { DesignParameter, DesignParmLink } from './types'
import { finite } from './utils'

const MAX_LINKS = 32
const MAX_PARMS = 64
const MAX_WRITES = 64

export interface ParameterChange {
  parm_id: string
  geom_id: string
  geom_name: string
  group: string
  parm: string
  old: number
  val: number
  unit: string
  source: 'direct' | 'link_cascade' | 'unknown'
  link?: string
}

interface Link {
  name: string
  code: string
  inputs: [string, string][]
  outputs: [string, string][]
}

async function topology(model: ModelQueries) {
  const names = await model.api<string[]>('GetAdvLinkNames', 'V0')
  const links: Link[] = []
  let complete = names.length <= MAX_LINKS
  let variables = 0
  for (const [index, name] of names.slice(0, MAX_LINKS).entries()) {
    try {
      const pairs = async (side: 'Input' | 'Output'): Promise<[string, string][]> => {
        const vars = await model.api<string[]>(`GetAdvLink${side}Names`, 'Vi', index)
        const ids = await model.api<string[]>(`GetAdvLink${side}Parms`, 'Vi', index)
        if (vars.length !== ids.length || !ids.every(Boolean)) throw new Error('Incomplete link variables')
        variables += ids.length
        if (variables > MAX_PARMS) throw new Error('Link readback limit exceeded')
        return vars.map((variable, i) => [variable, ids[i]])
      }
      const inputs = await pairs('Input')
      const outputs = await pairs('Output')
      const code = await model.api<string>('GetAdvLinkCode', 'N', index)
      links.push({ name, code, inputs, outputs })
    } catch {
      complete = false
    }
  }
  return { count: names.length, links, complete }
}

const failedTopology = { count: null, links: [] as Link[], complete: false }
const readTopology = (model: ModelQueries) => topology(model).catch(() => failedTopology)
const parmWrites = new Set(['liveParmSet', 'liveParmSetById', 'liveParmSetUpdate', 'xsecSetParm', 'geomSetParm'])

/** Observe a native transition at the bridge. Endpoint changes alone do not establish a cause. */
export async function createAdvLinkReadback(call: EngineCall) {
  const model = createModelQueries(call)
  const before = await readTopology(model)
  const ordinary = before.count === 0 ? { total: 0, links: [] } :
    await call<{ total: number; links: DesignParmLink[] }>('parmLinks', '0', '50').catch(() => null)
  const ordinaryOutputs = new Set(ordinary?.links.map(link => link.target))
  const outputLinks = new Map<string, Link[]>()
  const linked = new Set<string>()
  for (const link of before.links) {
    for (const [, id] of link.inputs) linked.add(id)
    for (const [, id] of link.outputs) {
      linked.add(id)
      outputLinks.set(id, [...(outputLinks.get(id) ?? []), link])
    }
  }
  const originals = new Map<string, DesignParameter>()
  const direct = new Set<string>()
  const transitions = new Map<string, number>()
  let complete = before.complete && ordinary !== null && ordinary.total === ordinary.links.length
  let ambiguousWrite = false
  const read = async (ids: Iterable<string>) => {
    const rows = new Map<string, DesignParameter>()
    for (const id of ids) {
      const row = await model.getParm(id).catch(() => null)
      if (row && finite(row.value)) rows.set(id, row)
      else complete = false
    }
    return rows
  }
  for (const [id, row] of await read(linked)) originals.set(id, row)
  let operations = 0

  async function observe<T>(op: string, a?: string, b?: string, value?: number): Promise<T> {
    const addressed = parmWrites.has(op)
    if (++operations > MAX_WRITES || (!addressed && op !== 'liveUpdate')) {
      ambiguousWrite = true
      return call<T>(op, a, b, value)
    }
    const id = addressed && op === 'liveParmSet'
      ? await call<string>('liveParmFind', a, b).catch(() => '')
      : op === 'xsecSetParm' || op === 'geomSetParm' ? b : addressed ? a : undefined
    if (addressed && !id) ambiguousWrite = true
    if (id) {
      if (!originals.has(id)) {
        const initial = (await read([id])).get(id)
        if (initial) originals.set(id, initial)
      }
      direct.add(id)
    }
    const trace = !ambiguousWrite && (op === 'liveUpdate' || (id !== undefined && linked.has(id)))
    const pre = trace ? await read(linked) : undefined
    try {
      return await call<T>(op, a, b, value)
    } finally {
      if (pre) {
        const post = await read(linked)
        for (const [pid, producers] of outputLinks) {
          const old = pre.get(pid)?.value
          const next = post.get(pid)?.value
          const inputs = producers[0].inputs
          if (producers.length === 1 && !ordinaryOutputs.has(pid) && finite(old) && finite(next) && next !== old &&
            inputs.some(([, input]) => (op === 'liveUpdate' || id === input) &&
              direct.has(input) && post.get(input)?.value !== originals.get(input)?.value)) {
            transitions.set(pid, next)
          }
        }
      }
    }
  }

  async function finish(geometries: { id: string; name: string }[]) {
    const after = await readTopology(model)
    const stable = JSON.stringify(before.links) === JSON.stringify(after.links)
    const names = new Map(geometries.map(geom => [geom.id, geom.name]))
    const values = await read(originals.keys())
    const canAttribute = complete && after.complete && stable && !ambiguousWrite
    const rows: ParameterChange[] = []
    for (const [id, initial] of originals) {
      const final = values.get(id)
      if (!final || !finite(initial.value) || !finite(final.value) || final.value === initial.value) continue
      const producers = outputLinks.get(id)
      const link = producers?.length === 1 ? producers[0].name : undefined
      const source = direct.has(id) && !producers && !ambiguousWrite ? 'direct'
        : canAttribute && !direct.has(id) && link && transitions.get(id) === final.value ? 'link_cascade' : 'unknown'
      rows.push({ parm_id: id, geom_id: final.container, geom_name: names.get(final.container) ?? final.container,
        group: final.group, parm: final.name, old: initial.value, val: final.value, unit: 'native', source,
        ...(link ? { link } : {}) })
    }
    return { rows: rows.slice(0, MAX_PARMS), adv_link_count: after.count,
      status: canAttribute && rows.length <= MAX_PARMS && rows.every(row => row.source !== 'unknown') ? 'complete' as const : 'partial' as const }
  }

  return { observe, finish }
}
