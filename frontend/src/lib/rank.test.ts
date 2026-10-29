import { describe, expect, it } from 'vitest'
import { recommendNow } from '../api/mockClient'
import type { Area } from '../api/types'
import { INITIAL_FORM, PRESET_DESTINATIONS, toRequest } from './form'
import { sortAreas } from './rank'

const res = recommendNow(toRequest({ ...INITIAL_FORM, destination: PRESET_DESTINATIONS[0] }))
if (!res.success) throw new Error('fixture')
const areas: Area[] = res.data.areas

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
