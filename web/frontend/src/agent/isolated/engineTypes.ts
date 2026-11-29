export interface FileCopy {
  path: string
  data: Uint8Array<ArrayBuffer>
}
export interface ProcessRequest {
  t: 'spawn' | 'kill'
  id: number
  cmd?: string
  args?: string[]
  cwd?: string
}
export interface EngineMessage {
  t?: string
  type?: string
  id?: number
  ok?: boolean
  bin?: boolean
  error?: string
  outcome?: string
  actual?: unknown
  value?: unknown
}
export interface VspModule {
  call(id: number, op: string, a: string, b: string, value: number): void
  take(): string
  takeBinary(id: number): Uint8Array<ArrayBuffer> | null
  processOutput(id: number, text: string): void
  processExit(id: number, code: number): void
  FS: {
    mkdirTree(path: string): void
    chdir(path: string): void
    readdir(path: string): string[]
    stat(path: string): { mode: number }
    isFile(mode: number): boolean
    readFile(path: string): Uint8Array
    readFile(path: string, options: { encoding: 'utf8' }): string
    writeFile(path: string, data: Uint8Array): void
    unlink(path: string): void
    rmdir(path: string): void
  }
}

export type EngineCall = <T>(op: string, a?: string, b?: string, value?: number) => Promise<T>
