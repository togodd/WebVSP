#!/usr/bin/env node
// Generates CodeMirror autocomplete & hover signature metadata for `vspkit`
// (`vk`) and `openvsp` (`vsp`) directly from the live Python bridge sources.
import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

const here = path.dirname(fileURLToPath(import.meta.url))
const frontendDir = path.resolve(here, '../..')
const pyDir = path.join(frontendDir, 'src/python/python')
const outFile = path.join(frontendDir, 'src/features/console/apiCatalog.generated.ts')

function readText(name) {
  return fs.readFileSync(path.join(pyDir, name), 'utf8')
}

/** Extract top-level `def name(args) -> ret:` + first docstring line. */
function extractPyDefs(source) {
  const results = new Map()
  const lines = source.split(/\r?\n/)
  for (let i = 0; i < lines.length; i++) {
    const line = lines[i]
    const match = /^def\s+([A-Za-z][A-Za-z0-9_]*)\s*\((.*)$/.exec(line)
    if (!match) continue
    const name = match[1]
    if (name.startsWith('_')) continue
    let sigBuf = match[2]
    let j = i
    // Gather lines until the signature header closes with `:` at paren depth 0.
    let depth = 1
    const scanDepth = (text) => {
      for (let k = 0; k < text.length; k++) {
        const ch = text[k]
        if (ch === '(' || ch === '[' || ch === '{') depth++
        else if (ch === ')' || ch === ']' || ch === '}') depth--
      }
    }
    scanDepth(sigBuf)
    while (depth > 0 && j + 1 < lines.length) {
      j++
      const next = lines[j].trim()
      sigBuf += ' ' + next
      scanDepth(next)
    }
    // Strip trailing colon and collapse whitespace
    const closeIdx = sigBuf.lastIndexOf(')')
    let sig = closeIdx >= 0 ? `(${sigBuf.slice(0, closeIdx).replace(/\s+/g, ' ').trim()})` : '()'
    const retTail = closeIdx >= 0 ? sigBuf.slice(closeIdx + 1).replace(/:\s*$/, '').replace(/\s+/g, ' ').trim() : ''
    if (retTail.startsWith('->')) sig += ` ${retTail}`
    if (sig.length > 140) sig = sig.slice(0, 137) + '...'

    // Look for an immediate docstring on the next non-blank line
    let doc = ''
    for (let d = j + 1; d < Math.min(lines.length, j + 5); d++) {
      const trimmed = lines[d].trim()
      if (!trimmed) continue
      const q = trimmed.startsWith('"""') ? '"""' : trimmed.startsWith("'''") ? "'''" : null
      if (!q) break
      let body = trimmed.slice(3)
      const endSame = body.indexOf(q)
      if (endSame >= 0) {
        doc = body.slice(0, endSame).trim()
      } else {
        if (body.trim()) {
          doc = body.trim()
        } else if (d + 1 < lines.length) {
          doc = lines[d + 1].trim().replace(/"""|'''/g, '').trim()
        }
      }
      break
    }
    if (doc.length > 160) doc = doc.slice(0, 157) + '...'
    results.set(name, [name, sig, doc])
  }
  return results
}

// 1. vspkit public exports (vk.*)
const vspkitSrc = readText('vspkit.py')
const vkExported = new Set()
const importRe = /from\s+vspkit_[a-z_]+\s+import\s+\(([\s\S]*?)\)|from\s+vspkit_[a-z_]+\s+import\s+([^\n]+)/g
for (const m of vspkitSrc.matchAll(importRe)) {
  const block = (m[1] ?? m[2] ?? '').replace(/#[^\n]*/g, '')
  for (const tok of block.split(/[,\s]+/)) {
    const clean = tok.trim()
    if (clean && !clean.startsWith('_') && /^[A-Za-z][A-Za-z0-9_]*$/.test(clean)) {
      vkExported.add(clean)
    }
  }
}
for (const name of extractPyDefs(vspkitSrc).keys()) {
  vkExported.add(name)
}

const checkMode = process.argv.includes('--check')

const vkAllDefs = new Map()
const vkAliases = new Map()
for (const file of fs.readdirSync(pyDir)) {
  if (!/^vspkit.*\.py$/.test(file)) continue
  const src = readText(file)
  for (const [name, entry] of extractPyDefs(src)) {
    vkAllDefs.set(name, entry)
  }
  for (const line of src.split(/\r?\n/)) {
    const aliasMatch = /^([A-Za-z][A-Za-z0-9_]*)\s*=\s*([A-Za-z][A-Za-z0-9_]*)\s*(?:#.*)?$/.exec(line)
    if (!aliasMatch) continue
    const [, aliasName, targetName] = aliasMatch
    if (!aliasName.startsWith('_') && !targetName.startsWith('_')) {
      vkAliases.set(aliasName, targetName)
    }
  }
}

for (const [aliasName, targetName] of vkAliases) {
  if (vkAllDefs.has(aliasName)) continue
  let resolved = targetName
  const seen = new Set([aliasName])
  while (!vkAllDefs.has(resolved) && vkAliases.has(resolved) && !seen.has(resolved)) {
    seen.add(resolved)
    resolved = vkAliases.get(resolved)
  }
  const targetEntry = vkAllDefs.get(resolved)
  if (targetEntry) {
    vkAllDefs.set(aliasName, [aliasName, targetEntry[1], targetEntry[2]])
  }
}

const vkItems = [...vkExported]
  .filter((name) => vkAllDefs.has(name))
  .sort((a, b) => a.localeCompare(b))
  .map((name) => vkAllDefs.get(name))

// 2. openvsp live facade + generated native table (vsp.*)
const facadeDefs = extractPyDefs(readText('openvsp_live.py'))
const tableSrc = readText('live_api_table.py')

const shapes = new Map()
const shapesSection = /SHAPES\s*=\s*\{([\s\S]*?)\n\}/.exec(tableSrc)?.[1] ?? ''
for (const m of shapesSection.matchAll(/'([^']+)':\s*\(\(([^)]*)\),\s*'([^']+)'\)/g)) {
  const [, code, rawParams, ret] = m
  const params = [...rawParams.matchAll(/'([^']+)'/g)].map((p) => p[1])
  shapes.set(code, { params, ret })
}

const vspMap = new Map(facadeDefs)
const fnSection = /FUNCTIONS\s*=\s*\{([\s\S]*?)\n\}/.exec(tableSrc)?.[1] ?? ''
for (const m of fnSection.matchAll(/'([A-Za-z][A-Za-z0-9_]*)':\s*'([^']+)'/g)) {
  const [, name, shapeCode] = m
  if (vspMap.has(name)) continue
  const shape = shapes.get(shapeCode)
  const sig = shape
    ? `(${shape.params.join(', ')}) -> ${shape.ret}`
    : '()'
  vspMap.set(name, [name, sig, 'Native OpenVSP API'])
}

const vspItems = [...vspMap.values()].sort((a, b) => a[0].localeCompare(b[0]))

// 3. OpenVSP enums (vsp.EXPORT_STEP, vsp.XS_FOUR_SERIES, ...)
const enumSrc = readText('enum_table.py')
const enumSection = /ENUMS\s*=\s*\{([\s\S]*?)\n\}/.exec(enumSrc)?.[1] ?? ''
const enumItems = []
for (const m of enumSection.matchAll(/'([A-Z][A-Z0-9_]*)':\s*(-?\d+)/g)) {
  enumItems.push([m[1], Number(m[2])])
}
enumItems.sort((a, b) => a[0].localeCompare(b[0]))

const header = `// Generated by scripts/build/gen-python-completions.mjs — do not hand edit.
// Provides autocomplete and hover signature metadata for vspkit (vk) and openvsp (vsp).

export type ApiCompletionEntry = readonly [name: string, signature: string, doc: string]
export type EnumCompletionEntry = readonly [name: string, value: number]

export const VK_API: readonly ApiCompletionEntry[] = ${JSON.stringify(vkItems)}

export const VSP_API: readonly ApiCompletionEntry[] = ${JSON.stringify(vspItems)}

export const VSP_ENUMS: readonly EnumCompletionEntry[] = ${JSON.stringify(enumItems)}
`

const prev = fs.existsSync(outFile) ? fs.readFileSync(outFile, 'utf8') : ''
if (checkMode) {
  if (prev !== header) {
    console.error(
      `gen-python-completions: ${path.relative(frontendDir, outFile)} is stale. Run \`node scripts/build/gen-python-completions.mjs\`.`,
    )
    process.exit(1)
  }
  console.log(
    `gen-python-completions --check passed: ${vkItems.length} vspkit, ${vspItems.length} openvsp functions, ${enumItems.length} enums`,
  )
} else {
  if (prev !== header) {
    fs.writeFileSync(outFile, header, 'utf8')
  }
  console.log(
    `gen-python-completions: ${vkItems.length} vspkit, ${vspItems.length} openvsp functions, ${enumItems.length} enums -> ${path.relative(frontendDir, outFile)}`,
  )
}
