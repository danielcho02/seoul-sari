import { readFileSync } from 'node:fs'
import { describe, expect, it } from 'vitest'
import { INITIAL_FORM, PRESET_DESTINATIONS, toRequest } from '../lib/form'
import { createMockRecommend, VALIDATION_ERROR_FIXTURE } from './mockClient'
import type { AreaRequest } from './types'

const recommend = createMockRecommend(0)
const geojson = JSON.parse(
  readFileSync(new URL('../../public/data/adm_dong_20260701.geojson', import.meta.url), 'utf8'),
) as { features: { properties: { adm_cd10: string; name: string } }[] }
const DONG_NAMES = new Map(geojson.features.map((f) => [f.properties.adm_cd10, f.properties.name]))

// 부록 B 페르소나 입력
const [snu, gangnam, gwanghwamun] = PRESET_DESTINATIONS
const P1 = toRequest({ ...INITIAL_FORM, destination: snu })
const P2: AreaRequest = {
  ...P1,
  destination: { lat: gangnam.lat, lng: gangnam.lng },
  budget: { max_deposit: 3000, max_rent: 80 },
  max_commute_min: 45,
  weights: { cost: 20, commute: 50, station: 20, amenity: 10 },
  area_band: '33_60',
}
const P3: AreaRequest = {
  ...P1,
  destination: { lat: gwanghwamun.lat, lng: gwanghwamun.lng },
  budget: { max_deposit: 2000, max_rent: 70 },
  max_commute_min: 50,
  weights: { cost: 25, commute: 25, station: 25, amenity: 25 },
}

describe('mock recommendAreas', () => {
  it.each([
    ['P1', P1],
    ['P2', P2],
    ['P3', P3],
  ])('returns ranked areas for %s that all satisfy the hard filters', async (_, req) => {
    const res = await recommend(req)
    if (!res.success) throw new Error('expected success')
    const { areas } = res.data
    expect(areas.length).toBeGreaterThanOrEqual(5)
    expect(areas.length).toBeLessThanOrEqual(req.limit)
    expect(areas.map((a) => a.rank)).toEqual(areas.map((_, i) => i + 1))
    for (let i = 1; i < areas.length; i++) expect(areas[i - 1].score).toBeGreaterThanOrEqual(areas[i].score)
    for (const a of areas) {
      expect(a.rent.median_rent).toBeLessThanOrEqual(req.budget.max_rent)
      expect(a.rent.median_deposit).toBeLessThanOrEqual(req.budget.max_deposit)
      expect(a.commute.minutes).toBeLessThanOrEqual(req.max_commute_min)
      // 실제 2026-07-01 행정동 코드와 이름을 쓴다.
      expect(DONG_NAMES.get(a.adm_cd10)).toBe(a.name)
      expect(a.reason.source).toBe('template')
      expect(a.reason.text).toContain(`${a.commute.minutes}분`)
    }
    expect(res.meta.empty_reason).toBeNull()
    expect(res.meta.candidates).toBeGreaterThanOrEqual(areas.length)
  })

  it('weights the score by the requested importance', async () => {
    const costHeavy = await recommend({ ...P1, weights: { cost: 100, commute: 0, station: 0, amenity: 0 } })
    const commuteHeavy = await recommend({ ...P1, weights: { cost: 0, commute: 100, station: 0, amenity: 0 } })
    if (!costHeavy.success || !commuteHeavy.success) throw new Error('expected success')
    expect(costHeavy.data.areas[0].score).toBe(costHeavy.data.areas[0].breakdown.cost)
    expect(commuteHeavy.data.areas[0].breakdown.commute).toBe(
      Math.max(...commuteHeavy.data.areas.map((a) => a.breakdown.commute)),
    )
  })

  it('scales rent for larger area bands', async () => {
    const small = await recommend({ ...P2, budget: { max_deposit: 9000, max_rent: 300 }, area_band: 'le33' })
    const large = await recommend({ ...P2, budget: { max_deposit: 9000, max_rent: 300 }, area_band: 'gt60' })
    if (!small.success || !large.success) throw new Error('expected success')
    const first = small.data.areas[0]
    const same = large.data.areas.find((a) => a.adm_cd10 === first.adm_cd10)
    expect(same?.rent.median_rent).toBeGreaterThan(first.rent.median_rent)
    expect(same?.rent.median_deposit).toBeGreaterThan(first.rent.median_deposit)
  })

  it('respects limit', async () => {
    const res = await recommend({ ...P3, limit: 2 })
    expect(res.success && res.data.areas).toHaveLength(2)
  })

  it.each([
    ['NO_AREA_IN_BUDGET', { ...P1, budget: { max_deposit: 1000, max_rent: 10 } }],
    ['NO_AREA_IN_COMMUTE', { ...P1, max_commute_min: 5 }],
    ['NO_AREA_IN_BOTH', { ...P1, budget: { max_deposit: 0, max_rent: 10 }, max_commute_min: 5 }],
  ] as const)('returns an empty list with %s', async (reason, req) => {
    const res = await recommend(req)
    expect(res).toMatchObject({ success: true, data: { areas: [] }, error: null, meta: { empty_reason: reason } })
  })

  it('returns NO_AREA_IN_BOTH when budget and commute each pass somewhere but never together', async () => {
    // 가장 싼 동은 멀고, 가장 가까운 동은 비싸다.
    const res = await recommend({ ...P1, budget: { max_deposit: 300, max_rent: 40 }, max_commute_min: 12 })
    expect(res).toMatchObject({ success: true, meta: { empty_reason: 'NO_AREA_IN_BOTH' } })
  })

  it('returns the VALIDATION_ERROR envelope for a destination outside Seoul', async () => {
    const res = await recommend({ ...P1, destination: { lat: 35.1, lng: 129.0 } })
    expect(res).toEqual(VALIDATION_ERROR_FIXTURE)
    expect(res).toMatchObject({ success: false, data: null, meta: null, error: { code: 'VALIDATION_ERROR', fields: ['destination'] } })
  })

  it('rejects weights that do not sum to 100 like the API would', async () => {
    const res = await recommend({ ...P1, weights: { cost: 10, commute: 10, station: 10, amenity: 10 } })
    expect(res).toMatchObject({ success: false, error: { code: 'VALIDATION_ERROR', fields: ['weights'] } })
  })

  it('waits for the delay and can be aborted', async () => {
    const slow = createMockRecommend(1_000)
    const controller = new AbortController()
    const pending = slow(P1, controller.signal)
    controller.abort()
    await expect(pending).rejects.toMatchObject({ name: 'AbortError' })
  })

  it('rejects immediately when the signal is already aborted', async () => {
    await expect(recommend(P1, AbortSignal.abort())).rejects.toMatchObject({ name: 'AbortError' })
  })
})
