import { describe, expect, it } from 'vitest'
import geoRaw from '../../public/data/adm_dong_20260701.geojson?raw'
import { INITIAL_FORM, PRESET_DESTINATIONS, toRequest } from '../lib/form'
import { COMMUTES } from './fixtures'
import { createMockRecommend, recommendNow, VALIDATION_ERROR_FIXTURE } from './mockClient'
import { LINE_IDS, type AreaRequest } from './types'

// 계약 모양(봉투)을 보는 테스트는 recommendNow를 쓴다. 화면이 받는 결과(AreaResult)는 아래 'mock client results'에서 본다.
const recommend = async (req: AreaRequest) => recommendNow(req)
const geojson = JSON.parse(geoRaw) as { features: { properties: { adm_cd10: string; name: string } }[] }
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
  area_band: '33to60',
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
      Math.max(...commuteHeavy.data.areas.map((a) => a.breakdown.commute ?? 0)),
    )
  })

  it('scales rent for larger area bands', async () => {
    const budget = { max_deposit: 9000, max_rent: 300 }
    const [small, mid, large] = await Promise.all(
      (['le33', '33to60', 'gt60'] as const).map((area_band) => recommend({ ...P2, budget, area_band })),
    )
    if (!small.success || !mid.success || !large.success) throw new Error('expected success')
    const first = small.data.areas[0]
    const [m, l] = [mid, large].map((r) => r.data.areas.find((a) => a.adm_cd10 === first.adm_cd10)!)
    expect(m.rent.median_rent).toBeGreaterThan(first.rent.median_rent)
    expect(l.rent.median_rent).toBeGreaterThan(m.rent.median_rent)
    expect(l.rent.median_deposit).toBeGreaterThan(m.rent.median_deposit)
  })

  // 예산·통근 조건을 풀어 목적지별 통근표의 모든 동을 받는다.
  const everyArea = (req: AreaRequest) => {
    const res = recommendNow({ ...req, budget: { max_deposit: 50_000, max_rent: 500 }, max_commute_min: 90, limit: 50 })
    if (!res.success) throw new Error('expected success')
    return res.data.areas
  }

  it.each([
    ['P1', P1, 0],
    ['P2', P2, 1],
    ['P3', P3, 2],
  ] as const)('derives every %s commute from its route legs', (_, req, i) => {
    const areas = everyArea(req)
    expect(areas).toHaveLength(Object.keys(COMMUTES[i]).length)
    expect(areas.some((a) => a.commute.mode === 'walk_only')).toBe(true)
    for (const a of areas) {
      const { minutes, transfers, mode, legs } = a.commute
      expect(minutes).toBe(legs.reduce((s, l) => s + l.minutes, 0))
      expect(transfers).toBe(legs.filter((l) => l.mode === 'transfer').length)
      expect(LINE_IDS).toEqual(expect.arrayContaining(a.nearest_station.lines))
      if (mode === 'walk_only') {
        expect(legs).toEqual([{ mode: 'walk', minutes }])
        expect(a.reason.text).toContain(`목적지까지 걸어서 ${minutes}분`)
      } else {
        expect(mode).toBe('subway')
        expect(legs[0]).toMatchObject({ mode: 'walk', minutes: a.nearest_station.walk_min })
        expect(a.reason.text).toContain(`목적지까지 지하철로 ${minutes}분(환승 ${transfers}회)`)
      }
    }
  })

  it('flags only the dongs whose nearest station is over 1km away', () => {
    const far = [P1, P2, P3].flatMap(everyArea).filter((a) => a.nearest_station.far_from_station)
    expect(new Set(far.map((a) => a.name))).toEqual(new Set(['관악구 난곡동', '강동구 강일동']))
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

  it('normalizes weights that do not sum to 100 and rejects all zero, like the API', async () => {
    const quarter = await recommend({ ...P1, weights: { cost: 10, commute: 10, station: 10, amenity: 10 } })
    const even = await recommend({ ...P1, weights: { cost: 25, commute: 25, station: 25, amenity: 25 } })
    expect(quarter).toEqual(even)
    const zero = await recommend({ ...P1, weights: { cost: 0, commute: 0, station: 0, amenity: 0 } })
    expect(zero).toMatchObject({ success: false, error: { code: 'VALIDATION_ERROR', fields: ['weights'] } })
  })

  it('waits for the delay and can be aborted', async () => {
    const slow = createMockRecommend(1_000)
    const controller = new AbortController()
    const pending = slow(P1, controller.signal)
    controller.abort()
    await expect(pending).rejects.toMatchObject({ name: 'AbortError' })
  })

  it('rejects immediately when the signal is already aborted', async () => {
    await expect(createMockRecommend(0)(P1, AbortSignal.abort())).rejects.toMatchObject({ name: 'AbortError' })
  })
})

describe('mock client results', () => {
  it('hands the screen the same result shape as the real client', async () => {
    const body = recommendNow(P1)
    if (!body.success) throw new Error('expected success')
    expect(await createMockRecommend(0)(P1)).toEqual({ ok: true, areas: body.data.areas, meta: body.meta })
  })

  it('reports its input errors as a 422 validation error', async () => {
    expect(await createMockRecommend(0)({ ...P1, destination: { lat: 35.1, lng: 129.0 } })).toEqual({
      ok: false,
      error: { kind: 'validation', status: 422, ...VALIDATION_ERROR_FIXTURE.error, fields: ['destination'] },
    })
  })
})

describe('mock scoring with unknown factors (S4)', () => {
  const LABELS = { station: '교통', amenity: '생활편의' } as const
  const wide = { budget: { max_deposit: 50_000, max_rent: 500 }, max_commute_min: 90, limit: 20 }

  it('counts an unknown station or amenity score as 50 over the full weight sum and says so in the reason', () => {
    const weights = { cost: 10, commute: 20, station: 30, amenity: 40 }
    const areas = [P1, P2, P3].flatMap((req) => {
      const res = recommendNow({ ...req, ...wide, weights })
      if (!res.success) throw new Error('expected success')
      return res.data.areas
    })
    const unknown = areas.filter((a) => a.breakdown.station === null || a.breakdown.amenity === null)
    expect(unknown.length).toBeGreaterThan(0)
    for (const a of areas) {
      const b = a.breakdown
      const sum = b.cost * 10 + b.commute * 20 + (b.station ?? 50) * 30 + (b.amenity ?? 50) * 40
      expect(a.score).toBeCloseTo(sum / 100, 1)
      const missing = (['station', 'amenity'] as const).filter((k) => b[k] === null).map((k) => LABELS[k])
      if (missing.length)
        expect(a.reason.text).toContain(`${missing.join('·')} 점수 자료가 없어 총점에서 중간값(50)으로 계산했습니다.`)
      else expect(a.reason.text).not.toContain('중간값')
    }
  })
})
