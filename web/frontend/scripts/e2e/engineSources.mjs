import { readdir, stat } from 'node:fs/promises'
import { fileURLToPath } from 'node:url'

/** Freshness preflight includes every engine compilation unit after modularization. */
export async function newestEngineSource() {
  const directory = new URL('../../../../web/wasm/engine/', import.meta.url)
  const names = (await readdir(directory)).filter(name => /\.(cpp|c|h|inc)$/.test(name) || name === 'CMakeLists.txt')
  const sources = await Promise.all(names.map(async name => {
    const path = fileURLToPath(new URL(name, directory))
    return { path, mtimeMs: (await stat(path)).mtimeMs }
  }))
  return sources.sort((left, right) => right.mtimeMs - left.mtimeMs)[0]
}
