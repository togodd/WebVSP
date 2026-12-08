import { sha256Hex } from '../lib/crypto'

export class SnapshotCacheMiss extends Error {
  constructor() { super('Snapshot handle expired; resend the frozen bytes') }
}

/** Content-addressed, tab-local LRU. Reads and writes copy to prevent alias mutation. */
export class CandidateSnapshotStore {
  private entries = new Map<string, Uint8Array<ArrayBuffer>>()
  private size = 0
  private readonly capacity: number
  constructor(capacity = 48 * 1024 * 1024) { this.capacity = capacity }

  async put(bytes: Uint8Array<ArrayBuffer>, expected?: string) {
    if (!bytes.byteLength || bytes.byteLength > this.capacity) throw new Error('Invalid snapshot size')
    const copy = new Uint8Array(bytes)
    const hash = await sha256Hex(copy)
    if (expected && hash !== expected) throw new Error('Snapshot failed integrity verification')
    const old = this.entries.get(hash)
    if (old) this.size -= old.byteLength
    this.entries.delete(hash)
    this.entries.set(hash, copy)
    this.size += copy.byteLength
    while (this.size > this.capacity) {
      const oldest = this.entries.keys().next().value!
      this.size -= this.entries.get(oldest)!.byteLength
      this.entries.delete(oldest)
    }
    return hash
  }

  get(hash: string): Uint8Array<ArrayBuffer> {
    const bytes = this.entries.get(hash)
    if (!bytes) throw new SnapshotCacheMiss()
    this.entries.delete(hash)
    this.entries.set(hash, bytes)
    return new Uint8Array(bytes)
  }

  readChunk(hash: string, offset: number, length: number) {
    const bytes = this.entries.get(hash)
    if (!bytes) throw new SnapshotCacheMiss()
    if (!Number.isSafeInteger(offset) || offset < 0 || offset >= bytes.byteLength || !Number.isSafeInteger(length) || length < 1) throw new Error('Invalid snapshot chunk')
    this.entries.delete(hash)
    this.entries.set(hash, bytes)
    return { bytes: bytes.slice(offset, Math.min(bytes.byteLength, offset + length)), size: bytes.byteLength }
  }

  clear() { this.entries.clear(); this.size = 0 }
}

export const candidateSnapshots = new CandidateSnapshotStore()
