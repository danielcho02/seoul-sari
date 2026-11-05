import { describe, expect, it } from 'vitest'
import { INITIAL_FORM, PRESET_DESTINATIONS, toBuildingRequest, toRequest } from '../lib/form'
import { createMockRecommendBuildings, recommendBuildingsNow, recommendNow } from './mockClient'
import { FUNNEL_STEPS, type Building, type BuildingDong, type BuildingRequest } from './types'

// S6b 건물 목업(요구 8). 계약 모양은 contract.test.ts가, 여기서는 화면이 그려야 하는 경우가 모두 나오는지와 하드 필터를 본다.
const [snu, gangnam] = PRESET_DESTINATIONS
const P1 = toRequest({ ...INITIAL_FORM, destination: snu })
const codesOf = (req = P1) => {
  const res = recommendNow(req)
  if (!res.success) throw new Error('지역 목업이 실패했다')
  return res.data.areas.map((a) => a.adm_cd10)
}
const P1_BUILDINGS = toBuildingRequest(P1, codesOf(), null)
const WIDE: BuildingRequest = { ...P1_BUILDINGS, budget: { max_deposit: 50_000, max_rent: 500 }, max_commute_min: 90 }

function dongsOf(req: BuildingRequest): BuildingDong[] {
  const res = recommendBuildingsNow(req)
  if (!res.success) throw new Error(`건물 목업이 실패했다: ${res.error.fields.join(',')}`)
  return res.data.dongs
}
const allBuildings = (dongs: BuildingDong[]): Building[] => dongs.flatMap((d) => d.buildings)

describe('mock building fixtures cover every case the screen draws', () => {
  it('has building- and dong-basis commutes, stored and missing coordinates', () => {
    const b = allBuildings(dongsOf(WIDE))
    expect(b.some((x) => x.commute.basis === 'building' && x.location !== null)).toBe(true)
    expect(b.some((x) => x.commute.basis === 'dong' && x.location === null)).toBe(true)
    // 좌표 없는 아파트(OA-15818 매칭 실패)도 있다: 유형만으로 basis를 짐작하면 안 된다.
    expect(b.some((x) => x.type === 'apartment' && x.location === null && x.commute.basis === 'dong')).toBe(true)
    // 저장 좌표는 아파트만(D1).
    expect(b.filter((x) => x.location).every((x) => x.type === 'apartment')).toBe(true)
  })

  it('has small samples, unknown build years and every expected-rent source', () => {
    const b = allBuildings(dongsOf(WIDE))
    expect(b.some((x) => x.recent.small_sample && x.recent.n < 10)).toBe(true)
    expect(b.some((x) => !x.recent.small_sample)).toBe(true)
    expect(b.some((x) => x.build_year === null)).toBe(true)
    expect(new Set(b.map((x) => x.expected.source))).toEqual(new Set(['model', 'baseline', 'recent_median']))
    for (const x of b.filter((x) => x.expected.source === 'recent_median')) expect(x.expected.steps).toHaveLength(1)
  })

  it('has a dong with fewer than 5 candidates, a shortage reason and a funnel', () => {
    const short = dongsOf(P1_BUILDINGS).filter((d) => d.candidates < 5)
    expect(short.length).toBeGreaterThan(0)
    for (const d of short) expect(d.shortage_reason).not.toBeNull()
    expect(dongsOf(P1_BUILDINGS).some((d) => d.candidates >= 5 && d.shortage_reason === null)).toBe(true)
  })

  it('names the build-year step when the build-year floor empties a dong', () => {
    const dongs = dongsOf({ ...WIDE, min_build_year: 2015 })
    expect(dongs.some((d) => d.shortage_reason === 'FEW_IN_BUILD_YEAR')).toBe(true)
  })

  it('names the area-band step for large flats, where only apartments have stats', () => {
    const reasons = dongsOf({ ...WIDE, area_band: 'gt60' }).map((d) => d.shortage_reason)
    // 건물이 원래 3개뿐인 동은 그 앞 단계(FEW_BUILDINGS)에서 이미 모자라다.
    expect(new Set(reasons)).toEqual(new Set(['FEW_IN_AREA_BAND', 'FEW_BUILDINGS']))
  })

  it('says NO_BUILDING_TYPE and dong-only when only detached houses are asked for', () => {
    const res = recommendBuildingsNow({ ...WIDE, housing_types: ['detached'] })
    if (!res.success) throw new Error('목업이 실패했다')
    expect(res.data.dongs.every((d) => d.shortage_reason === 'NO_BUILDING_TYPE' && d.buildings.length === 0)).toBe(true)
    expect(res.meta.detached_dong_only).toBe(true)
  })
})

