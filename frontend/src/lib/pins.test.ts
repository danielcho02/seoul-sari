import { describe, expect, it } from 'vitest'
import { layoutPins, pillSize } from './pins'

describe('pillSize', () => {
  it('grows with the label and keeps a fixed height', () => {
    const short = pillSize('1 · 4만')
    const long = pillSize('10 · 140만')
    expect(long.w).toBeGreaterThan(short.w)
    expect(short.h).toBe(long.h)
  })
})

describe('layoutPins', () => {
  const pin = (id: string, x: number, y: number) => ({ id, x, y, label: `${id} · 50만` })

  it('keeps higher-ranked pills and collapses lower-ranked ones that would overlap', () => {
    const expanded = layoutPins([pin('1', 100, 100), pin('2', 110, 104), pin('3', 300, 100)], new Set())
    expect([...expanded]).toEqual(['1', '3'])
  })

  it('places pinned pins (selected, hovered or revealed) first even when they rank lower', () => {
    const expanded = layoutPins([pin('1', 100, 100), pin('2', 110, 104)], new Set(['2']))
    expect([...expanded]).toEqual(['2'])
  })

  it('does not let a lower-ranked pill cover the dot of a collapsed pin', () => {
    // 2는 1의 알약과 겹쳐 점이 된다. 3의 알약은 1과 겹치지 않지만 2의 점을 덮는 자리다.
    const expanded = layoutPins([pin('1', 100, 100), pin('2', 150, 90), pin('3', 180, 120)], new Set())
    expect([...expanded]).toEqual(['1'])
  })
})
