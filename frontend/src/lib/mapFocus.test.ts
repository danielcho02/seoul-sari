import { describe, expect, it } from 'vitest'
import geoRaw from '../../public/data/adm_dong_20260701.geojson?raw'
import { projectDongs, type DongCollection } from './geo'
import { fitToSafeArea, focusBox, focusCodes, focusOf, overlayInsets } from './mapFocus'

const map = projectDongs(JSON.parse(geoRaw) as DongCollection)
const ratio = (b: number[]) => b[2] / b[3]
const contains = (outer: number[], inner: number[]) =>
  outer[0] <= inner[0] && outer[1] <= inner[1] && outer[0] + outer[2] >= inner[0] + inner[2] && outer[1] + outer[3] >= inner[1] + inner[3]

describe('focusBox', () => {
  it('shows the whole city for 서울', () => {
    expect(focusBox(map, { level: 'seoul' })).toEqual([0, 0, map.width, map.height])
  })

  it('fits the union of a gu’s dongs (sgg = first 5 digits) with the map aspect ratio', () => {
    const gwanak = map.shapes.filter((s) => s.code.startsWith('11620'))
    expect(gwanak).toHaveLength(21)
    const box = focusBox(map, { level: 'gu', sgg: '11620' })
    for (const s of gwanak) expect(contains(box, s.box)).toBe(true)
    expect(ratio(box)).toBeCloseTo(map.width / map.height, 5)
    expect(box[2]).toBeLessThan(map.width / 2)
  })

  it('zooms closer for a dong than for its gu, and closest for a station', () => {
    const gu = focusBox(map, { level: 'gu', sgg: '11620' })
    const dong = focusBox(map, { level: 'dong', code: '1162058500' })
    const station = focusBox(map, { level: 'station', lat: 37.4769, lng: 126.9637 })
    expect(contains(dong, map.byCode.get('1162058500')!.box)).toBe(true)
    expect(dong[2]).toBeLessThan(gu[2])
    expect(station[2]).toBeLessThan(dong[2])
    const [sx, sy] = map.project(126.9637, 37.4769)
    expect(station[0] + station[2] / 2).toBeCloseTo(sx, 0)
    expect(station[1] + station[3] / 2).toBeCloseTo(sy, 0)
  })

  it('fits all result dongs for the results view, and the whole city when none are known', () => {
    const codes = ['1162058500', '1162059500', '1162077500']
    const box = focusBox(map, { level: 'areas', codes })
    for (const c of codes) expect(contains(box, map.byCode.get(c)!.box)).toBe(true)
    expect(box[2]).toBeLessThan(map.width)
    expect(focusBox(map, { level: 'areas', codes: ['nope'] })).toEqual([0, 0, map.width, map.height])
  })

  it('falls back to the whole city for an unknown dong', () => {
    expect(focusBox(map, { level: 'dong', code: 'nope' })).toEqual([0, 0, map.width, map.height])
  })
})

describe('fitToSafeArea', () => {
  // viewBox 좌표 → 화면 픽셀(meet, 컨테이너와 같은 비율이라 여백 없음)
  const toPx = (vb: number[], size: { w: number; h: number }, [x, y]: [number, number]) => {
    const s = Math.min(size.w / vb[2], size.h / vb[3])
    return [(x - vb[0]) * s, (y - vb[1]) * s]
  }

  it('fits the box inside the area left free by overlays and fills one side of it', () => {
    const size = { w: 1000, h: 800 }
    const insets = { top: 100, right: 400, bottom: 100, left: 0 }
    const box: [number, number, number, number] = [200, 300, 100, 100]
    const vb = fitToSafeArea(box, size, insets)
    expect(vb[2] / vb[3]).toBeCloseTo(size.w / size.h, 5)
    const [x0, y0] = toPx(vb, size, [box[0], box[1]])
    const [x1, y1] = toPx(vb, size, [box[0] + box[2], box[1] + box[3]])
    expect(x0).toBeGreaterThanOrEqual(insets.left - 0.01)
    expect(y0).toBeGreaterThanOrEqual(insets.top - 0.01)
    expect(x1).toBeLessThanOrEqual(size.w - insets.right + 0.01)
    expect(y1).toBeLessThanOrEqual(size.h - insets.bottom + 0.01)
    expect(Math.max(x1 - x0, y1 - y0)).toBeCloseTo(600, 3)
  })

  it('returns the box unchanged when the free area collapses', () => {
    const box: [number, number, number, number] = [0, 0, 10, 10]
    expect(fitToSafeArea(box, { w: 100, h: 100 }, { top: 60, right: 60, bottom: 60, left: 60 })).toEqual(box)
  })
})

