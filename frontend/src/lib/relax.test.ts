import { describe, expect, it, vi } from 'vitest'
import { countCandidates } from '../api/mockClient'
import { INITIAL_FORM, PRESET_DESTINATIONS, toRequest, type FormValues } from './form'
import { suggestRelaxations } from './relax'

const P1: FormValues = { ...INITIAL_FORM, destination: PRESET_DESTINATIONS[0] }

describe('suggestRelaxations', () => {
  it('lists one-tap relaxations that add candidates, most first, at most three', async () => {
    // 월세 45만이면 대학동·난곡동·신림동 3곳뿐이다.
    const tight = { ...P1, maxRent: '45' }
    const got = await suggestRelaxations(tight, 3, countCandidates)
    expect(got.map((s) => [s.label, s.count])).toEqual([
      ['월세 +10만', 8],
      ['월세 +10만 · 통근 +10분', 8],
    ])
    expect(got[0].values.maxRent).toBe('55')
    expect(got[0].values.maxCommute).toBe('40')
  })

  it('suggests longer commutes when commute binds', async () => {
    // 통근 20분이면 청룡·행운·낙성대·서원·남현 5곳, 월세도 10만 올리면 사당1동까지 6곳.
    const got = await suggestRelaxations({ ...P1, maxCommute: '10' }, 0, countCandidates)
    expect(got.map((s) => [s.label, s.count])).toEqual([
      ['월세 +10만 · 통근 +10분', 6],
      ['통근 +10분', 5],
    ])
    expect(got[1].values.maxCommute).toBe('20')
  })

  it('skips relaxations that would break validation or add nothing', async () => {
    const count = vi.fn(async () => 0)
    expect(await suggestRelaxations({ ...P1, maxRent: '500', maxCommute: '90' }, 0, count)).toEqual([])
    expect(await suggestRelaxations({ ...P1, destination: null }, 0, count)).toEqual([])
  })

  it('drops a chip whose count failed instead of showing it as 0 or a guess', async () => {
    const count = vi.fn(async (req: { max_commute_min: number }) => {
      if (req.max_commute_min === 20) throw new Error('503')
      return 7
    })
    const got = await suggestRelaxations({ ...P1, maxCommute: '10' }, 0, count)
    expect(got.map((s) => s.label)).not.toContain('통근 +10분')
    expect(got.map((s) => s.label)).toContain('월세 +10만')
  })

  it('passes the abort signal to every count', async () => {
    const controller = new AbortController()
    const count = vi.fn(async () => 9)
    await suggestRelaxations({ ...P1, maxCommute: '10' }, 0, count, controller.signal)
    for (const call of count.mock.calls as unknown as [unknown, AbortSignal][]) expect(call[1]).toBe(controller.signal)
  })

  it('makes the mock count reject on an invalid request instead of returning 0', async () => {
    await expect(countCandidates({ ...toRequest(P1), weights: { cost: 0, commute: 0, station: 0, amenity: 0 } })).rejects.toThrow()
  })
})
