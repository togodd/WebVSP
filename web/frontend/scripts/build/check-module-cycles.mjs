// Enforce runtime import acyclicity AND directional frontend layer boundaries across
// all production modules under web/frontend/src/.
//
// Cycle check excludes test files, type-only imports, and lazy dynamic imports (they do
// not affect module-initialization order).
// Layer-boundary check inspects ALL imports (runtime, type-only, and static-string dynamic)
// so upward and cross-feature coupling cannot sneak in through types or lazy imports.
import { readFileSync, readdirSync, statSync } from 'node:fs'
import { dirname, join, relative, resolve } from 'node:path'
import ts from 'typescript'

const root = resolve(import.meta.dirname, '../..', 'src')
const files = []
for (const entry of readdirSync(root)) collect(join(root, entry))
const fileSet = new Set(files)

function collect(path) {
  if (statSync(path).isDirectory()) {
    for (const name of readdirSync(path)) collect(join(path, name))
    return
  }
  if (/\.(ts|tsx)$/.test(path) && !/\.(test|spec)\.(ts|tsx)$/.test(path) && !path.endsWith('.d.ts')) {
    files.push(path)
  }
}

function resolveImport(from, specifier) {
  const clean = specifier.split('?')[0]
  if (!clean.startsWith('.')) return null
  const base = resolve(dirname(from), clean)
  const withoutJs = base.replace(/\.jsx?$/, '')
  for (const candidate of [
    base,
    `${base}.ts`,
    `${base}.tsx`,
    `${withoutJs}.ts`,
    `${withoutJs}.tsx`,
    join(base, 'index.ts'),
    join(base, 'index.tsx'),
  ]) {
    if (fileSet.has(candidate)) return candidate
  }
  return null
}

function inspectImports(path) {
  const source = ts.createSourceFile(
    path,
    readFileSync(path, 'utf8'),
    ts.ScriptTarget.Latest,
    true,
    path.endsWith('.tsx') ? ts.ScriptKind.TSX : ts.ScriptKind.TS,
  )
  const runtime = new Set()
  const all = new Set()
  const add = (specifier, isRuntime) => {
    const target = resolveImport(path, specifier?.text ?? '')
    if (!target || target === path) return
    all.add(target)
    if (isRuntime) runtime.add(target)
  }
  const visit = (node) => {
    if (ts.isImportDeclaration(node)) {
      const bindings = node.importClause?.namedBindings
      const onlyTypes =
        Boolean(node.importClause?.isTypeOnly) ||
        Boolean(
          !node.importClause?.name &&
            bindings &&
            ts.isNamedImports(bindings) &&
            bindings.elements.length > 0 &&
            bindings.elements.every((element) => element.isTypeOnly),
        )
      add(node.moduleSpecifier, !onlyTypes)
    } else if (ts.isExportDeclaration(node) && node.moduleSpecifier) {
      const bindings = node.exportClause
      const onlyTypes =
        Boolean(node.isTypeOnly) ||
        Boolean(
          bindings &&
            ts.isNamedExports(bindings) &&
            bindings.elements.length > 0 &&
            bindings.elements.every((element) => element.isTypeOnly),
        )
      add(node.moduleSpecifier, !onlyTypes)
    } else if (
      ts.isCallExpression(node) &&
      node.expression.kind === ts.SyntaxKind.ImportKeyword &&
      node.arguments.length >= 1 &&
      (ts.isStringLiteral(node.arguments[0]) || ts.isNoSubstitutionTemplateLiteral(node.arguments[0]))
    ) {
      add(node.arguments[0], false)
    } else if (
      ts.isImportTypeNode(node) &&
      ts.isLiteralTypeNode(node.argument) &&
      ts.isStringLiteral(node.argument.literal)
    ) {
      add(node.argument.literal, false)
    }
    ts.forEachChild(node, visit)
  }
  visit(source)
  return { runtime: [...runtime], all: [...all] }
}

const inspected = new Map(files.map((file) => [file, inspectImports(file)]))

// 1. Runtime import cycle detection
const state = new Map()
const stack = []
const cycles = []

function walk(file) {
  state.set(file, 1)
  stack.push(file)
  for (const next of inspected.get(file)?.runtime ?? []) {
    if (state.get(next) === 1) {
      cycles.push([...stack.slice(stack.indexOf(next)), next].map((item) => relative(root, item)))
    } else if (!state.has(next)) walk(next)
  }
  stack.pop()
  state.set(file, 2)
}

for (const file of files) if (!state.has(file)) walk(file)

// 2. Directional layer-boundary enforcement
const toRel = (file) => relative(root, file).replace(/\\/g, '/')
const layerOf = (rel) => {
  const parts = rel.split('/')
  if (parts.length === 1) return { top: '(root)', feature: null }
  return { top: parts[0], feature: parts[0] === 'features' ? parts[1] ?? null : null }
}

const boundaryViolations = []
for (const file of files) {
  const srcRel = toRel(file)
  const src = layerOf(srcRel)
  for (const target of inspected.get(file)?.all ?? []) {
    const dstRel = toRel(target)
    const dst = layerOf(dstRel)

    if (src.top === 'lib' && dst.top !== 'lib') {
      boundaryViolations.push(`[lib-pure] ${srcRel} -> ${dstRel} (src/lib/ is a zero-upward-dependency leaf)`)
    } else if (src.top === 'i18n' && dst.top !== 'i18n' && dst.top !== 'lib') {
      boundaryViolations.push(`[i18n-boundary] ${srcRel} -> ${dstRel} (src/i18n/ may only import i18n/ or lib/)`)
    } else if (src.top === 'design-system' && !['design-system', 'i18n', 'lib'].includes(dst.top)) {
      boundaryViolations.push(
        `[design-system-boundary] ${srcRel} -> ${dstRel} (src/design-system/ may only import design-system/, i18n/, or lib/)`,
      )
    } else if (src.top === 'api' && dst.top !== 'api' && dst.top !== 'lib') {
      boundaryViolations.push(`[api-boundary] ${srcRel} -> ${dstRel} (src/api/ may only import api/ or lib/)`)
    } else if (src.top === 'mirror' && (dst.top === 'shell' || dst.top === 'features')) {
      boundaryViolations.push(`[mirror-boundary] ${srcRel} -> ${dstRel} (src/mirror/ must not import shell/ or features/)`)
    } else if (src.top === 'features' && dst.top === 'features' && src.feature && dst.feature && src.feature !== dst.feature) {
      boundaryViolations.push(
        `[cross-feature] ${srcRel} -> ${dstRel} (features/${src.feature} must not import features/${dst.feature})`,
      )
    }
  }
}

let failed = false
if (cycles.length) {
  failed = true
  for (const cycle of cycles) console.error(`import cycle: ${cycle.join(' -> ')}`)
}
if (boundaryViolations.length) {
  failed = true
  for (const v of boundaryViolations.sort()) console.error(`layer violation: ${v}`)
}
if (failed) process.exit(1)

console.log(`No runtime import cycles or layer violations in ${files.length} production modules.`)
