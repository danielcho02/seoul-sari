import { describe, expect, it } from 'vitest'
import { recommendNow } from '../api/mockClient'
import type { Area } from '../api/types'
import { INITIAL_FORM, PRESET_DESTINATIONS, toRequest } from './form'
import { rerank, sortAreas } from './rank'

const res = recommendNow(toRequest({ ...INITIAL_FORM, destination: PRESET_DESTINATIONS[0] }))
if (!res.success) throw new Error('fixture')
const areas: Area[] = res.data.areas

describe('rerank', () => {
  it('recomputes scores from the breakdown and renumbers ranks without calling the API', () => {
    const costOnly = rerank(areas, { cost: 100, commute: 0, station: 0, amenity: 0 })
    expect(costOnly[0].name).toBe('관악구 대학동')
    expect(costOnly[0].score).toBe(95)
    expect(costOnly.map((a) => a.rank)).toEqual(costOnly.map((_, i) => i + 1))
    expect(costOnly).toHaveLength(areas.length)
  })

  it('matches the API ranking when the weights are the same', () => {
    expect(rerank(areas, { cost: 40, commute: 35, station: 15, amenity: 10 }).map((a) => a.adm_cd10)).toEqual(
      areas.map((a) => a.adm_cd10),
    )
  })

  it('does not mutate the input', () => {
    const before = JSON.stringify(areas)
    rerank(areas, { cost: 0, commute: 0, station: 100, amenity: 0 })
    expect(JSON.stringify(areas)).toBe(before)
  })
})

describe('sortAreas', () => {
  it('sorts by score, rent or commute without changing ranks', () => {
    expect(sortAreas(areas, 'score').map((a) => a.rank)).toEqual(areas.map((a) => a.rank))
    const byRent = sortAreas(areas, 'rent').map((a) => a.rent.median_rent)
    expect(byRent).toEqual([...byRent].sort((a, b) => a - b))
    const byCommute = sortAreas(areas, 'commute').map((a) => a.commute.minutes)
    expect(byCommute).toEqual([...byCommute].sort((a, b) => a - b))
    expect(sortAreas(areas, 'rent')[0].rank).not.toBe(1)
  })
})
