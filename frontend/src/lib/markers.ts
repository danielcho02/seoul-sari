import type { CSSProperties } from 'react'
import type { BuildingPin } from './buildings'
import type { Area } from '../api/types'
import type { LabelBox } from './geo'
import { layoutPins, pillBox, spacedBox, stackDots, type PinPoint } from './pins'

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
  extra: Map<string, number>
  // 보이는 표지가 덮는 화면 자리(px). 그 밑의 역 이름표는 뺀다.
  covers: LabelBox[]
}

// 목적지 알약·동 핀·건물 핀을 겹치지 않게 놓는다: 동 알약은 건물 핀을 덮지 않고(덮으면 점으로 접힘),
// 점끼리 겹치면 순위가 낮은 점을 숨기고 먼저 자리 잡은 점에 센다(묶음).
export function placeMarkers(dongPins: DongPinSpot[], buildings: BuildingSpot[], dest: PinPoint | null, pinned: Set<string>): MarkerLayout {
  if (dongPins.some((p) => p.at.x === undefined)) return { pills: null, hidden: new Set(), extra: new Map(), covers: [] }
  const half = BUILDING_PIN_PX / 2
  const obstacles = buildings.map(({ pin, at }) => ({ id: pin.id, x: (at.x ?? 0) - half, y: (at.y ?? 0) - half, w: BUILDING_PIN_PX, h: BUILDING_PIN_PX }))
  const points: PinPoint[] = [
    ...(dest ? [dest] : []),
    ...dongPins.map((p) => ({ id: p.area.adm_cd10, x: p.at.x ?? 0, y: p.at.y ?? 0, label: p.label })),
  ]
  const dongIds = new Set(dongPins.map((p) => p.area.adm_cd10))
  // 묶음이 생기면 동 알약에 "+n"이 붙는다. n은 동 핀 수보다 작으니 그 자릿수만큼 처음부터 자리를 잡아 두면 넓어져도 겹치지 않는다.
  const roomy = points.map((p) => (dongIds.has(p.id) ? { ...p, label: `${p.label} +${dongPins.length}` } : p))
  const pills = layoutPins(roomy, pinned, obstacles)
  const { hidden, extra } = stackDots(roomy, pills, obstacles, dongIds)
  const drawn = points.map((p) => (pills.has(p.id) && extra.get(p.id) ? { ...p, label: `${p.label} +${extra.get(p.id)}` } : p))
  const covers = [...drawn.filter((p) => !hidden.has(p.id)).map((p) => (pills.has(p.id) ? pillBox(p) : spacedBox(p))), ...obstacles]
  return { pills, hidden, extra, covers }
}

