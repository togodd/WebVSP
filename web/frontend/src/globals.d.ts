import type * as IsolatedSweepApi from './agent/isolatedSweep'
import type { ManualEditDiff } from './domain/relay/relayStore'
import type { runSyncScript } from './python/pythonBridge'

export interface WebVspEngineGlobal {
  request: (method: string, path: string, body?: unknown) => Promise<unknown>
  testCall?: (op: string, a?: string, b?: string, value?: number) => Promise<unknown>
  testCallGuarded?: (
    op: string,
    a: string,
    b: string,
    value: number,
    expectedEpoch: string,
  ) => Promise<unknown>
}

export interface WebVspManualEditDiffGlobal {
  syncBaseline: () => Promise<void>
  captureDiff: () => Promise<ManualEditDiff | undefined>
  peekDiff: () => Promise<ManualEditDiff | undefined>
  clearBaseline: () => void
}

export interface WebVspFileIOGlobal {
  put: (name: string, base64: string) => Promise<string>
  read: (path: string) => Promise<string>
  stat: (path: string) => Promise<{ size: number; mtime: number } | null>
  openModel: (path: string) => Promise<void>
  sessionId: () => string
  ready: () => Promise<void>
}

declare global {
  interface Window {
    __webvspEngine?: WebVspEngineGlobal
    __webvspManualEditDiff?: WebVspManualEditDiffGlobal
    __webvspIsolated?: typeof IsolatedSweepApi
    __runPython?: typeof runSyncScript
    __webvspFileIO?: WebVspFileIOGlobal
  }
}
