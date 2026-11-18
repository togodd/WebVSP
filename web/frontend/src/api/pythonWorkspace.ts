import { engineWriteFile } from './wasmEngine'
import { workspacePath } from './workspacePersistence'

/** Browser-test fixture setup; production uploads go through uploadWorkspaceFiles. */
export async function mountTestWorkspace(files: readonly { name: string; bytes: Uint8Array }[]): Promise<void> {
  for (const file of files) {
    await engineWriteFile(workspacePath(file.name), file.bytes)
  }
}
