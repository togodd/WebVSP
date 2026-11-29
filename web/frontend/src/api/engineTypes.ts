import type { WorkspaceFs } from './workspacePersistence'

export interface VspModule {
  call(id: number, op: string, a: string, b: string, value: number): void
  callGuarded(id: number, op: string, a: string, b: string, value: number, expectedEpoch: string): void
  mirrorEvent(json: string): void
  take(): string
  takeBinary(id: number): Uint8Array | null
  requestFull(): void
  processOutput(id: number, text: string): void
  processExit(id: number, code: number): void
  FS: {
    writeFile(path: string, data: Uint8Array): void
    readFile(path: string): Uint8Array
    stat(path: string): { mtime: Date; size: number; mode: number }
    mkdirTree(path: string): void
    chdir?(path: string): void
    lstat?(path: string): ReturnType<WorkspaceFs['stat']>
    analyzePath(path: string): { exists: boolean }
    readdir(path: string): string[]
    isFile(mode: number): boolean
    unlink(path: string): void
    rmdir(path: string): void
    rename(from: string, to: string): void
    mkdir(path: string): void
  }
}

export class WasmEngineError extends Error {
  status: number
  readonly outcome?: 'not_written' | 'different' | 'unknown'
  readonly actual?: number | null
  readonly code?: string
  constructor(status: number, message: string, outcome?: 'not_written' | 'different' | 'unknown', actual?: number | null, code?: string) {
    super(message)
    this.status = status
    this.outcome = outcome
    this.actual = actual
    this.code = code
  }
}

