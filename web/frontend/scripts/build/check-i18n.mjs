#!/usr/bin/env node
/**
 * E2 Global i18n Consolidation Gate:
 * - Auto-discovers all *En.ts / *Zh.ts domain dictionary pairs under src/i18n/dicts/.
 * - Verifies 100% EN/ZH key parity, placeholder parity, non-empty values, and zero duplicates.
 * - Forbids legacy src/workspace/i18n.ts and direct imports of strings_en / strings_zh / dicts/*.
 * - Forbids stray CJK literals, ad-hoc zh ? ternaries, l(cn, en) helpers, and static {zh, en} / *Zh+*En tables
 *   anywhere in production src/ outside src/i18n/.
 * - Statically verifies literal keys & {placeholder} arguments passed to t / translate / tSearch / deferredMessage.
 * - On full scans, fails if any EN/ZH dictionary key is unused across production src/.
 *
 * Optional CLI filter: pass one or more relative paths under web/frontend/src to inspect a subset of files.
 */
import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import ts from 'typescript'

const __dirname = path.dirname(fileURLToPath(import.meta.url))
const FRONTEND_ROOT = path.resolve(__dirname, '../..')
const SRC_ROOT = path.join(FRONTEND_ROOT, 'src')
const DICTS_ROOT = path.join(SRC_ROOT, 'i18n', 'dicts')

const CJK_RE = /[\u4e00-\u9fff]/
const PLACEHOLDER_RE = /\{([A-Za-z0-9_]+)\}/g
const TEMPLATE_DOLLAR_RE = /\$\{[^}]+\}/

const violations = []
function fail(file, line, rule, message) {
  const rel = path.relative(FRONTEND_ROOT, file).replace(/\\/g, '/')
  violations.push(`${rel}${line ? `:${line}` : ''} [${rule}] ${message}`)
}

function lineOf(sf, node) {
  return sf.getLineAndCharacterOfPosition(node.getStart(sf)).line + 1
}

function discoverDomains() {
  const enDomains = new Set()
  const zhDomains = new Set()
  for (const entry of fs.readdirSync(DICTS_ROOT, { withFileTypes: true })) {
    if (!entry.isFile() || !entry.name.endsWith('.ts')) continue
    const full = path.join(DICTS_ROOT, entry.name)
    if (entry.name.endsWith('En.ts')) {
      enDomains.add(entry.name.slice(0, -'En.ts'.length))
    } else if (entry.name.endsWith('Zh.ts')) {
      zhDomains.add(entry.name.slice(0, -'Zh.ts'.length))
    } else {
      fail(full, 0, 'dict-unexpected-file', `Unexpected file in src/i18n/dicts/: expected *En.ts or *Zh.ts`)
    }
  }
  const domains = [...new Set([...enDomains, ...zhDomains])].sort()
  if (domains.length === 0) {
    fail(DICTS_ROOT, 0, 'dict-empty-dir', 'No *En.ts / *Zh.ts dictionary files discovered')
  }
  return domains
}

function extractStringDict(filePath) {
  if (!fs.existsSync(filePath)) {
    fail(filePath, 0, 'dict-missing', 'Dictionary file is missing')
    return { entries: new Map(), duplicateKeys: [] }
  }
  const source = fs.readFileSync(filePath, 'utf8')
  const sf = ts.createSourceFile(filePath, source, ts.ScriptTarget.Latest, true, ts.ScriptKind.TS)
  const entries = new Map()
  const duplicateKeys = []

  function visit(node) {
    if (ts.isVariableDeclaration(node) && node.initializer) {
      let expr = node.initializer
      while (ts.isAsExpression(expr) || ts.isSatisfiesExpression(expr) || ts.isParenthesizedExpression(expr)) {
        expr = expr.expression
      }
      if (ts.isObjectLiteralExpression(expr)) {
        for (const prop of expr.properties) {
          if (!ts.isPropertyAssignment(prop)) continue
          let key = null
          if (ts.isStringLiteral(prop.name) || ts.isNoSubstitutionTemplateLiteral(prop.name) || ts.isIdentifier(prop.name)) {
            key = prop.name.text
          }
          if (key === null) continue
          let val = null
          if (ts.isStringLiteral(prop.initializer) || ts.isNoSubstitutionTemplateLiteral(prop.initializer)) {
            val = prop.initializer.text
          } else {
            fail(filePath, lineOf(sf, prop.initializer), 'dict-nonliteral', `Dictionary value for "${key}" must be a static string literal`)
            continue
          }
          if (entries.has(key)) {
            duplicateKeys.push({ key, line: lineOf(sf, prop) })
          }
          entries.set(key, { value: val, line: lineOf(sf, prop) })
        }
      }
    }
    ts.forEachChild(node, visit)
  }
  visit(sf)
  return { entries, duplicateKeys }
}