describe('mock building hard filters (plan S6b: every candidate passes)', () => {
  it.each([
    ['P1', P1_BUILDINGS],
    ['P1 from 2010', { ...P1_BUILDINGS, min_build_year: 2010 }],
    ['P2', toBuildingRequest({ ...P1, destination: gangnam, budget: { max_deposit: 3000, max_rent: 80 }, area_band: '33to60' }, codesOf({ ...P1, destination: gangnam }), null)],
  ] as [string, BuildingRequest][])('keeps only candidates inside every filter for %s', (_, req) => {
    const dongs = dongsOf(req)
    for (const b of allBuildings(dongs)) {
      expect(b.recent.median_rent).toBeLessThanOrEqual(req.budget.max_rent)
      expect(b.recent.median_deposit).toBeLessThanOrEqual(req.budget.max_deposit)
      expect(b.commute.minutes).toBeLessThanOrEqual(req.max_commute_min)
      expect(b.area_band).toBe(req.area_band)
      if (req.min_build_year) expect(b.build_year).toBeGreaterThanOrEqual(req.min_build_year)
    }
  })

  it('keeps the funnel non-increasing, ranks by score and sums candidates into meta', () => {
    const res = recommendBuildingsNow(P1_BUILDINGS)
    if (!res.success) throw new Error('목업이 실패했다')
    for (const d of res.data.dongs) {
      const counts = FUNNEL_STEPS.map((s) => d.funnel[s])
      expect(counts).toEqual([...counts].sort((a, b) => b - a))
      expect(d.candidates).toBe(d.funnel.commute)
      expect(d.buildings.map((b) => b.rank)).toEqual(d.buildings.map((_, i) => i + 1))
      expect(d.buildings.map((b) => b.score)).toEqual([...d.buildings.map((b) => b.score)].sort((a, b) => b - a))
    }
    expect(res.meta.candidates).toBe(res.data.dongs.reduce((s, d) => s + d.candidates, 0))
    expect(res.data.dongs.map((d) => d.adm_cd10)).toEqual(P1_BUILDINGS.adm_cd10s)
  })

  it('reports building and dong basis counts of the returned buildings', () => {
    const res = recommendBuildingsNow(WIDE)
    if (!res.success) throw new Error('목업이 실패했다')
    const b = allBuildings(res.data.dongs)
    expect(res.meta.commute.building_basis).toBe(b.filter((x) => x.commute.basis === 'building').length)
    expect(res.meta.commute.dong_basis).toBe(b.filter((x) => x.commute.basis === 'dong').length)
  })
})

describe('mock building validation (same envelope as S4)', () => {
  const fieldsOf = (req: BuildingRequest) => {
    const res = recommendBuildingsNow(req)
    return res.success ? null : res.error.fields
  }
  it('rejects a wrong number of dongs or duplicates on adm_cd10s', () => {
    expect(fieldsOf({ ...P1_BUILDINGS, adm_cd10s: [] })).toEqual(['adm_cd10s'])
    expect(fieldsOf({ ...P1_BUILDINGS, adm_cd10s: Array.from({ length: 11 }, (_, i) => `11620${String(i).padStart(5, '0')}`) })).toEqual(['adm_cd10s'])
    expect(fieldsOf({ ...P1_BUILDINGS, adm_cd10s: ['1162059500', '1162059500'] })).toEqual(['adm_cd10s'])
  })
  it('points at the bad position for malformed or unknown codes', () => {
    expect(fieldsOf({ ...P1_BUILDINGS, adm_cd10s: ['1162059500', 'x'] })).toEqual(['adm_cd10s.1'])
    expect(fieldsOf({ ...P1_BUILDINGS, adm_cd10s: ['1199999999'] })).toEqual(['adm_cd10s.0'])
  })
  it('rejects a build year outside 1900–2100 and keeps the area validator', () => {
    expect(fieldsOf({ ...P1_BUILDINGS, min_build_year: 1800 })).toEqual(['min_build_year'])
    expect(fieldsOf({ ...P1_BUILDINGS, destination: { lat: 35.1, lng: 129 } })).toEqual(['destination'])
  })
})

describe('mock building client', () => {
  it('goes through the envelope reader like the real client', async () => {
    const res = await createMockRecommendBuildings(0)(P1_BUILDINGS)
    expect(res.ok).toBe(true)
    if (res.ok) expect(res.dongs).toHaveLength(P1_BUILDINGS.adm_cd10s.length)
    const bad = await createMockRecommendBuildings(0)({ ...P1_BUILDINGS, adm_cd10s: [] })
    expect(bad).toMatchObject({ ok: false, error: { kind: 'validation', fields: ['adm_cd10s'] } })
  })

  it('rejects with AbortError when cancelled', async () => {
    const controller = new AbortController()
    const pending = createMockRecommendBuildings(50)(P1_BUILDINGS, controller.signal)
    controller.abort()
    await expect(pending).rejects.toMatchObject({ name: 'AbortError' })
    await expect(createMockRecommendBuildings(0)(P1_BUILDINGS, controller.signal)).rejects.toMatchObject({ name: 'AbortError' })
  })
})
