import { expect, it, vi } from 'vitest'
import { openProjectAdbArtifact } from './candidateArtifacts'
import { useViewer } from '../../viewer/store'

vi.mock('../../store', () => ({ useStore: { getState: () => ({ tree: null }) } }))
vi.mock('../../api/wasmEngine', () => ({ readEngineFile: vi.fn() }))
vi.mock('../../agent/isolatedSweep', () => ({}))
vi.mock('../../agent/snapshotStore', () => ({ candidateSnapshots: { put: vi.fn() } }))
const matchingSha = 'a'.repeat(64)
const stub = vi.hoisted(() => ({ show: vi.fn(), meta: new Map() }))
vi.mock('../../viewer/store', () => ({ useViewer: { getState: () => ({ show: stub.show, close: vi.fn() }) } }))
vi.mock('../../agent/httpClient', () => ({
  agentFetch: vi.fn(async (path: string) => new Response(JSON.stringify(stub.meta.get(path.split('/').at(-1))))),
  fetchBoundedBytes: vi.fn(async () => new Uint8Array([1, 2, 3])),
}))

function artifact(id: string, sha: string, type = 'native_analysis_product') {
  stub.meta.set(id, { id, project_id: 'project', type, content_hash: sha, metadata: {
    source_ref: 'candidate', snapshot_sha256: sha, analysis: 'vspaero_sweep',
  } })
}

it('binds matched ADB and polar bytes to a frozen candidate even without a matching live model', async () => {
  artifact('adb', matchingSha)
  artifact('polar', matchingSha)
  artifact('candidate', matchingSha, 'design_candidate_vsp3')
  await openProjectAdbArtifact({ projectId: 'project', adbRef: 'adb', polarRef: 'polar' })
  expect(useViewer.getState().show).toHaveBeenLastCalledWith(expect.any(String), expect.any(ArrayBuffer), '',
    expect.any(String), undefined, 0, undefined, { projectId: 'project', sha256: matchingSha })
})

it('rejects a mismatched polar instead of opening a partial overlay', async () => {
  artifact('adb', matchingSha)
  artifact('polar', 'b'.repeat(64))
  await expect(openProjectAdbArtifact({ projectId: 'project', adbRef: 'adb', polarRef: 'polar' }))
    .rejects.toThrow(/snapshot/i)
})