function placeholdersOf(text) {
  const set = new Set()
  let m
  PLACEHOLDER_RE.lastIndex = 0
  while ((m = PLACEHOLDER_RE.exec(text)) !== null) set.add(m[1])
  return set
}

// 1. Auto-discover and validate all domain dictionary pairs
const DOMAINS = discoverDomains()
const allEn = new Map()
const keyOwner = new Map()
const keyLocation = new Map()

const EN_CJK_ALLOWLIST = new Set(['settings.lang.zh', 'menu.language', 'menu.langBadge'])

for (const domain of DOMAINS) {
  const enFile = path.join(DICTS_ROOT, `${domain}En.ts`)
  const zhFile = path.join(DICTS_ROOT, `${domain}Zh.ts`)
  const en = extractStringDict(enFile)
  const zh = extractStringDict(zhFile)

  for (const dup of en.duplicateKeys) {
    fail(enFile, dup.line, 'dict-duplicate', `Duplicate key "${dup.key}" within ${domain}En.ts`)
  }
  for (const dup of zh.duplicateKeys) {
    fail(zhFile, dup.line, 'dict-duplicate', `Duplicate key "${dup.key}" within ${domain}Zh.ts`)
  }

  for (const [key, info] of en.entries) {
    if (keyOwner.has(key)) {
      fail(enFile, info.line, 'dict-cross-dup', `Key "${key}" already defined in ${keyOwner.get(key)}`)
    } else {
      keyOwner.set(key, `${domain}En.ts`)
      keyLocation.set(key, { file: enFile, line: info.line })
    }
    allEn.set(key, info.value)

    if (!info.value.trim()) {
      fail(enFile, info.line, 'dict-empty', `Empty EN translation for "${key}"`)
    }
    if (CJK_RE.test(info.value) && !EN_CJK_ALLOWLIST.has(key)) {
      fail(enFile, info.line, 'dict-en-cjk', `Unexpected CJK character in EN key "${key}" (possible EN/ZH swap)`)
    }
    if (TEMPLATE_DOLLAR_RE.test(info.value)) {
      fail(enFile, info.line, 'dict-template-syntax', `Use {name} placeholders, not \${...}, in EN "${key}"`)
    }
    const zhInfo = zh.entries.get(key)
    if (!zhInfo) {
      fail(zhFile, 0, 'dict-missing-zh', `Missing ZH key "${key}" defined in ${domain}En.ts:${info.line}`)
      continue
    }
    if (!zhInfo.value.trim()) {
      fail(zhFile, zhInfo.line, 'dict-empty', `Empty ZH translation for "${key}"`)
    }
    if (TEMPLATE_DOLLAR_RE.test(zhInfo.value)) {
      fail(zhFile, zhInfo.line, 'dict-template-syntax', `Use {name} placeholders, not \${...}, in ZH "${key}"`)
    }
    const enPh = [...placeholdersOf(info.value)].sort().join(',')
    const zhPh = [...placeholdersOf(zhInfo.value)].sort().join(',')
    if (enPh !== zhPh) {
      fail(
        zhFile,
        zhInfo.line,
        'dict-placeholder-mismatch',
        `Placeholder mismatch for "${key}": EN={${enPh}} vs ZH={${zhPh}}`,
      )
    }
  }

  for (const [key, info] of zh.entries) {
    if (!en.entries.has(key)) {
      fail(zhFile, info.line, 'dict-extra-zh', `ZH key "${key}" has no matching EN entry in ${domain}En.ts`)
    }
  }
}

// 2. Forbid legacy workspace/i18n.ts
const cliFilters = process.argv.slice(2).map((arg) => path.resolve(FRONTEND_ROOT, arg))
const legacyWorkspaceI18n = path.join(SRC_ROOT, 'workspace', 'i18n.ts')
if (cliFilters.length === 0 && fs.existsSync(legacyWorkspaceI18n)) {
  fail(legacyWorkspaceI18n, 0, 'legacy-workspace-i18n', 'Legacy src/workspace/i18n.ts must be deleted')
}

// 3. Collect target production files outside src/i18n/
function collectFiles(dir, out = []) {
  for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
    const full = path.join(dir, entry.name)
    if (entry.isDirectory()) {
      if (full === path.join(SRC_ROOT, 'i18n')) continue
      collectFiles(full, out)
    } else if (/\.(ts|tsx)$/.test(entry.name) && !/\.test\./.test(entry.name) && !entry.name.endsWith('.generated.ts') && !entry.name.endsWith('.d.ts')) {
      out.push(full)
    }
  }
  return out
}

const files = cliFilters.length > 0
  ? cliFilters.flatMap((target) => {
      if (!fs.existsSync(target)) return []
      return fs.statSync(target).isDirectory() ? collectFiles(target) : [target]
    })
  : collectFiles(SRC_ROOT)