describe('focusCodes', () => {
  it('lists the dongs that stay bright for each level', () => {
    expect(focusCodes(map, { level: 'seoul' })).toEqual([])
    expect(focusCodes(map, { level: 'gu', sgg: '11620' })).toHaveLength(21)
    expect(focusCodes(map, { level: 'dong', code: '1162058500' })).toEqual(['1162058500'])
  })
})

describe('focusOf', () => {
  it('builds the four levels for an area', () => {
    const area = { adm_cd10: '1162058500', nearest_station: { name: '낙성대역' } }
    expect(focusOf(area, 'seoul')).toEqual({ level: 'seoul' })
    expect(focusOf(area, 'gu')).toEqual({ level: 'gu', sgg: '11620' })
    expect(focusOf(area, 'dong')).toEqual({ level: 'dong', code: '1162058500' })
    expect(focusOf(area, 'station')).toEqual({ level: 'station', lat: 37.4769, lng: 126.9637 })
    expect(focusOf({ ...area, nearest_station: { name: '없는역' } }, 'station')).toEqual({ level: 'dong', code: '1162058500' })
  })
})

// QA Q2: 상세 패널이 열린 채 '서울' 단계면 1280×800에서 서울이 지도 면적의 15%뿐이었다(고정 여백을 다 빼고 맞춤).
describe('overlayInsets', () => {
  const FRAME = { w: 1246, h: 658 }
  const share = (vb: number[]) => ((map.width * FRAME.w) / vb[2]) * ((map.height * FRAME.w) / vb[2]) / (FRAME.w * FRAME.h)

  it('keeps the panel and bars out of the way when zoomed in (desktop)', () => {
    // 오른쪽에는 패널(420)·가장자리(24)에 확대·축소 버튼 칸(40)을 더한다(PR B: 버튼이 핀을 가리지 않게).
    expect(overlayInsets({ wide: true, panelOpen: true, level: 'dong' })).toEqual({ top: 136, right: 460, bottom: 200, left: 24 })
    expect(overlayInsets({ wide: true, panelOpen: false, level: 'gu' }).right).toBe(64)
  })

  it('lets the whole city use most of the map at the 서울 level, even with the panel open', () => {
    const insets = overlayInsets({ wide: true, panelOpen: true, level: 'seoul' })
    expect(insets.right).toBe(460)
    expect(share(fitToSafeArea([0, 0, map.width, map.height], FRAME, insets))).toBeGreaterThanOrEqual(0.4)
  })

  it('uses the small mobile margins on narrow screens', () => {
    expect(overlayInsets({ wide: false, panelOpen: true, level: 'seoul' })).toEqual({ top: 64, right: 56, bottom: 76, left: 16 })
  })
})

// PR B 브라우저 QA: 서울 단계에서 1246×658 지도의 결과 핀 9개 중 8개가 아래 200px 띠에 걸려 숨었다(실제로 덮는 것은 순위 띠 약 106px).
describe('overlayInsets for pins', () => {
  it('hides pins only under the rail strip at the 서울 level on wide screens', () => {
    expect(overlayInsets({ wide: true, panelOpen: true, level: 'seoul', pins: true }).bottom).toBe(112)
    expect(overlayInsets({ wide: true, panelOpen: true, level: 'dong', pins: true }).bottom).toBe(200)
    expect(overlayInsets({ wide: false, panelOpen: true, level: 'seoul', pins: true }).bottom).toBe(76)
  })

  it('accounts for taller desktop results and keeps the mobile map margins', () => {
    const footerHeight = 244
    expect(overlayInsets({ wide: true, panelOpen: false, level: 'seoul', pins: true, footerHeight }).bottom).toBe(260)
    expect(overlayInsets({ wide: true, panelOpen: true, level: 'dong', footerHeight }).bottom).toBeGreaterThan(260)
    expect(overlayInsets({ wide: false, panelOpen: true, level: 'dong', footerHeight }).bottom).toBe(76)
  })
})
