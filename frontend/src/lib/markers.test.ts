import { describe, expect, it } from 'vitest'
import type { Area } from '../api/types'
import { placeMarkers, type DongPinSpot } from './markers'
import { overlaps, pillBox } from './pins'

const spot = (rank: number, rent: number, x: number, y: number): DongPinSpot => ({
  area: { adm_cd10: `d${rank}`, rank } as Area,
  at: { x, y, style: {} },
  label: `${rank} · ${rent}만`,
})

describe('placeMarkers', () => {
  it('keeps pills apart after a stack widens one with "+n" (리뷰: 넓어진 알약이 이웃 알약을 덮었다)', () => {
    // C는 A 알약에 가려 A에 묶이고, A는 "+1"이 붙어 오른쪽 B 알약 쪽으로 넓어진다.
    const pins = [spot(1, 48, 100, 100), spot(2, 47, 173, 100), spot(3, 46, 100, 75)]
    const layout = placeMarkers(pins, [], null, new Set())
    expect(layout.extra.get('d1')).toBe(1)
    // MapPins가 그리는 글자 그대로(묶음이 있으면 "라벨 +n")
    const drawn = pins
      .filter((p) => layout.pills?.has(p.area.adm_cd10) && !layout.hidden.has(p.area.adm_cd10))
      .map((p) => {
        const more = layout.extra.get(p.area.adm_cd10)
        return pillBox({ id: p.area.adm_cd10, x: p.at.x!, y: p.at.y!, label: more ? `${p.label} +${more}` : p.label })
      })
    const clashes = drawn.flatMap((a, i) => drawn.slice(i + 1).filter((b) => overlaps(a, b)).map((b) => `${a.id}/${b.id}`))
    expect(clashes).toEqual([])
  })
})