function isAllowedLocaleToggleTernary(cond, whenTrue, whenFalse) {
  if (!ts.isStringLiteral(whenTrue) || !ts.isStringLiteral(whenFalse)) return false
  const a = whenTrue.text
  const b = whenFalse.text
  // Switching locale value ('en' / 'zh') or BCP-47 lang tags ('zh-CN' / 'en' / 'en-US')
  if ((a === 'en' && b === 'zh') || (a === 'zh' && b === 'en')) return true
  if ((a === 'zh-CN' && (b === 'en' || b === 'en-US')) || ((a === 'en' || a === 'en-US') && b === 'zh-CN')) return true
  return false
}

function isLocaleCondition(expr) {
  let node = expr
  while (ts.isParenthesizedExpression(node)) node = node.expression
  if (ts.isPrefixUnaryExpression(node) && node.operator === ts.SyntaxKind.ExclamationToken) {
    return isLocaleCondition(node.operand)
  }
  if (ts.isIdentifier(node) && (node.text === 'zh' || node.text === 'isZh')) {
    return true
  }
  if (ts.isBinaryExpression(node) && (
    node.operatorToken.kind === ts.SyntaxKind.EqualsEqualsEqualsToken ||
    node.operatorToken.kind === ts.SyntaxKind.ExclamationEqualsEqualsToken
  )) {
    const leftText = node.left.getText()
    const rightText = node.right.getText()
    const checkSide = (a, b) =>
      (/(?:^|\.)locale$/.test(a) || a === 'lang') && (b === "'zh'" || b === '"zh"' || b === "'en'" || b === '"en"')
    if (checkSide(leftText, rightText) || checkSide(rightText, leftText)) return true
  }
  return false
}

const usedKeys = new Set()
const dynamicPrefixes = new Set()

