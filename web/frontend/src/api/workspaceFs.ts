import type { VspModule } from './engineTypes'
import { WasmEngineError } from './engineTypes'
import { dirname } from './programRunner'
import { deleteWorkspacePath } from './workspaceDelete'
import { checkedWorkspacePath, WORKSPACE_ROOT, workspacePath } from './workspacePath'
import type { createWorkspacePersistence } from './workspacePersistence'
export interface EngineFileInfo {
  path: string
  name: string
  size: number
  mtime: number
}
export interface EngineEntryInfo extends EngineFileInfo {
  isDir: boolean
}
export type WorkspaceMutationEvent =
  | { kind: 'write'; path: string; bytes: Uint8Array }
  | { kind: 'delete'; path: string }
  | { kind: 'mkdir'; path: string }
  | { kind: 'rename'; from: string; to: string }

export function createWorkspaceFs(dependencies: {
  load: () => Promise<VspModule>
  call: (op: string, a?: string, b?: string, value?: number) => Promise<unknown>
  workspaceEngineFs: () => Promise<VspModule['FS']>
  persistWorkspaceNow: () => Promise<void>
  mutationActive: () => boolean
  persistence: () => Awaited<ReturnType<typeof createWorkspacePersistence>> | undefined
  onMutation?: (event: WorkspaceMutationEvent) => void
}) {
  const { load, call, workspaceEngineFs, persistWorkspaceNow, onMutation } = dependencies
  /** Extensions in an FLTK filter like "*.vsp3", "*.{af,dat}" or "Images (*.{jpg,png})". */
  function filterExts(filter?: string): string[] {
    const exts: string[] = []
    for (const m of (filter ?? '').matchAll(/\*\.(\{[^}]*\}|[\w]+)/g)) {
      exts.push(
        ...m[1]
          .replace(/[{}]/g, '')
          .split(',')
          .map((e) => e.trim()),
      )
    }
    return exts.filter((e) => e && e !== '*')
  }

  /** Engine file-system helpers used by the Python console and Agent workspace bridge. */
  async function engineWriteFile(path: string, bytes: Uint8Array, options?: { exclusive?: boolean }): Promise<void> {
    const vsp = await load()
    assertWorkspaceWritable()
    path = workspacePath(path)
    const dir = dirname(path)
    const segments = dir
      .slice(WORKSPACE_ROOT.length + 1)
      .split('/')
      .filter(Boolean)
    let parent = WORKSPACE_ROOT
    for (const part of segments) {
      parent = checkedWorkspacePath(vsp.FS, `${parent}/${part}`, { missingLeaf: true })
      vsp.FS.mkdirTree(parent)
    }
    const target = checkedWorkspacePath(vsp.FS, path, { missingLeaf: true })
    if (options?.exclusive && vsp.FS.analyzePath(target).exists) {
      throw new WasmEngineError(409, 'The workspace file already exists.', 'not_written', null, 'FILE_EXISTS')
    }
    const copy = new Uint8Array(bytes)
    vsp.FS.writeFile(target, copy)
    await persistWorkspaceNow()
    onMutation?.({ kind: 'write', path: target, bytes: copy })
  }

  async function saveWorkspaceCopy(bytes: Uint8Array<ArrayBuffer>, label: string, extension: 'vsp3' | 'py') {
    const name = label.replace(new RegExp(`\\.${extension}$`, 'i'), '')
      .replace(/[^A-Za-z0-9._-]+/g, '_').slice(0, 60) || (extension === 'py' ? 'model' : 'candidate')
    for (let index = 0; index < 50; index++) {
      const path = `${WORKSPACE_ROOT}/${name}${index ? `-${index + 1}` : ''}.${extension}`
      try {
        await engineWriteFile(path, bytes, { exclusive: true })
        return path
      } catch (error) {
        if (!(error instanceof WasmEngineError) || error.code !== 'FILE_EXISTS') throw error
      }
    }
    throw new Error('No unused workspace filename is available.')
  }

  /** List ordinary files below a directory of the engine file system. */
  async function engineListFiles(root: string): Promise<EngineFileInfo[]> {
    const vsp = await load()
    const out: EngineFileInfo[] = []
    const walk = (dir: string) => {
      if (!vsp.FS.analyzePath(dir).exists) return
      checkedWorkspacePath(vsp.FS, dir)
      for (const name of vsp.FS.readdir(dir)) {
        if (name === '.' || name === '..') continue
        const path = `${dir === '/' ? '' : dir}/${name}`
        const st = (vsp.FS.lstat ?? vsp.FS.stat).call(vsp.FS, path)
        if (vsp.FS.isFile(st.mode))
          out.push({ path, name, size: st.size, mtime: st.mtime.getTime() })
        else if ((st.mode & 0o170000) === 0o040000) walk(path)
      }
    }
    walk(root)
    return out
  }

  /** Files and folders below a directory of the engine file system. */
  async function engineListEntries(root: string): Promise<EngineEntryInfo[]> {
    const vsp = await load()
    const out: EngineEntryInfo[] = []
    const walk = (dir: string) => {
      if (!vsp.FS.analyzePath(dir).exists) return
      checkedWorkspacePath(vsp.FS, dir)
      for (const name of vsp.FS.readdir(dir)) {
        if (name === '.' || name === '..') continue
        const path = `${dir === '/' ? '' : dir}/${name}`
        const st = (vsp.FS.lstat ?? vsp.FS.stat).call(vsp.FS, path)
        if (vsp.FS.isFile(st.mode))
          out.push({ path, name, size: st.size, mtime: st.mtime.getTime(), isDir: false })
        else if ((st.mode & 0o170000) === 0o040000) {
          out.push({ path, name, size: 0, mtime: st.mtime.getTime(), isDir: true })
          walk(path)
        }
      }
    }
    walk(root)
    return out
  }

  /** Remove a file, or a folder and everything under it, from the workspace. */
  async function engineDeletePath(path: string): Promise<void> {
    const vsp = await load()
    assertWorkspaceWritable()
    const normalized = workspacePath(path)
    await deleteWorkspacePath(vsp.FS, normalized, persistWorkspaceNow)
    onMutation?.({ kind: 'delete', path: normalized })
  }

  /** Rename a file or folder inside the workspace. */
  async function engineRenamePath(from: string, to: string): Promise<string> {
    const vsp = await load()
    assertWorkspaceWritable()
    const source = checkedWorkspacePath(vsp.FS, workspacePath(from), { allowRoot: false })
    const target = checkedWorkspacePath(vsp.FS, workspacePath(to), {
      missingLeaf: true,
      allowRoot: false,
    })
    if (vsp.FS.analyzePath(source).exists === false) throw new Error(`File not found: ${from}`)
    if (vsp.FS.analyzePath(target).exists) throw new Error(`Already exists: ${to}`)
    if (!vsp.FS.analyzePath(dirname(target)).exists)
      throw new Error(`Folder not found: ${dirname(target)}`)
    vsp.FS.rename(source, target)
    await persistWorkspaceNow()
    onMutation?.({ kind: 'rename', from: source, to: target })
    return target
  }

  /** Create one folder inside the workspace; its parent must already exist. */
  async function engineMakeDir(path: string): Promise<string> {
    const vsp = await load()
    assertWorkspaceWritable()
    const target = checkedWorkspacePath(vsp.FS, workspacePath(path), {
      missingLeaf: true,
      allowRoot: false,
    })
    if (vsp.FS.analyzePath(target).exists) throw new Error(`Already exists: ${path}`)
    if (!vsp.FS.analyzePath(dirname(target)).exists)
      throw new Error(`Folder not found: ${dirname(target)}`)
    vsp.FS.mkdir(target)
    await persistWorkspaceNow()
    onMutation?.({ kind: 'mkdir', path: target })
    return target
  }

  /** Point the live model at a new workspace path without writing anything. */
  async function setEngineModelFileName(path: string): Promise<void> {
    await load()
    assertWorkspaceWritable()
    await call('setVspFileName', workspacePath(path))
  }

  async function engineStatFile(path: string): Promise<{ size: number; mtime: number } | null> {
    const vsp = await load()
    const target = checkedWorkspacePath(vsp.FS, workspacePath(path), {
      missingLeaf: true,
      allowRoot: false,
    })
    if (!vsp.FS.analyzePath(target).exists) return null
    const st = vsp.FS.stat(target)
    return { size: st.size, mtime: st.mtime.getTime() }
  }

  /** Browser-test fixture helper. */
  async function putEngineFile(name: string, bytes: Uint8Array): Promise<string> {
    const path = workspacePath(name)
    await engineWriteFile(path, bytes)
    return path
  }

  async function openEngineModel(path: string): Promise<void> {
    await call('readFile', await resolveWorkspaceDialogPath(path, false))
  }

  async function readEngineFile(path: string): Promise<Uint8Array<ArrayBuffer>> {
    const fs = await workspaceEngineFs()
    path = await resolveWorkspaceDialogPath(path, false)
    return new Uint8Array(fs.readFile(path))
  }

  async function saveWorkspaceModel(path: string): Promise<void> {
    path = await resolveWorkspaceDialogPath(path, true)
    await call('writeFile', path)
    await dependencies.persistence()?.save(true)
    if (onMutation) {
      const fs = await workspaceEngineFs()
      if (fs.analyzePath(path).exists) {
        onMutation({ kind: 'write', path, bytes: new Uint8Array(fs.readFile(path)) })
      }
    }
  }

  function assertWorkspaceWritable() {
    if (dependencies.mutationActive())
      throw new WasmEngineError(
        409,
        'A workspace update is in progress.',
        'not_written',
        null,
        'WORKSPACE_BUSY',
      )
    if (dependencies.persistence()?.blocked)
      throw new Error('Workspace storage is unavailable or another tab has changed it.')
  }

  async function resolveWorkspaceDialogPath(path: string, writing: boolean) {
    const fs = await workspaceEngineFs()
    if (writing) assertWorkspaceWritable()
    const target = checkedWorkspacePath(fs, workspacePath(path), {
      missingLeaf: writing,
      allowRoot: false,
    })
    if ((!writing || fs.analyzePath(target).exists) && !fs.isFile(fs.stat(target).mode))
      throw new Error('Expected a regular file')
    return target
  }

  return {
    filterExts,
    engineWriteFile,
    saveWorkspaceCopy,
    engineListFiles,
    engineListEntries,
    engineDeletePath,
    engineRenamePath,
    engineMakeDir,
    setEngineModelFileName,
    engineStatFile,
    putEngineFile,
    openEngineModel,
    readEngineFile,
    saveWorkspaceModel,
    assertWorkspaceWritable,
    resolveWorkspaceDialogPath,
  }
}
