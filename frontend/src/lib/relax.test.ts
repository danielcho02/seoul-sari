import { describe, expect, it, vi } from 'vitest'
import { countCandidates } from '../api/mockClient'
import { INITIAL_FORM, PRESET_DESTINATIONS, type FormValues } from './form'
import { suggestRelaxations } from './relax'

const P1: FormValues = { ...INITIAL_FORM, destination: PRESET_DESTINATIONS[0] }

describe('suggestRelaxations', () => {
  it('lists one-tap relaxations that add candidates, most first, at most three', () => {
    // 월세 45만이면 대학동·난곡동·신림동 3곳뿐이다.
    const tight = { ...P1, maxRent: '45' }
    const got = suggestRelaxations(tight, 3, countCandidates)
    expect(got.map((s) => [s.label, s.count])).toEqual([
      ['월세 +10만', 8],
      ['월세 +10만 · 통근 +10분', 8],
    ])
    expect(got[0].values.maxRent).toBe('55')
    expect(got[0].values.maxCommute).toBe('40')
  })

  it('suggests longer commutes when commute binds', () => {
    // 통근 20분이면 청룡·행운·낙성대·서원·남현 5곳, 월세도 10만 올리면 사당1동까지 6곳.
    const got = suggestRelaxations({ ...P1, maxCommute: '10' }, 0, countCandidates)
    expect(got.map((s) => [s.label, s.count])).toEqual([
      ['월세 +10만 · 통근 +10분', 6],
      ['통근 +10분', 5],
    ])
    expect(got[1].values.maxCommute).toBe('20')
  })

  it('skips relaxations that would break validation or add nothing', () => {
    const count = vi.fn(() => 0)
    expect(suggestRelaxations({ ...P1, maxRent: '500', maxCommute: '90' }, 0, count)).toEqual([])
    expect(suggestRelaxations({ ...P1, destination: null }, 0, count)).toEqual([])
  })
})