for (const filePath of files) {
  if (filePath.startsWith(path.join(SRC_ROOT, 'i18n') + path.sep)) continue
  const source = fs.readFileSync(filePath, 'utf8')
  const sf = ts.createSourceFile(
    filePath,
    source,
    ts.ScriptTarget.Latest,
    true,
    filePath.endsWith('.tsx') ? ts.ScriptKind.TSX : ts.ScriptKind.TS,
  )

  function visit(node) {
    // Track statically referenced dictionary keys (direct calls, labelKey/titleKey maps, etc.)
    if (ts.isStringLiteral(node) || ts.isNoSubstitutionTemplateLiteral(node)) {
      if (allEn.has(node.text)) usedKeys.add(node.text)
    }

    // Rule A: Forbidden imports
    if (ts.isImportDeclaration(node) && ts.isStringLiteral(node.moduleSpecifier)) {
      const spec = node.moduleSpecifier.text
      if (/(?:^|\/)workspace\/i18n(?:\.ts)?$/.test(spec) || (filePath.includes(`${path.sep}workspace${path.sep}`) && spec === './i18n')) {
        fail(filePath, lineOf(sf, node), 'forbidden-import', `Remove legacy workspace i18n import "${spec}"`)
      }
      if (/i18n\/(?:strings_en|strings_zh|dicts\/)/.test(spec)) {
        fail(filePath, lineOf(sf, node), 'direct-dict-import', `Import helpers from src/i18n instead of "${spec}"`)
      }
    }

    // Rule B: Stray CJK characters in string / template / JSX text literals
    if (
      ts.isStringLiteral(node) ||
      ts.isNoSubstitutionTemplateLiteral(node) ||
      ts.isTemplateHead(node) ||
      ts.isTemplateMiddle(node) ||
      ts.isTemplateTail(node) ||
      ts.isJsxText(node)
    ) {
      if (CJK_RE.test(node.text)) {
        const preview = node.text.trim().replace(/\s+/g, ' ').slice(0, 48)
        fail(filePath, lineOf(sf, node), 'stray-cjk', `Move CJK literal into src/i18n/dicts/: "${preview}"`)
      }
    }

    // Rule C: Ad-hoc zh ? ... : ... UI ternaries and const l = (a, b) => ...
    if (ts.isConditionalExpression(node)) {
      if (isLocaleCondition(node.condition) && !isAllowedLocaleToggleTernary(node.condition, node.whenTrue, node.whenFalse)) {
        fail(filePath, lineOf(sf, node), 'locale-ternary', 'Replace inline locale ternary with t()/translate() dictionary key')
      }
    }
    if (
      ts.isVariableDeclaration(node) &&
      ts.isIdentifier(node.name) &&
      node.name.text === 'l' &&
      node.initializer &&
      (ts.isArrowFunction(node.initializer) || ts.isFunctionExpression(node.initializer)) &&
      node.initializer.parameters.length === 2
    ) {
      fail(filePath, lineOf(sf, node), 'adhoc-l-helper', 'Remove ad-hoc l(cn, en) helper and use useT()/translate()')
    }

    // Rule D: Static { zh, en } or paired *Zh / *En properties in object literals
    if (ts.isObjectLiteralExpression(node)) {
      const propNames = new Set()
      for (const p of node.properties) {
        if ((ts.isPropertyAssignment(p) || ts.isShorthandPropertyAssignment(p)) && ts.isIdentifier(p.name)) {
          propNames.add(p.name.text)
        }
      }
      if (propNames.has('zh') && propNames.has('en')) {
        const zhProp = node.properties.find(
          (p) => ts.isPropertyAssignment(p) && ts.isIdentifier(p.name) && p.name.text === 'zh',
        )
        const enProp = node.properties.find(
          (p) => ts.isPropertyAssignment(p) && ts.isIdentifier(p.name) && p.name.text === 'en',
        )
        if (zhProp && enProp && ts.isStringLiteral(zhProp.initializer) && ts.isStringLiteral(enProp.initializer)) {
          fail(filePath, lineOf(sf, node), 'static-bilingual-obj', 'Replace static { zh, en } object with i18n dictionary keys')
        }
      }
      for (const name of propNames) {
        if (name.endsWith('Zh') && name.length > 2 && propNames.has(`${name.slice(0, -2)}En`)) {
          fail(filePath, lineOf(sf, node), 'static-bilingual-props', `Replace paired ${name}/${name.slice(0, -2)}En properties with i18n key`)
        }
      }
    }

    // Rule E: Static verification of t / translate / tSearch / deferredMessage calls
    if (ts.isCallExpression(node) && ts.isIdentifier(node.expression)) {
      const fn = node.expression.text
      if ((fn === 't' || fn === 'translate' || fn === 'tSearch' || fn === 'deferredMessage') && node.arguments.length >= 1) {
        const first = node.arguments[0]
        if (ts.isTemplateExpression(first) && first.head.text.includes('.')) {
          dynamicPrefixes.add(first.head.text)
        } else if (ts.isStringLiteral(first) || ts.isNoSubstitutionTemplateLiteral(first)) {
          const key = first.text
          if (!allEn.has(key)) {
            fail(filePath, lineOf(sf, first), 'unknown-i18n-key', `Unknown i18n key "${key}"`)
          } else if (fn !== 'tSearch') {
            const expected = placeholdersOf(allEn.get(key))
            if (expected.size > 0) {
              const second = node.arguments[1]
              const isMissing =
                !second ||
                (ts.isIdentifier(second) && second.text === 'undefined') ||
                second.kind === ts.SyntaxKind.NullKeyword
              if (isMissing) {
                fail(
                  filePath,
                  lineOf(sf, node),
                  'missing-i18n-params',
                  `Key "${key}" requires params {${[...expected].join(', ')}}`,
                )
              } else if (ts.isObjectLiteralExpression(second) && !second.properties.some((p) => ts.isSpreadAssignment(p))) {
                const provided = new Set()
                for (const p of second.properties) {
                  if ((ts.isPropertyAssignment(p) || ts.isShorthandPropertyAssignment(p)) && (ts.isIdentifier(p.name) || ts.isStringLiteral(p.name))) {
                    provided.add(p.name.text)
                  }
                }
                for (const req of expected) {
                  if (!provided.has(req)) {
                    fail(
                      filePath,
                      lineOf(sf, second),
                      'missing-i18n-param',
                      `Key "${key}" is missing required placeholder param "{${req}}"`,
                    )
                  }
                }
              }
            }
          }
        }
      }
    }

    ts.forEachChild(node, visit)
  }

  visit(sf)
}

// 4. On full scans, reject orphaned/unused i18n keys
if (cliFilters.length === 0) {
  const prefixList = [...dynamicPrefixes]
  for (const key of allEn.keys()) {
    if (usedKeys.has(key)) continue
    if (prefixList.some((prefix) => key.startsWith(prefix))) continue
    const loc = keyLocation.get(key)
    fail(loc?.file ?? DICTS_ROOT, loc?.line ?? 0, 'unused-i18n-key', `Unused i18n key "${key}" has no production reference`)
  }
}

if (violations.length > 0) {
  console.error(`check-i18n failed with ${violations.length} violation(s):`)
  for (const v of violations.slice(0, 120)) console.error(`  ${v}`)
  if (violations.length > 120) console.error(`  ... and ${violations.length - 120} more`)
  process.exit(1)
}

const unusedSuffix = cliFilters.length === 0 ? ' (0 unused keys)' : ' (partial scan; unused-key check skipped)'
console.log(`check-i18n passed: ${allEn.size} EN/ZH keys across ${DOMAINS.length} domains; ${files.length} production files verified${unusedSuffix}.`)
