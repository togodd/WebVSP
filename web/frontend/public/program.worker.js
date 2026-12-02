// Runs one of OpenVSP's external programs (vspaero, vsploads; compiled to WebAssembly, built by
// web/wasm/build_wasm.ps1) for the in-browser engine, the way a process would run: a fresh
// instance per run, with copies of the working files. Started by src/api/wasmEngine.ts.
//
//   in:  { cmd, args, cwd, dirs, files: [{ path, data }] }
//   out: { type: 'out', text }                       the program's output, as it runs
//        { type: 'exit', code, files: [{ path, data }] }   files it created or changed in dirs
const PROGRAMS = new Set(['vspaero', 'vsploads'])
const FLUSH_BYTES = 16 * 1024
const FLUSH_MS = 50
const LIMIT_BYTES = 4 * 1024 * 1024
const LIMIT_LINES = 100000

class OutputLimitError extends Error {}

function mkdirs(FS, dir) {
  let path = ''
  for (const part of dir.split('/').filter(Boolean)) {
    path += '/' + part
    if (!FS.analyzePath(path).exists) FS.mkdir(path)
  }
}

function filesIn(FS, dir) {
  if (!FS.analyzePath(dir).exists) return []
  return FS.readdir(dir)
    .filter((name) => name !== '.' && name !== '..')
    .map((name) => (dir === '/' ? '' : dir) + '/' + name)
    .filter((path) => FS.isFile(FS.stat(path).mode))
}

self.onmessage = async ({ data }) => {
  const { cmd, args, cwd, dirs, files } = data
  let pending = ''
  let timer
  let outputBytes = 0
  let outputLines = 0
  let limited = false
  const flush = () => {
    if (timer) {
      clearTimeout(timer)
      timer = undefined
    }
    if (!pending) return
    self.postMessage({ type: 'out', text: pending })
    pending = ''
  }
  const out = (text) => {
    if (limited) return
    const line = `${text}\n`
    pending += line
    outputBytes += line.length
    outputLines += Math.max(1, line.split('\n').length - 1)
    if (pending.length >= FLUSH_BYTES) flush()
    else if (!timer) timer = setTimeout(flush, FLUSH_MS)
    if (outputBytes >= LIMIT_BYTES || outputLines >= LIMIT_LINES) {
      limited = true
      flush()
      throw new OutputLimitError(
        `Program output exceeded ${LIMIT_BYTES} bytes or ${LIMIT_LINES} lines; ` +
        'the solver was stopped to protect the browser.',
      )
    }
  }
  let code = 1
  let changed = []
  try {
    if (!PROGRAMS.has(cmd)) throw new Error(`${cmd} is not available in the browser`)
    const { default: createProgram } = await import(`./wasm/${cmd}.js`)
    const program = await createProgram({ noInitialRun: true, print: out, printErr: out })
    const FS = program.FS
    for (const f of files) {
      mkdirs(FS, f.path.slice(0, f.path.lastIndexOf('/')) || '/')
      FS.writeFile(f.path, f.data)
    }
    mkdirs(FS, cwd)
    FS.chdir(cwd)
    const before = new Map()
    for (const dir of dirs) for (const path of filesIn(FS, dir)) before.set(path, FS.stat(path).mtime.getTime())

    try {
      code = program.callMain(args)
    } catch (e) {
      // exit() ends the program by throwing.
      if (e && typeof e.status === 'number') code = e.status
      else if (e instanceof OutputLimitError) {
        self.postMessage({ type: 'out', text: `${cmd}: ${e.message}\n` })
        code = 125
      }
      else {
        out(`${cmd}: ${e && e.message ? e.message : e}`)
        code = 1
      }
    }

    for (const dir of dirs) {
      for (const path of filesIn(FS, dir)) {
        if (before.get(path) !== FS.stat(path).mtime.getTime()) changed.push({ path, data: FS.readFile(path) })
      }
    }
  } catch (e) {
    if (e instanceof OutputLimitError) {
      self.postMessage({ type: 'out', text: `${cmd}: ${e.message}\n` })
      code = 125
    } else {
      out(`${cmd}: ${e && e.message ? e.message : e}`)
      code = 127
    }
    changed = []
  }
  flush()
  self.postMessage({ type: 'exit', code, files: changed }, changed.map((f) => f.data.buffer))
}
