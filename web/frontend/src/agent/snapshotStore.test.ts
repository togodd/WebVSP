import { expect, test } from 'vitest'
import { CandidateSnapshotStore, SnapshotCacheMiss } from './snapshotStore'

test('content handles reject tampering and never expose mutable backing bytes', async () => {
  const store = new CandidateSnapshotStore(4)
  const input = new Uint8Array([1, 2])
  const hash = await store.put(input)
  input[0] = 9
  const read = store.get(hash)
  expect([...read]).toEqual([1, 2])
  read[0] = 8
  expect([...store.get(hash)]).toEqual([1, 2])
  await expect(store.put(input, hash)).rejects.toThrow('integrity')
})

test('LRU eviction is bounded and a stale handle explicitly requests frozen bytes', async () => {
  const store = new CandidateSnapshotStore(4)
  const a = await store.put(new Uint8Array([1, 2]))
  const b = await store.put(new Uint8Array([3, 4]))
  store.get(a)
  await store.put(new Uint8Array([5, 6]))
  expect(() => store.get(b)).toThrow(SnapshotCacheMiss)
  expect([...store.get(a)]).toEqual([1, 2])
})
