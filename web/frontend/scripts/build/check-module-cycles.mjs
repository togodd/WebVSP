// Fail when production modules statically import each other in a cycle. Test files,
// type-only imports and lazy dynamic imports are excluded: they do not create the module
// initialization order this guard protects.
import { readFileSync, readdirSync, statSync } from 'node:fs'
import { dirname, join, relative, resolve } from 'node:path'
import ts from 'typescript'

const root = resolve(import.meta.dirname, '../..', 'src')
const files = []
for (const entry of readdirSync(root)) collect(join(root, entry))

function collect(path) {
  if (statSync(path).isDirectory()) {
    for (const name of readdirSync(path)) collect(join(path, name))
    return
  }
  if (/\.(ts|tsx)$/.test(path) && !/\.(test|spec)\.(ts|tsx)$/.test(path)) files.push(path)
}

function resolveImport(from, specifier) {
  if (!specifier.startsWith('.')) return null
  const base = resolve(dirname(from), specifier)
  const withoutJs = base.replace(/\.js$/, '')
  for (const candidate of [base, `${base}.ts`, `${base}.tsx`, `${withoutJs}.ts`, `${withoutJs}.tsx`,
    join(base, 'index.ts'), join(base, 'index.tsx')]) {
    if (files.includes(candidate)) return candidate
  }
  return null
}

function runtimeImports(path) {
  const source = ts.createSourceFile(path, readFileSync(path, 'utf8'), ts.ScriptTarget.Latest, true,
    path.endsWith('.tsx') ? ts.ScriptKind.TSX : ts.ScriptKind.TS)
  const found = new Set()
  const add = (specifier) => {
    const target = resolveImport(path, specifier?.text ?? '')
    if (target && target !== path) found.add(target)
  }
  const visit = (node) => {
    if (ts.isImportDeclaration(node)) {
      if (!node.importClause?.isTypeOnly) {
        const bindings = node.importClause?.namedBindings
        const onlyTypes = bindings && ts.isNamedImports(bindings) && bindings.elements.length > 0 &&
          bindings.elements.every((element) => element.isTypeOnly)
        if (!onlyTypes) add(node.moduleSpecifier)
      }
    } else if (ts.isExportDeclaration(node)) {
      const bindings = node.exportClause
      const onlyTypes = node.isTypeOnly || (bindings && ts.isNamedExports(bindings) &&
        bindings.elements.length > 0 && bindings.elements.every((element) => element.isTypeOnly))
      if (!onlyTypes) add(node.moduleSpecifier)
    }
    // Dynamic imports are lazy: they do not create the module-initialization order
    // this guard protects. A future async cycle needs a separate check.
    ts.forEachChild(node, visit)
  }
  visit(source)
  return [...found]
}

const graph = new Map(files.map((file) => [file, runtimeImports(file)]))
const state = new Map()
const stack = []
const cycles = []

function walk(file) {
  state.set(file, 1)
  stack.push(file)
  for (const next of graph.get(file) ?? []) {
    if (state.get(next) === 1) {
      cycles.push([...stack.slice(stack.indexOf(next)), next].map((item) => relative(root, item)))
    } else if (!state.has(next)) walk(next)
  }
  stack.pop()
  state.set(file, 2)
}

for (const file of files) if (!state.has(file)) walk(file)
if (cycles.length) {
  for (const cycle of cycles) console.error(`import cycle: ${cycle.join(' -> ')}`)
  process.exit(1)
}
console.log(`No runtime import cycles in ${files.length} production modules.`)
