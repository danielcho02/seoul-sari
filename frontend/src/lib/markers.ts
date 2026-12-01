import type { CSSProperties } from 'react'
import type { BuildingPin } from './buildings'
import type { Area } from '../api/types'
import type { LabelBox } from './geo'
import { dotBox, layoutPins, overlaps, pillBox, spacedBox, stackDots, type PinPoint } from './pins'

// 지도 위 HTML 표지(동 핀·건물 핀)의 배치. SeoulMap이 화면 자리를 계산해 넘기고, MapPins가 그린다.

export interface Placement {
  // 크기를 알 때의 화면 좌표(px). 테스트처럼 크기를 모르면 없고 style은 % 자리다.
  x?: number
  y?: number
  style: CSSProperties
}

export interface DongPinSpot {
  area: Area
  at: Placement
  label: string
}

export interface BuildingSpot {
  pin: BuildingPin
  at: Placement
}

const BUILDING_PIN_PX = 28

export interface MarkerLayout {
  // 알약으로 보일 핀(크기를 모르면 null = 모두 알약)
  pills: Set<string> | null
  hidden: Set<string>
  // 이 위치에는 알약이 들어가지 않아 단독 점에서 바로 동을 선택한다.
  cannotExpand: Set<string>
  extra: Map<string, number>
  // 보이는 표지가 덮는 화면 자리(px). 그 밑의 역 이름표는 뺀다.
  covers: LabelBox[]
  // 목적지 이름 알약을 그릴지. 점(정확한 자리)은 늘 그리고, 이름은 다른 표지에 가리면 뺀다.
  destLabel: boolean
}

// 동 핀·건물 핀·목적지를 놓는다. 건물 핀은 정확한 자리라 움직이지 않는다. 동 알약은 선택(pinned) > 1위 > 나머지 순서로
// 자리를 잡고 건물 핀과 목적지 점을 덮지 않는다(덮으면 점으로 접힘). 점끼리 겹치면 순위가 낮은 점을 숨기고 먼저 자리 잡은 표지에 센다.
// 목적지 이름은 역 이름표처럼 가장 낮은 순위다(브라우저 QA F1·F3: 목적지 알약이 1위를 접고 건물 핀에 깔렸다).
export function placeMarkers(
  dongPins: DongPinSpot[], buildings: BuildingSpot[], dest: PinPoint | null, pinned: Set<string>,
  fits?: (box: LabelBox) => boolean,
): MarkerLayout {
  if (dongPins.some((p) => p.at.x === undefined)) return { pills: null, hidden: new Set(), cannotExpand: new Set(), extra: new Map(), covers: [], destLabel: true }
  const half = BUILDING_PIN_PX / 2
  const buildingBoxes = buildings.map(({ pin, at }) => ({ id: pin.id, x: (at.x ?? 0) - half, y: (at.y ?? 0) - half, w: BUILDING_PIN_PX, h: BUILDING_PIN_PX }))
  const obstacles = [...buildingBoxes, ...(dest ? [dotBox(dest)] : [])]
  const points: PinPoint[] = dongPins.map((p) => ({ id: p.area.adm_cd10, x: p.at.x ?? 0, y: p.at.y ?? 0, label: p.label }))
  const dongIds = new Set(points.map((p) => p.id))
  // 묶음이 생기면 동 알약에 "+n"이 붙는다. n은 동 핀 수보다 작으니 그 자릿수만큼 처음부터 자리를 잡아 두면 넓어져도 겹치지 않는다.
  const roomy = points.map((p) => ({ ...p, label: `${p.label} +${dongPins.length}` }))
  const cannotExpand = new Set(roomy.filter((p) => fits && !fits(pillBox(p))).map((p) => p.id))
  // 1위는 목적지 점을 덮어도 알약으로 남지만 건물 핀은 덮지 않는다(건물 핀과 겹쳐도 되는 것은 고른 동 알약뿐, #64 Q4).
  // "+n"이 붙어 넓어질 자리까지 잰다(그려진 알약이 건물 핀을 덮지 않게). 덮으면 늘 알약인 맨 앞 핀이 없다(null).
  const top = roomy.find((p) => p.id === [...dongPins].sort((a, b) => a.area.rank - b.area.rank)[0]?.area.adm_cd10)
  const lead = top && !buildingBoxes.some((b) => overlaps(b, pillBox(top))) ? top.id : null
  const pills = layoutPins(roomy, pinned, obstacles, lead, (box) => !cannotExpand.has(box.id))
  const { hidden, extra } = stackDots(roomy, pills, obstacles, dongIds)
  const drawn = points.map((p) => (pills.has(p.id) && extra.get(p.id) ? { ...p, label: `${p.label} +${extra.get(p.id)}` } : p))
  const markers = [...drawn.filter((p) => !hidden.has(p.id)).map((p) => (pills.has(p.id) ? pillBox(p) : spacedBox(p))), ...obstacles]
  const name = dest && pillBox(dest)
  const destLabel = !!name && (!fits || fits(name)) && !markers.some((m) => overlaps(m, name))
  // 목적지 점은 알약만 피하게 한다. 역 이름표까지 지우면 목적지 이름이 가려질 때 그 역 이름도 사라진다.
  const covers = markers.filter((m) => m.id !== dest?.id)
  return { pills, hidden, cannotExpand, extra, covers: destLabel && name ? [...covers, name] : covers, destLabel }
}

