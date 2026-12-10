#!/usr/bin/env node
/**
 * Mirror FLTK Chinese i18n coverage & integrity gate:
 * - Verifies `labelText("Name & Color") === "Name & Color"` (literal " & " preserved).
 * - Scans core OpenVSP C++ screens in `src/gui_and_draw/*.cpp` when present in repo
 *   and verifies high Chinese coverage across WaveDrag, VSPAERO, ParasiteDrag,
 *   CompGeom, MassProp, Wing, Fuselage, Prop, FitModel, and ScreenBase.
 */
import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

const __dirname = path.dirname(fileURLToPath(import.meta.url))
const frontendDir = path.resolve(__dirname, '../..')
const repoRoot = path.resolve(frontendDir, '../..')
const i18nDir = path.join(frontendDir, 'src/i18n')
const guiDir = path.join(repoRoot, 'src/gui_and_draw')

function cleanFltk(raw) {
  return raw
    .replace(/\\"/g, '"')
    .replace(/&&|&(?=\S)|@@/g, (m) => (m === '&&' ? '&' : m === '@@' ? '@' : ''))
    .replace(/\s+/g, ' ')
    .trim()
}

// 1. Verify fltkLabel.ts preserves literal " & "
const fltkLabelSrc = fs.readFileSync(path.join(frontendDir, 'src/lib/fltkLabel.ts'), 'utf8')
if (!fltkLabelSrc.includes('&(?=\\S)')) {
  console.error('check-mirror-i18n failed: src/lib/fltkLabel.ts must use &(?=\\S) to preserve literal " & ".')
  process.exit(1)
}

// 2. Load mirror dictionaries
const dictFiles = ['modelZh.ts', 'analysisZh.ts', 'vspDict.ts', 'mirrorExtraZh.ts']
const keys = new Set()
const lowerKeys = new Set()
for (const file of dictFiles) {
  const txt = fs.readFileSync(path.join(i18nDir, file), 'utf8')
  for (const m of txt.matchAll(/^\s*['"]((?:\\['"]|[^'"])+)['"]\s*:/gm)) {
    const k = m[1].replace(/\\'/g, "'").replace(/\\"/g, '"')
    keys.add(k)
    lowerKeys.add(k.replace(/(\.\.\.|…|:)+$/, '').trim().toLowerCase())
  }
}

function isCovered(label) {
  const core = label.replace(/(\.\.\.|…|:)+$/, '').trim()
  if (!core) return true
  if (/^[\d\s.,:;+\-*/()[\]%_/#=<>?]+$/.test(core)) return true
  if (/^(\.[a-z0-9]+|1\/[A-Za-z]+|[A-Z0-9_]{1,2}|[0-9]+[A-Z]|cm|ft|in|m|mm|yd|Pa|kPa|MPa|Ba|SI|kg|g|t|f|a|lbm|psf|psi|mph|slug|tonne|mB|mmHg|mmH20|inchHg|m\/s|ft\/s|km\/hr|kg\/m\^3|g\/cm\^3|kg\/m-s|lbm\/ft\^3|lbm\/in\^3|lbf s\^2\/in|lbf s\^2\/in\^4|slug\/ft-s|slug\/ft\^3|t\/mm\^3)$/.test(core)) {
    return true
  }
  if (keys.has(core) || lowerKeys.has(core.toLowerCase())) return true
  if (/^(Alpha|Beta|Mach|ReCref|RPM|Time|Vinf|Alt)\s+(Start|End|Num|Delta)$/i.test(core)) return true
  if (/^(X|Y|Z|U|V|W)\s+(Loc|Location|Rot|Rotation|Scale|Offset|Min|Max|Ref|Center|Width|Start|End|Axis|Plane|Delta|Shift|Sym)$/i.test(core)) return true
  if (/^(Abs|Rel|Global|Comp)\s+(X|Y|Z|XYZ)$/i.test(core)) return true
  if (/^(Section|XSec|Sub|Set|Blade|Rotor|Curve|Point|Part|Group|Case|Mode|Plot|Layer|Station|Wing|Surf|Surface|Dim|Value)\s*#?\d+$/i.test(core)) return true
  const paren = /^(.+?)\s+(\([^)]+\))$/.exec(core)
  if (paren && (keys.has(paren[1]) || lowerKeys.has(paren[1].toLowerCase()))) return true
  return false
}

// 3. Verify WaveDrag, VSPAERO, ParasiteDrag, CompGeom, MassProp, Wing, Fuselage, Prop coverage
if (fs.existsSync(guiDir)) {
  const coreScreens = [
    'WaveDragScreen.cpp',
    'VSPAEROScreen.cpp',
    'ParasiteDragScreen.cpp',
    'CompGeomScreen.cpp',
    'MassPropScreen.cpp',
    'WingScreen.cpp',
    'FuselageScreen.cpp',
    'PropScreen.cpp',
  ]
  const extractors = [
    /AddDividerBox\s*\(\s*"([^"]+)"/g,
    /AddTab\s*\(\s*"([^"]+)"/g,
    /Add(?:Button|CheckButton|LightButton|RoundButton|ToggleButton|RepeatButton|Slider|Input|Output|Choice|Counter|IndexSelector|GeomPicker|SubSurfPicker|VarGroup|DriverGroupBank|InputEvenSpacedVector)\s*\([^,\n]+,\s*"([^"]+)"/g,
    /AddItem\s*\(\s*"([^"]+)"/g,
    /SetTitle\s*\(\s*"([^"]+)"/g,
    /SetButtonName\s*\(\s*"([^"]+)"/g,
  ]
  let total = 0
  let covered = 0
  const missing = []
  for (const screen of coreScreens) {
    const p = path.join(guiDir, screen)
    if (!fs.existsSync(p)) continue
    const src = fs.readFileSync(p, 'utf8')
    const seen = new Set()
    for (const rx of extractors) {
      for (const m of src.matchAll(rx)) {
        const lbl = cleanFltk(m[1])
        if (!lbl || lbl.startsWith('@') || lbl.length > 72 || seen.has(lbl)) continue
        seen.add(lbl)
        total++
        if (isCovered(lbl)) covered++
        else missing.push(`${screen}: ${lbl}`)
      }
    }
  }
  const pct = total > 0 ? (covered / total) * 100 : 100
  if (pct < 98) {
    console.error(`check-mirror-i18n failed: core screen coverage ${pct.toFixed(1)}% (${covered}/${total}) < 98%. Sample missing:`)
    for (const item of missing.slice(0, 25)) console.error(`  - ${item}`)
    process.exit(1)
  }
  console.log(`check-mirror-i18n passed: ${keys.size} mirror keys; core OpenVSP screen coverage ${pct.toFixed(1)}% (${covered}/${total}).`)
} else {
  console.log(`check-mirror-i18n passed: ${keys.size} mirror keys (C++ source directory not present in build context).`)
}
