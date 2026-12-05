import { checkedWorkspacePath } from './pythonSharedFs'
import { workspacePath } from './workspacePersistence'
import { solverBuild } from './solverBuild'
import type { VspModule } from './engineTypes'

type NativeFiles = { path: string; data: Uint8Array<ArrayBuffer> }[]
const suffixes = ['.vspaero', '.polar', '.history'] as const
const maxTextSize = 8 * 1024 * 1024

async function digest(bytes: Uint8Array<ArrayBuffer>) {
  return Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256', bytes)), n => n.toString(16).padStart(2, '0')).join('')
}

export function captureVspaeroCase(args: string[], inputs: NativeFiles) {
  // Only the ordinary steady solver invocation has a comparable polar.
  if (args.length !== 3 || args[0] !== '-omp' || !/^\d+$/.test(args[1])) return undefined
  const stem = args[2]
  if (!stem?.startsWith('/work/')) return undefined
  const model = inputs.find(file => file.path === stem + '.vsp3')?.data
  const setup = inputs.find(file => file.path === stem + '.vspaero')?.data
  if (!model?.byteLength || !setup?.byteLength || model.byteLength > 32 * 1024 * 1024) return undefined
  const proof = Promise.all([digest(model), digest(setup), solverBuild()]).catch(() => null)
  return async (fs: VspModule['FS'], outputs: NativeFiles) => {
    const bound = await proof
    if (!bound) return
    const [snapshot, setupHash, build] = bound
    const artifacts = await Promise.all(suffixes.slice(1).map(async suffix => {
      const bytes = outputs.find(file => file.path === stem + suffix)?.data
      return bytes?.byteLength && bytes.byteLength <= maxTextSize ? digest(bytes) : null
    }))
    if (artifacts.some(value => value === null)) return
    const path = checkedWorkspacePath(fs, workspacePath(stem + '.vspaero-run.json'), { missingLeaf: true })
    fs.writeFile(path, new TextEncoder().encode(JSON.stringify({
      snapshot_sha256: snapshot, solver_build: build, setup_sha256: setupHash,
      polar_sha256: artifacts[0], history_sha256: artifacts[1], args,
    })))
  }
}

export async function readVspaeroCase(fs: VspModule['FS'], polarPath: string, expected: string, signal?: AbortSignal) {
  const polar = workspacePath(polarPath)
  if (!polar.endsWith('.polar')) throw new Error('Select a .polar file within /work.')
  const stem = polar.slice(0, -'.polar'.length)
  const read = (suffix: string, limit: number, optional = false) => {
    const path = checkedWorkspacePath(fs, stem + suffix, { missingLeaf: true })
    if (!fs.analyzePath(path).exists) {
      if (optional) return null
      throw new Error(`Missing required workspace file: ${path}`)
    }
    const stat = fs.stat(path)
    if (!fs.isFile(stat.mode) || !stat.size || stat.size > limit) throw new Error(`Invalid or oversized ${suffix} file.`)
    return new Uint8Array(fs.readFile(path))
  }
  // Copy all files in a single browser turn, then compute digests on those copies.
  const model = read('.vsp3', 32 * 1024 * 1024)!
  const setup = read('.vspaero', maxTextSize)!
  const polarBytes = read('.polar', maxTextSize)!
  const history = read('.history', maxTextSize, true)
  const manifest = read('.vspaero-run.json', 16 * 1024, true)
  const decoder = new TextDecoder('utf-8', { fatal: true })
  const [snapshot, setupHash, polarHash, historyHash] = await Promise.all([
    digest(model), digest(setup), digest(polarBytes), history ? digest(history) : null,
  ])
  if (snapshot !== expected) throw new Error('The workspace .vsp3 bytes do not match the selected frozen snapshot.')
  const proof = manifest ? JSON.parse(decoder.decode(manifest)) : null
  const verified = proof?.snapshot_sha256 === snapshot && proof?.setup_sha256 === setupHash &&
    proof?.polar_sha256 === polarHash && proof?.history_sha256 === historyHash && /^[a-f0-9]{64}$/.test(proof.solver_build)
  if (manifest && !verified) throw new Error('Workspace solver provenance does not match the current files.')
  const { snapshotVspaeroMeta } = await import('../agent/isolatedSweep')
  const selectors = await snapshotVspaeroMeta(model, { signal })
  return {
    setup: decoder.decode(setup), polar: decoder.decode(polarBytes), history: history ? decoder.decode(history) : null,
    selectors, source_ref: polar, snapshot_sha256: snapshot, solver_build: verified ? proof.solver_build : null,
    hashes: { setup: setupHash, polar: polarHash, history: historyHash },
  }
}
