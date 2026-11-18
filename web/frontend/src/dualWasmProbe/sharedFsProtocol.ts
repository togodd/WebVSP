export const WORK_ROOT = '/work'
export const FS_CHUNK = 256 * 1024
export const FS_HEADER = 12 // signal, payload length, errno (0 JSON, -1 binary)
// WASI errno numbers used by both Emscripten builds.
export const FS_ERRNO = { EACCES: 2, EBADF: 8, EINVAL: 28, EIO: 29, ELOOP: 32, ENOENT: 44, ENOSYS: 52, ENOTDIR: 54, EOVERFLOW: 61, EPERM: 63, ETIMEDOUT: 73 }

type Ops = {
  stat: [string]; fstat: [number]; setattr: [string, FsAttr]; fsetattr: [number, FsAttr]
  mknod: [string, number]; readdir: [string]; unlink: [string]; rmdir: [string]; rename: [string, string]
  open: [string, number]; close: [number]; read: [number, number, number]; write: [number, number, boolean]
}
export interface FsAttr { size?: number; mode?: number; atime?: number | null; mtime?: number | null }
export type FsOp = keyof Ops
export type FsArgs<K extends FsOp> = Ops[K]
export type FsRequest = { [K in FsOp]: { type: 'workspace_fs'; op: K; args: Ops[K]; size: number; buffer: SharedArrayBuffer } }[FsOp]
