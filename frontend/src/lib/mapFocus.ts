import type { Area } from '../api/types'
import type { LabelBox, ProjectedMap } from './geo'
import { overlaps } from './pins'
import { STATION_COORDS } from './stations'

// 지도를 어디까지 보여 줄지. 상세 패널의 위치 줄(서울·구·동·역), 목록 항목 hover, 선택이 모두 이 값 하나로 지도를 움직인다.
export type MapFocus =
  | { level: 'seoul' }
  | { level: 'gu'; sgg: string }
  | { level: 'dong'; code: string }
  | { level: 'station'; lat: number; lng: number }
  // 결과가 나오면 추천 동 전체가 들어오게 맞춘다(핀이 겹치지 않을 만큼 확대).
  | { level: 'areas'; codes: string[] }

// 상세 패널 위치 줄의 단계(결과 범위 'areas'는 패널에 없다).
export type FocusLevel = Exclude<MapFocus['level'], 'areas'>
export type Box = [number, number, number, number]

// 단계별 최소 폭(지도 좌표, 전체 폭 1000). 작은 동도 지나치게 확대하지 않는다.
const MIN_WIDTH = { gu: 220, dong: 110, station: 45, areas: 200 } as const
const PAD = { gu: 1.15, dong: 1.6, station: 1, areas: 1.3, route: 1.25 } as const

const sggOf = (code: string) => code.slice(0, 5)

function fit(map: ProjectedMap, [x, y, w, h]: Box, pad: number, minWidth: number): Box {
  const aspect = map.width / map.height
  const width = Math.max(w * pad, h * pad * aspect, minWidth)
  const height = width / aspect
  return [x + w / 2 - width / 2, y + h / 2 - height / 2, width, height]
}

function union(boxes: Box[]): Box {
  const x0 = Math.min(...boxes.map((b) => b[0]))
  const y0 = Math.min(...boxes.map((b) => b[1]))
  const x1 = Math.max(...boxes.map((b) => b[0] + b[2]))
  const y1 = Math.max(...boxes.map((b) => b[1] + b[3]))
  return [x0, y0, x1 - x0, y1 - y0]
}

export function focusBox(map: ProjectedMap, focus: MapFocus): Box {
  const whole: Box = [0, 0, map.width, map.height]
  switch (focus.level) {
    case 'seoul':
      return whole
    case 'gu': {
      const boxes = map.shapes.filter((s) => sggOf(s.code) === focus.sgg).map((s) => s.box)
      return boxes.length ? fit(map, union(boxes), PAD.gu, MIN_WIDTH.gu) : whole
    }
    case 'dong': {
      const shape = map.byCode.get(focus.code)
      return shape ? fit(map, shape.box, PAD.dong, MIN_WIDTH.dong) : whole
    }
    case 'areas': {
      const boxes = focus.codes.flatMap((c) => {
        const box = map.byCode.get(c)?.box
        return box ? [box] : []
      })
      return boxes.length ? fit(map, union(boxes), PAD.areas, MIN_WIDTH.areas) : whole
    }
    case 'station': {
      const [x, y] = map.project(focus.lng, focus.lat)
      return fit(map, [x, y, 0, 0], PAD.station, MIN_WIDTH.station)
    }
  }
}

// 선택한 동과 그 경로(출발점·역·목적지)가 모두 들어오게 맞춘다.
export function routeFocusBox(map: ProjectedMap, code: string, route: Box): Box {
  const shape = map.byCode.get(code)
  return fit(map, shape ? union([shape.box, route]) : route, PAD.route, MIN_WIDTH.dong)
}

export interface Insets {
  top: number
  right: number
  bottom: number
  left: number
}

// 지도 위에 뜬 막대·목록·상세 패널이 덮는 가장자리(px)를 빼고 남은 자리에 box가 들어오도록 viewBox를 잡는다.
// 결과 viewBox는 컨테이너와 같은 비율이라 meet 여백이 없다. 남는 자리가 없으면 box를 그대로 돌려준다.
export function fitToSafeArea([x, y, w, h]: Box, size: { w: number; h: number }, inset: Insets): Box {
  const freeW = size.w - inset.left - inset.right
  const freeH = size.h - inset.top - inset.bottom
  if (freeW <= 0 || freeH <= 0 || w <= 0 || h <= 0) return [x, y, w, h]
  const s = Math.min(freeW / w, freeH / h)
  return [x - inset.left / s - (freeW / s - w) / 2, y - inset.top / s - (freeH / s - h) / 2, size.w / s, size.h / s]
}

// 넓은 화면(목록과 지도를 함께 보는 배치, app.css의 1024px 기준)인지. 좁은 화면은 목록·지도 중 하나만 보인다.
const WIDE_QUERY = '(min-width: 1024px)'
export const isWide = () => typeof window.matchMedia === 'function' && window.matchMedia(WIDE_QUERY).matches

// 카드·상세는 지도 밖에서 배치한다. 지도 안에서는 오른쪽 확대 버튼과 아래 범례의 자리만 남긴다.
const WIDE_INSETS: Insets = { top: 24, right: 64, bottom: 64, left: 24 }
const NARROW_INSETS: Insets = { top: 64, right: 56, bottom: 76, left: 16 }

export function overlayInsets(wide: boolean): Insets {
  return wide ? WIDE_INSETS : NARROW_INSETS
}

// CSS의 버튼 위치와 크기. 지도에 그려진 경우에만 전체 보기의 클릭 영역을 뺀다.
export function markerFits(box: LabelBox, size: { w: number; h: number }, wide: boolean, reset: boolean): boolean {
  if (box.x < 0 || box.y < 0 || box.x + box.w > size.w || box.y + box.h > size.h) return false
  const edge = size.w - (wide ? 16 : 12)
  const zoom = { id: 'zoom', x: edge - 40, y: 60, w: 40, h: 84 }
  const resetButton = { id: 'reset', x: edge - 80, y: 12, w: 80, h: 40 }
  return !overlaps(box, zoom) && (!reset || !overlaps(box, resetButton))
}

// 초점 단계에서 진하게 남길 동. 나머지는 흐려진다(서울·역 단계는 흐리지 않는다).
export function focusCodes(map: ProjectedMap, focus: MapFocus): string[] {
  if (focus.level === 'gu') return map.shapes.filter((s) => sggOf(s.code) === focus.sgg).map((s) => s.code)
  if (focus.level === 'dong') return [focus.code]
  return []
}

export function focusOf(area: Pick<Area, 'adm_cd10'> & { nearest_station: { name: string } }, level: FocusLevel): MapFocus {
  if (level === 'seoul') return { level }
  if (level === 'gu') return { level, sgg: sggOf(area.adm_cd10) }
  const station = STATION_COORDS[area.nearest_station.name]
  if (level === 'station' && station) return { level, lat: station[0], lng: station[1] }
  return { level: 'dong', code: area.adm_cd10 }
}

export const sameFocus = (a: MapFocus, b: MapFocus) => JSON.stringify(a) === JSON.stringify(b)
