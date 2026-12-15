import { expect, test } from 'vitest'
import { normalizeParmDiff } from './contractAdapter'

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
