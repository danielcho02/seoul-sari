import type { LabelBox } from './geo'

// 지도 핀 알약의 크기 가늠(12px 굵은 글씨, 좌우 여백 10px). 실제 측정 대신 글자 수로 잰다.
// shortcut: 글꼴 폭을 재지 않는 근사다. 겹침 판정이 눈에 띄게 틀리면 measureText로 바꾼다.
const PILL_H = 28
const CHAR_W = 7.5
const PILL_PAD = 20
// 접힌 핀 점의 지름(px, app.css .pin.is-dot)
const DOT = 14

export const pillSize = (label: string) => ({ w: PILL_PAD + [...label].length * CHAR_W, h: PILL_H })

const hit = (a: LabelBox, b: LabelBox) => a.x < b.x + b.w && b.x < a.x + a.w && a.y < b.y + b.h && b.y < a.y + a.h

export interface PinPoint {
  id: string
  // 동 대표점의 화면 좌표(px). 알약은 이 점 위에 뜬다(translate(-50%, -130%)).
  x: number
  y: number
  label: string
}

// 겹치는 핀 중 순위가 낮은 것은 점으로 접는다. 선택·hover·펼친 핀(pinned)이 먼저 자리를 잡는다.
// 알약은 다른 핀의 점 자리도 덮지 않는다(덮인 점은 누를 수 없다). 맨 앞 핀과 pinned는 늘 알약이고,
// 그 알약 밑에 깔린 점은 CSS에서 알약보다 위에 그린다. 반환값은 알약으로 보여 줄 핀 id.
export function layoutPins(pins: PinPoint[], pinned: Set<string>): Set<string> {
  const ordered = [...pins.filter((p) => pinned.has(p.id)), ...pins.filter((p) => !pinned.has(p.id))]
  const dotOf = (p: PinPoint): LabelBox => ({ id: p.id, x: p.x - DOT / 2, y: p.y - DOT / 2, w: DOT, h: DOT })
  const shown = new Set<string>()
  const pills: LabelBox[] = []
  ordered.forEach((p, i) => {
    const { w, h } = pillSize(p.label)
    const box = { id: p.id, x: p.x - w / 2, y: p.y - h * 1.3, w, h }
    const blocked = pills.some((k) => hit(k, box)) || pins.some((q) => q.id !== p.id && !shown.has(q.id) && hit(dotOf(q), box))
    if (i === 0 || pinned.has(p.id) || !blocked) {
      pills.push(box)
      shown.add(p.id)
    }
  })
  return shown
}
