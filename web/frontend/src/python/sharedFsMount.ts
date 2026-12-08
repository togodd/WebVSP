import type { PyodideInterface } from 'pyodide'
import {
  WORKSPACE_ROOT,
  FS_CHUNK,
  FS_HEADER,
  FS_ERRNO as E,
  type FsOp,
  type FsArgs,
  type FsAttr,
} from '../api/workspacePath'

type Mount = { type: object }
type Node = { name: string; parent: Node; mount: Mount; mode: number; node_ops: object; stream_ops: object }
type Stream = { node: Node; flags: number; position: number; workspaceFile?: { id: number; refs: number } }
type Stat = { mode: number; size: number; atime: number; mtime: number; ctime: number }
// These Emscripten backend hooks are not all in Pyodide's public FS typings.
interface MountFs {
  ErrnoError: new (errno: number) => Error
  getPath(node: Node): string
  createNode(parent: Node | null, name: string, mode: number, dev: number): Node
  hashRemoveNode(node: Node): void
  lookupNode(parent: Node, name: string): Node
  mayLookup(parent: Node): number
  mkdir(path: string): void
  mount(backend: object, options: object, path: string): void
  chdir(path: string): void
}

/** Mount engine MEMFS without a second namespace snapshot or per-file cache. */
export function mountSharedWorkspace(rawFs: PyodideInterface['FS'], scope: DedicatedWorkerGlobalScope): void {
  const fs = rawFs as unknown as MountFs
  const buffer = new SharedArrayBuffer(FS_HEADER + FS_CHUNK)
  const control = new Int32Array(buffer, 0, 3)
  const bytes = new Uint8Array(buffer, FS_HEADER)
  const decoder = new TextDecoder()
  let expired = false
  function rpc<T, K extends FsOp = FsOp>(op: K, args: FsArgs<K>, input?: Int8Array | Uint8Array): T {
    if (expired) throw new fs.ErrnoError(E.ETIMEDOUT)
    Atomics.store(control, 0, 0)
    if (input) bytes.set(input)
    scope.postMessage({ type: 'workspace_fs', op, args, size: input?.length ?? 0, buffer })
    if (Atomics.wait(control, 0, 0, 30_000) === 'timed-out' && Atomics.load(control, 0) === 0) {
      expired = true // Never reuse this buffer or issue another operation after a timeout.
      scope.postMessage({ type: 'workspace_timeout' })
      throw new fs.ErrnoError(E.ETIMEDOUT)
    }
    if (Atomics.load(control, 0) !== 1) throw new fs.ErrnoError(E.EIO)
    const length = Atomics.load(control, 1), status = Atomics.load(control, 2)
    if (length < 0 || length > FS_CHUNK) throw new fs.ErrnoError(E.EIO)
    if (status > 0) throw new fs.ErrnoError(status)
    if (status === -1) return bytes.subarray(0, length) as T
    if (status !== 0) throw new fs.ErrnoError(E.EIO)
    return JSON.parse(decoder.decode(bytes.slice(0, length))) as T
  }
  const isDir = (mode: number) => (mode & 0o170000) === 0o040000
  const attrs = (s: Stat) => ({ ...s, atime: new Date(s.atime), mtime: new Date(s.mtime), ctime: new Date(s.ctime) })
  const nodePath = (node: Node) => fs.getPath(node)
  const childPath = (node: Node, name: string) => `${nodePath(node)}/${name}`
  const nodeOps = {
    getattr: (node: Node) => attrs(rpc<Stat>('stat', [nodePath(node)])),
    setattr: (node: Node, attr: FsAttr) => { rpc('setattr', [nodePath(node), attr]); if (attr.mode !== undefined) node.mode = attr.mode },
    lookup: (parent: Node, name: string) => makeNode(parent, name, rpc<Stat>('stat', [childPath(parent, name)]).mode),
    mknod: (parent: Node, name: string, mode: number) => { rpc('mknod', [childPath(parent, name), mode]); return makeNode(parent, name, mode) },
    readdir: (node: Node) => rpc<string[]>('readdir', [nodePath(node)]),
    unlink: (parent: Node, name: string) => rpc('unlink', [childPath(parent, name)]),
    rmdir: (parent: Node, name: string) => rpc('rmdir', [childPath(parent, name)]),
    rename: (node: Node, parent: Node, name: string) => { rpc('rename', [nodePath(node), childPath(parent, name)]); node.name = name },
    // Emscripten asks for readlink when it encounters a link during traversal.
    readlink: () => { throw new fs.ErrnoError(E.ELOOP) },
    symlink: () => { throw new fs.ErrnoError(E.EPERM) },
  }
  const id = (stream: Stream) => {
    if (!stream.workspaceFile) throw new fs.ErrnoError(E.EBADF)
    return stream.workspaceFile.id
  }
  const streamOps = {
    open(stream: Stream) {
      stream.workspaceFile = { id: rpc<number>('open', [nodePath(stream.node), stream.flags]), refs: 1 }
    },
    // Emscripten's dup() shallow-copies the stream, including this ref object.
    dup(stream: Stream) { if (stream.workspaceFile) stream.workspaceFile.refs++ },
    close(stream: Stream) {
      const file = stream.workspaceFile
      delete stream.workspaceFile
      if (file && --file.refs === 0) rpc('close', [file.id])
    },
    getattr: (stream: Stream) => attrs(rpc<Stat>('fstat', [id(stream)])),
    setattr: (stream: Stream, attr: FsAttr) => { rpc('fsetattr', [id(stream), attr]); if (attr.mode !== undefined) stream.node.mode = attr.mode },
    llseek(stream: Stream, offset: number, whence: number) {
      const position = offset + (whence === 1 ? stream.position : whence === 2 && !isDir(stream.node.mode) ? streamOps.getattr(stream).size : 0)
      if (!Number.isSafeInteger(position) || position < 0) throw new fs.ErrnoError(E.EINVAL)
      return position
    },
    read(stream: Stream, target: Uint8Array, offset: number, length: number, position: number) {
      let done = 0
      while (done < length) {
        const count = Math.min(FS_CHUNK, length - done)
        const chunk = rpc<Uint8Array>('read', [id(stream), count, position + done])
        target.set(chunk, offset + done) // The RPC view is valid only until the next request.
        done += chunk.length
        if (chunk.length < count) break
      }
      return done
    },
    write(stream: Stream, source: Uint8Array, offset: number, length: number, position: number) {
      let done = 0, end = position
      const append = !!(stream.flags & 1024)
      while (done < length) {
        const count = Math.min(FS_CHUNK, length - done)
        const result = rpc<{ count: number; end: number }>('write', [id(stream), end, append], source.subarray(offset + done, offset + done + count))
        done += result.count
        end = result.end
        if (result.count < count) break
      }
      // FS.write will add done to this position when this is not positional I/O.
      if (append && done) stream.position = end - done
      return done
    },
  }
  function makeNode(parent: Node | null, name: string, mode: number): Node {
    const node = fs.createNode(parent, name, mode, 0)
    node.node_ops = nodeOps
    node.stream_ops = streamOps
    fs.hashRemoveNode(node)
    return node
  }
  const backend = { mount: () => makeNode(null, '/', 0o40777) }
  const lookup = fs.lookupNode.bind(fs)
  fs.lookupNode = (parent, name) => {
    if (parent.mount.type !== backend) return lookup(parent, name)
    const errno = fs.mayLookup(parent)
    if (errno) throw new fs.ErrnoError(errno)
    return nodeOps.lookup(parent, name)
  }
  fs.mkdir(WORKSPACE_ROOT)
  fs.mount(backend, {}, WORKSPACE_ROOT)
  fs.chdir(WORKSPACE_ROOT)
}
