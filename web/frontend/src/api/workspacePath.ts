/**
 * Canonical workspace root, path validation, WASI errno numbers, and Pyodide
 * shared-FS wire protocol. Pure leaf under `src/api/` with zero dependency on `src/python/`.
 */
export const WORKSPACE_ROOT = '/work'
export const FS_CHUNK = 256 * 1024
export const FS_HEADER = 12 // signal, payload length, errno (0 JSON, -1 binary)

// WASI errno numbers used by both Emscripten builds.
export const FS_ERRNO = {
  EACCES: 2,
  EBADF: 8,
  EINVAL: 28,
  EIO: 29,
  ELOOP: 32,
  ENOENT: 44,
  ENOSYS: 52,
  ENOTDIR: 54,
  EOVERFLOW: 61,
  EPERM: 63,
  ETIMEDOUT: 73,
}

type Ops = {
  stat: [string]
  fstat: [number]
  setattr: [string, FsAttr]
  fsetattr: [number, FsAttr]
  mknod: [string, number]
  readdir: [string]
  unlink: [string]
  rmdir: [string]
  rename: [string, string]
  open: [string, number]
  close: [number]
  read: [number, number, number]
  write: [number, number, boolean]
}
export interface FsAttr {
  size?: number
  mode?: number
  atime?: number | null
  mtime?: number | null
}
export type FsOp = keyof Ops
export type FsArgs<K extends FsOp> = Ops[K]
export type FsRequest = {
  [K in FsOp]: {
    type: 'workspace_fs'
    op: K
    args: Ops[K]
    size: number
    buffer: SharedArrayBuffer
  }
}[FsOp]

interface PathCheckFs {
  ErrnoError: new (errno: number) => Error
  lstat(path: string): { mode: number }
}

const TYPE = 0o170000
const DIR = 0o040000
const LINK = 0o120000

export function errnoOf(error: unknown): number | undefined {
  const errno = (error as { errno?: unknown } | undefined)?.errno
  return typeof errno === 'number' && Number.isInteger(errno) && errno > 0 ? errno : undefined
}

/** Canonical user paths only; runtime files outside this tree are not persisted. */
export function workspacePath(path: string): string {
  const value = path.startsWith('/') ? path : `${WORKSPACE_ROOT}/${path}`
  if (
    !value.startsWith(`${WORKSPACE_ROOT}/`) ||
    /[\\\0]/.test(value) ||
    value
      .slice(WORKSPACE_ROOT.length + 1)
      .split('/')
      .some((part) => !part || part === '.' || part === '..')
  ) {
    throw new Error('Expected a file or directory inside /work')
  }
  return value
}

/** No engine symlinks are followed, including ones pointing within /work. */
export function checkedWorkspacePath(
  rawFs: unknown,
  path: string,
  { missingLeaf = false, allowRoot = true, lookupLink = false } = {},
): string {
  const fs = rawFs as PathCheckFs
  if (
    typeof path !== 'string' ||
    !path.startsWith('/') ||
    path.includes('\0') ||
    path.includes('\\') ||
    path.length > 4096
  ) {
    throw new fs.ErrnoError(FS_ERRNO.EINVAL)
  }
  const parts = path.split('/').filter((segment) => segment && segment !== '.')
  if (parts[0] !== WORKSPACE_ROOT.slice(1) || parts.includes('..') || (!allowRoot && parts.length === 1)) {
    throw new fs.ErrnoError(FS_ERRNO.EACCES)
  }
  let resolved = ''
  for (const [index, part] of parts.entries()) {
    resolved += '/' + part
    const leaf = index === parts.length - 1
    let mode: number
    try {
      mode = fs.lstat(resolved).mode & TYPE
    } catch (error) {
      if (leaf && missingLeaf && index !== 0 && errnoOf(error) === FS_ERRNO.ENOENT) break
      throw error
    }
    if (mode === LINK && !(leaf && index !== 0 && lookupLink)) throw new fs.ErrnoError(FS_ERRNO.ELOOP)
    if ((!leaf || index === 0) && mode !== DIR) throw new fs.ErrnoError(FS_ERRNO.ENOTDIR)
  }
  return resolved
}
