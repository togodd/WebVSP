import { expect, test } from 'vitest'
import { utf8ByteLength } from '../../lib/packet'
import { normalizeParmDiff, serializeManualEditDiffForWire } from './contractAdapter'

const direct = { parm_id: 'span', parm: 'Span', old: 15, val: 16 }
const link = { parameter_ref: 'tail', name: 'Span', link: 'tail sizing', previous: 5, value: 6, source: 'link_cascade' }

test('explicit edits and measured cascade coexist', () => {
  expect(normalizeParmDiff({ parm_diff: [direct], adv_link_readback: [link] })).toMatchObject([
    { parm_id: 'span', source: 'direct' }, { parm_id: 'tail', source: 'link_cascade', link: 'tail sizing' },
  ])
})

test('conflicting reports for the same parameter do not assign a source', () => {
  expect(normalizeParmDiff({ parm_diff: [{ ...direct, parm_id: 'tail' }], adv_link_readback: [link] }))
    .toMatchObject([{ parm_id: 'tail', source: 'unknown' }])
})

test('link membership or unchanged samples do not imply a measured cascade', () => {
  expect(normalizeParmDiff({ adv_link_readback: [
    { ...link, previous: undefined }, { ...link, value: 5 }, { ...link, source: 'unknown' },
  ] })).toMatchObject([{ parm_id: 'tail', source: 'unknown' }])
})

test('serializeManualEditDiffForWire enforces the 440-byte headroom cap before Python float serialization', () => {
  const diff = serializeManualEditDiffForWire({
    from_rev: 1,
    to_rev: 2,
    changed_parms: Array.from({ length: 10 }, (_, idx) => ({
      geom_id: `GEOM_${idx}`,
      geom_name: `MainWing_${idx}`,
      group: 'XSec_1',
      parm: `Span_${idx}`,
      old: 10 + idx,
      val: 20 + idx,
    })),
  })
  expect(diff).toBeDefined()
  expect(utf8ByteLength(JSON.stringify(diff))).toBeLessThanOrEqual(440)
  expect(diff?.truncated).toBeGreaterThan(0)
})
