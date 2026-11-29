import { checkedWorkspacePath } from './pythonSharedFs'
import { workspacePath, type WorkspaceFs } from './workspacePersistence'

interface DeleteFs extends WorkspaceFs {
  analyzePath(path: string): { exists: boolean }
  isFile(mode: number): boolean
  unlink(path: string): void
  rmdir(path: string): void
}

/** Once live deletion succeeds, persistence reports its own error to the workspace banner. */
export async function deleteWorkspacePath(fs: DeleteFs, path: string, save: () => Promise<void>): Promise<void> {
  const target = checkedWorkspacePath(fs, workspacePath(path), { allowRoot: false })
  if (!fs.analyzePath(target).exists) throw new Error(`File not found: ${path}`)
  const remove = (item: string) => {
    const st = (fs.lstat ?? fs.stat).call(fs, item)
    if (fs.isFile(st.mode)) { fs.unlink(item); return }
    for (const name of fs.readdir(item)) {
      if (name !== '.' && name !== '..') remove(`${item}/${name}`)
    }
    fs.rmdir(item)
  }
  remove(target)
  await save().catch(() => {})
}
