// Page side of the Pyodide mount. Engine MEMFS operations and the guards
// preceding them run in the same page turn as Emscripten's proxied FS calls.
import { WORK_ROOT, FS_CHUNK, FS_HEADER, FS_ERRNO as E, type FsRequest } from '../dualWasmProbe/sharedFsProtocol'

interface Stat { mode: number; size: number; atime: Date; mtime: Date; ctime: Date }
interface Stream { fd: number | null }
interface EngineFs {
  ErrnoError: new (errno: number) => Error
  lstat(path: string): Stat
  fstat(fd: number): Stat
  chmod(path: string, mode: number): void
  fchmod(fd: number, mode: number): void
  truncate(path: string, size: number): void
  ftruncate(fd: number, size: number): void
  utime(path: string, atime: number, mtime: number): void
  mknod(path: string, mode: number, dev: number): void
  readdir(path: string): string[]
  unlink(path: string): void
  rmdir(path: string): void
  rename(from: string, to: string): void
  open(path: string, flags: number): Stream
  close(stream: Stream): void
  read(stream: Stream, buffer: Uint8Array, offset: number, length: number, position: number): number
  write(stream: Stream, buffer: Uint8Array, offset: number, length: number, position: number): number
}

const TYPE = 0o170000, DIR = 0o040000, FILE = 0o100000, LINK = 0o120000
const encoder = new TextEncoder()
const statData = (s: Stat) => ({ ...s, atime: +s.atime, mtime: +s.mtime, ctime: +s.ctime })
function errnoOf(error: unknown): number | undefined {
  const errno = (error as { errno?: unknown } | undefined)?.errno
  return typeof errno === 'number' && Number.isInteger(errno) && errno > 0 ? errno : undefined
}

/** No engine symlinks are followed, including ones pointing within /work. */
export function checkedWorkspacePath(rawFs: unknown, path: string, { missingLeaf = false, allowRoot = true, lookupLink = false } = {}): string {
  const fs = rawFs as EngineFs
  if (typeof path !== 'string' || !path.startsWith('/') || path.includes('\0') || path.includes('\\') || path.length > 4096) throw new fs.ErrnoError(E.EINVAL)
  const parts = path.split('/').filter(segment => segment && segment !== '.')
  if (parts[0] !== WORK_ROOT.slice(1) || parts.includes('..') || (!allowRoot && parts.length === 1)) throw new fs.ErrnoError(E.EACCES)
  let resolved = ''
  for (const [index, part] of parts.entries()) {
    resolved += '/' + part
    const leaf = index === parts.length - 1
    let mode: number
    try { mode = fs.lstat(resolved).mode & TYPE }
    catch (error) {
      if (leaf && missingLeaf && index !== 0 && errnoOf(error) === E.ENOENT) break
      throw error
    }
    if (mode === LINK && !(leaf && index !== 0 && lookupLink)) throw new fs.ErrnoError(E.ELOOP)
    if ((!leaf || index === 0) && mode !== DIR) throw new fs.ErrnoError(E.ENOTDIR)
  }
  return resolved
}

