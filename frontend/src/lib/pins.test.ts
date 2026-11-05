import { describe, expect, it } from 'vitest'
import { dropCovered, layoutPins, pillSize, stackDots } from './pins'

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

// PR B(QA Q3·Q4·Q5): 점끼리 겹치지 않게 묶고, 건물 핀을 피하고, 핀에 가린 역 이름은 뺀다.
describe('stackDots', () => {
  const pin = (id: string, x: number, y: number) => ({ id, x, y, label: `${id} · 50만` })

  it('hides a dot that would sit on another dot and counts it on that dot', () => {
    const pins = [pin('1', 100, 100), pin('2', 300, 300), pin('3', 304, 302), pin('4', 306, 300), pin('5', 500, 300)]
    const pills = new Set(['1', '5'])
    const { hidden, extra } = stackDots(pins, pills)
    expect([...hidden].sort()).toEqual(['3', '4'])
    expect(extra.get('2')).toBe(2)
  })

  it('folds a dot that a pill covers into that pill (브라우저 QA: 알약 글자를 점이 가렸다)', () => {
    // 1의 알약(가운데 100,100 위로 떠 있음) 밑에 2의 점이 깔린다.
    const { hidden, extra } = stackDots([pin('1', 100, 100), pin('2', 100, 70)], new Set(['1']))
    expect([...hidden]).toEqual(['2'])
    expect(extra.get('1')).toBe(1)
  })

  it('counts a dot hidden by an obstacle or a non-dong pill on the nearest dong marker (리뷰: 세지 않고 사라졌다)', () => {
    const pins = [pin('dest', 500, 500), pin('1', 0, 0), pin('2', 200, 200), pin('3', 505, 470)]
    const { hidden, extra } = stackDots(pins, new Set(['dest', '1']), [{ id: 'b', x: 190, y: 190, w: 28, h: 28 }], new Set(['1', '2', '3']))
    expect([...hidden].sort()).toEqual(['2', '3'])
    expect(extra.get('1')).toBe(2)
    expect(extra.has('dest')).toBe(false)
  })

  it('keeps dots at least 24px apart (WCAG 2.5.8 spacing), not just 14px', () => {
    const { hidden } = stackDots([pin('1', 0, 0), pin('2', 300, 300), pin('3', 320, 300)], new Set(['1']))
    expect([...hidden]).toEqual(['3'])
  })
})

describe('layoutPins with obstacles', () => {
  it('collapses a pill that would cover a building pin', () => {
    const p = (id: string, x: number, y: number) => ({ id, x, y, label: `${id} · 50만` })
    const pills = layoutPins([p('1', 100, 100), p('2', 400, 400)], new Set(), [{ id: 'b', x: 390, y: 360, w: 28, h: 28 }])
    expect([...pills]).toEqual(['1'])
  })
})

describe('dropCovered', () => {
  it('drops labels that a marker covers and keeps the rest', () => {
    const labels = [{ id: '낙성대', x: 0, y: 0, w: 40, h: 12 }, { id: '사당', x: 100, y: 0, w: 30, h: 12 }]
    expect([...dropCovered(labels, [{ id: 'pin', x: 10, y: 2, w: 28, h: 28 }])]).toEqual(['사당'])
  })
})
