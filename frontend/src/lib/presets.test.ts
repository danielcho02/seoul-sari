import { describe, expect, it } from 'vitest'
import { INITIAL_FORM } from './form'
import { PRESETS, presetOf, priorityLabel } from './presets'

describe('priority presets', () => {
  it('offers four profiles whose weights each sum to 100', () => {
    expect(PRESETS.map((p) => p.label)).toEqual(['가격 우선', '통근 우선', '균형', '역세권'])
    for (const p of PRESETS) expect(Object.values(p.weights).reduce((a, b) => a + b, 0)).toBe(100)
  })

  it('maps the persona weights to presets (P1 가격, P2 통근, P3 균형)', () => {
    expect(presetOf({ cost: 40, commute: 35, station: 15, amenity: 10 })?.label).toBe('가격 우선')
    expect(presetOf({ cost: 20, commute: 50, station: 20, amenity: 10 })?.label).toBe('통근 우선')
    expect(presetOf({ cost: 25, commute: 25, station: 25, amenity: 25 })?.label).toBe('균형')
  })

  it('starts on 가격 우선 and calls hand-tuned weights 직접', () => {
    expect(presetOf(INITIAL_FORM.weights)?.id).toBe('price')
    expect(presetOf({ ...INITIAL_FORM.weights, safety: 20 })).toBeUndefined()
    expect(presetOf({ cost: 30, commute: 30, station: 30, amenity: 10 })).toBeUndefined()
    expect(priorityLabel({ cost: 30, commute: 30, station: 30, amenity: 10 })).toBe('직접')
    expect(priorityLabel(INITIAL_FORM.weights)).toBe('가격 우선')
  })
})
