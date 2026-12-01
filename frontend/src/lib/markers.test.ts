import { describe, expect, it } from 'vitest'
import type { Area } from '../api/types'
import type { LabelBox } from './geo'
import { placeMarkers, type DongPinSpot } from './markers'
import { markerFits } from './mapFocus'
import { overlaps, pillBox } from './pins'

const spot = (rank: number, rent: number, x: number, y: number): DongPinSpot => ({
  area: { adm_cd10: `d${rank}`, rank } as Area,
  at: { x, y, style: {} },
  label: `${rank} · ${rent}만`,
})

describe('placeMarkers', () => {
  it('folds even a selected top pill if it would clip the top edge', () => {
    const fit = (box: LabelBox) => markerFits(box, { w: 578, h: 280 }, true, true)
    const layout = placeMarkers([spot(1, 48, 150, 26)], [], null, new Set(['d1']), fit)
    expect(layout.pills?.has('d1')).toBe(false)
    expect(layout.hidden.has('d1')).toBe(false)
    expect(layout.cannotExpand.has('d1')).toBe(true)
  })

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

// 브라우저 QA F1·F3(결정 D1+D3): 건물 핀은 움직이지 않고, 알약은 선택 > 1위 > 나머지 순서로 자리를 잡는다.
// 목적지는 점(정확한 자리)이고 이름은 역 이름표처럼 가려지면 뺀다.
describe('placeMarkers priority (QA F1·F3)', () => {
  const dest = { id: 'destination', x: 100, y: 100, label: '서울대입구역' }
  const building = (id: string, x: number, y: number) => ({ pin: { id } as never, at: { x, y, style: {} } })

  it('keeps the top-ranked dong a pill beside the destination and drops the destination name instead', () => {
    const layout = placeMarkers([spot(1, 48, 104, 104), spot(2, 47, 400, 400)], [], dest, new Set())
    expect(layout.pills?.has('d1')).toBe(true)
    expect(layout.hidden.has('d1')).toBe(false)
    expect(layout.destLabel).toBe(false)
  })

  it('shows the destination name when nothing covers it', () => {
    const layout = placeMarkers([spot(1, 48, 400, 400)], [], dest, new Set())
    expect(layout.destLabel).toBe(true)
  })

  it('drops the destination name rather than sit on a building pin, and leaves the building pin where it is', () => {
    const layout = placeMarkers([spot(1, 48, 400, 400)], [building('b1', 100, 70)], dest, new Set())
    expect(layout.destLabel).toBe(false)
    expect(layout.covers).toContainEqual({ id: 'b1', x: 86, y: 56, w: 28, h: 28 })
  })

  it('keeps rank 1 a pill over a lower-ranked dot while another dong is selected', () => {
    // 2위를 골라 두면 맨 앞 자리는 2위다. 1위 알약은 3위 점을 덮더라도 알약으로 남고, 3위 점이 1위에 묶인다.
    const layout = placeMarkers([spot(1, 48, 100, 100), spot(2, 47, 400, 400), spot(3, 46, 100, 80)], [], null, new Set(['d2']))
    expect(layout.pills?.has('d1')).toBe(true)
    expect(layout.extra.get('d1')).toBe(1)
  })

  it('keeps the destination dot out of the station-label covers (its station name stays when the destination name is hidden)', () => {
    // 브라우저 재측정(375×812, 동 단계): 목적지 이름은 건물 핀에 가려 빠지고 같은 역 이름표는 목적지 점에 지워져 이름이 하나도 없었다.
    const layout = placeMarkers([spot(1, 48, 400, 400)], [building('b1', 100, 70)], dest, new Set())
    expect(layout.destLabel).toBe(false)
    expect(layout.covers.some((c) => c.id === 'destination')).toBe(false)
  })

  it('folds rank 1 rather than cover a building pin while another dong is selected (#64 Q4: only the selected pill may overlap them)', () => {
    const layout = placeMarkers([spot(1, 48, 100, 100), spot(2, 47, 400, 400)], [building('b1', 100, 70)], null, new Set(['d2']))
    expect(layout.pills?.has('d1')).toBe(false)
  })

  it('folds the first pin rather than cover a building pin when nothing is selected (santa round 3)', () => {
    const layout = placeMarkers([spot(1, 48, 100, 100), spot(2, 47, 400, 400)], [building('b1', 100, 70)], null, new Set())
    expect(layout.pills?.has('d1')).toBe(false)
  })

  it('keeps rank 1 a pill over the destination dot while another dong is selected', () => {
    const layout = placeMarkers([spot(1, 48, 104, 104), spot(2, 47, 400, 400)], [], dest, new Set(['d2']))
    expect(layout.pills?.has('d1')).toBe(true)
  })

  it('lets the selected pill win: rank 1 folds only where the selected pill covers it', () => {
    const layout = placeMarkers([spot(1, 48, 100, 100), spot(2, 47, 104, 100)], [], null, new Set(['d2']))
    expect(layout.pills?.has('d2')).toBe(true)
    expect(layout.pills?.has('d1')).toBe(false)
  })
})