export function createPythonSharedFs(rawFs: unknown, onWrite: () => void) {
  const fs = rawFs as EngineFs
  const handles = new Map<number, Stream>()
  let nextHandle = 0
  let closed = false
  const file = (id: number) => {
    const stream = handles.get(id)
    if (!stream || stream.fd == null) throw new fs.ErrnoError(E.EBADF)
    return { stream, fd: stream.fd }
  }
  const integer = (n: number, max = Number.MAX_SAFE_INTEGER) => {
    if (!Number.isSafeInteger(n) || n < 0 || n > max) throw new fs.ErrnoError(E.EINVAL)
    return n
  }
  const checked = (path: string, opts?: Parameters<typeof checkedWorkspacePath>[2]) => checkedWorkspacePath(fs, path, opts)
  const mutate = (fn: () => void) => { fn(); onWrite() }
  // MEMFS uses 32-bit growth arithmetic. Avoid wrapping a sparse write/size.
  const size = (n: number) => integer(n, 0x7fffffff)

  function dispatch(msg: FsRequest, bytes: Uint8Array): unknown {
    switch (msg.op) {
      case 'stat': return statData(fs.lstat(checked(msg.args[0], { lookupLink: true })))
      case 'fstat': return statData(fs.fstat(file(msg.args[0]).fd))
      case 'setattr': {
        const path = checked(msg.args[0], { allowRoot: false }), attr = msg.args[1]
        if (attr.size !== undefined) mutate(() => fs.truncate(path, size(attr.size!)))
        if (attr.mode !== undefined) mutate(() => fs.chmod(path, integer(attr.mode!, 0xffff)))
        if (attr.atime != null || attr.mtime != null) {
          const prev = fs.lstat(path)
          const atime = attr.atime ?? +prev.atime, mtime = attr.mtime ?? +prev.mtime
          if (!Number.isFinite(atime) || !Number.isFinite(mtime)) throw new fs.ErrnoError(E.EINVAL)
          mutate(() => fs.utime(path, atime, mtime))
        }
        return null
      }
      case 'fsetattr': {
        const { fd } = file(msg.args[0]), attr = msg.args[1]
        if (attr.size !== undefined) mutate(() => fs.ftruncate(fd, size(attr.size!)))
        if (attr.mode !== undefined) mutate(() => fs.fchmod(fd, integer(attr.mode!, 0xffff)))
        return null
      }
      case 'mknod': {
        const mode = integer(msg.args[1], 0xffff), type = mode & TYPE
        if (type !== DIR && type !== FILE) throw new fs.ErrnoError(E.EPERM)
        const path = checked(msg.args[0], { missingLeaf: true, allowRoot: false })
        mutate(() => fs.mknod(path, mode, 0))
        return null
      }
      case 'readdir': return fs.readdir(checked(msg.args[0]))
      case 'unlink': mutate(() => fs.unlink(checked(msg.args[0], { allowRoot: false, lookupLink: true }))); return null
      case 'rmdir': mutate(() => fs.rmdir(checked(msg.args[0], { allowRoot: false }))); return null
      case 'rename': {
        const source = checked(msg.args[0], { allowRoot: false, lookupLink: true })
        const target = checked(msg.args[1], { missingLeaf: true, allowRoot: false, lookupLink: true })
        mutate(() => fs.rename(source, target))
        return null
      }
      case 'open': {
        const path = checked(msg.args[0]), flags = integer(msg.args[1], 0x7fffffff)
        const type = fs.lstat(path).mode & TYPE
        if (type !== FILE && type !== DIR) throw new fs.ErrnoError(E.EACCES)
        // Pyodide handles create/exclusive/truncate. We choose append offsets
        // atomically on the page, rather than adjusting the engine stream cursor.
        handles.set(++nextHandle, fs.open(path, flags & ~(64 | 128 | 512 | 1024)))
        return nextHandle
      }
      case 'close': {
        const { stream } = file(msg.args[0])
        handles.delete(msg.args[0])
        fs.close(stream)
        return null
      }
      case 'read': {
        const { stream } = file(msg.args[0])
        return fs.read(stream, bytes, 0, integer(msg.args[1], FS_CHUNK), integer(msg.args[2]))
      }
      case 'write': {
        const { stream, fd } = file(msg.args[0]), length = integer(msg.size, FS_CHUNK)
        const position = size(msg.args[2] === true ? fs.fstat(fd).size : msg.args[1]); size(position + length)
        const count = fs.write(stream, bytes.slice(0, length), 0, length, position)
        if (count) onWrite()
        return { count, end: position + count }
      }
      default: throw new fs.ErrnoError(E.ENOSYS)
    }
  }

  return {
    respond(msg: FsRequest) {
      if (closed) return
      const control = new Int32Array(msg.buffer, 0, 3)
      const bytes = new Uint8Array(msg.buffer, FS_HEADER)
      let status = 0, length = 0
      try {
        if (!Array.isArray(msg.args) || msg.args.length > 3) throw new fs.ErrnoError(E.EINVAL)
        const result = dispatch(msg, bytes)
        if (msg.op === 'read') {
          length = integer(result as number, FS_CHUNK)
          status = -1
        } else {
          const encoded = encoder.encode(JSON.stringify(result))
          if (encoded.length > FS_CHUNK) throw new fs.ErrnoError(E.EOVERFLOW)
          bytes.set(encoded)
          length = encoded.length
        }
      } catch (error) {
        status = errnoOf(error) ?? E.EIO
      } finally {
        Atomics.store(control, 1, length)
        Atomics.store(control, 2, status)
        Atomics.store(control, 0, 1)
        Atomics.notify(control, 0)
      }
    },
    close() {
      closed = true
      for (const stream of handles.values()) {
        try { fs.close(stream) } catch { /* close the remaining streams even after one fails */ }
      }
      handles.clear()
    },
  }
}
