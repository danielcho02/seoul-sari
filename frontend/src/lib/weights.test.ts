import { describe, expect, it } from 'vitest'
import { normalizeWeights } from './weights'

const sum = (w: Record<string, number>) => Object.values(w).reduce((a, b) => a + b, 0)

describe('normalizeWeights', () => {
  it('keeps weights that already sum to 100', () => {
    expect(normalizeWeights({ cost: 40, commute: 35, station: 15, amenity: 10 })).toEqual({
      cost: 40,
      commute: 35,
      station: 15,
      amenity: 10,
    })
  })

  it('scales any raw values to integers that sum to exactly 100', () => {
    const w = normalizeWeights({ cost: 50, commute: 50, station: 50, amenity: 0 })
    expect(w).not.toBeNull()
    expect(sum(w!)).toBe(100)
    expect(w!.amenity).toBe(0)
    // 33.3씩 나뉘면 남는 1점은 앞 항목에 준다(최대 나머지 방식, 동점은 순서대로).
    expect(w).toEqual({ cost: 34, commute: 33, station: 33, amenity: 0 })
  })

  it('handles uneven splits without drifting from 100', () => {
    const w = normalizeWeights({ cost: 10, commute: 20, station: 30, amenity: 45 })!
    expect(sum(w)).toBe(100)
    expect(w).toEqual({ cost: 9, commute: 19, station: 29, amenity: 43 })
  })

  it('normalizes all five inputs together', () => {
    const weights = normalizeWeights({ cost: 40, commute: 35, station: 15, amenity: 10, safety: 25 })
    expect(weights).toEqual({ cost: 32, commute: 28, station: 12, amenity: 8, safety: 20 })
    expect(sum(weights!)).toBe(100)
  })

  it('lets safety take the whole weight and rejects an all-zero input', () => {
    const zero = { cost: 0, commute: 0, station: 0, amenity: 0, safety: 0 }
    expect(normalizeWeights({ ...zero, safety: 5 })).toEqual({ ...zero, safety: 100 })
    expect(normalizeWeights(zero)).toBeNull()
  })
})
