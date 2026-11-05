import type { LabelBox } from './geo'

// 지도 핀 알약의 크기 가늠(12px 굵은 글씨, 좌우 여백 10px). 실제 측정 대신 글자 수로 잰다.
// shortcut: 글꼴 폭을 재지 않는 근사다. 겹침 판정이 눈에 띄게 틀리면 measureText로 바꾼다.
const PILL_H = 28
const CHAR_W = 7.5
const PILL_PAD = 20
// 접힌 핀 점의 지름(px, app.css .pin.is-dot)
const DOT = 14

export const pillSize = (label: string) => ({ w: PILL_PAD + [...label].length * CHAR_W, h: PILL_H })

export const overlaps = (a: LabelBox, b: LabelBox) => a.x < b.x + b.w && b.x < a.x + a.w && a.y < b.y + b.h && b.y < a.y + a.h

export interface PinPoint {
  id: string
  // 동 대표점의 화면 좌표(px). 알약은 이 점 위에 뜬다(translate(-50%, -130%)).
  x: number
  y: number
  label: string
}

// 접힌 점 자리(px). 알약 아래 가운데의 14px 원.
export const dotBox = (p: PinPoint): LabelBox => ({ id: p.id, x: p.x - DOT / 2, y: p.y - DOT / 2, w: DOT, h: DOT })

// 겹치는 핀 중 순위가 낮은 것은 점으로 접는다. 선택·hover·펼친 핀(pinned)이 먼저 자리를 잡는다.
// obstacles(건물 핀 등)는 알약이 덮지 않는다.
// 알약은 다른 핀의 점 자리도 덮지 않는다(덮인 점은 누를 수 없다). 맨 앞 핀과 pinned는 늘 알약이고,
// 그 알약 밑에 깔린 점은 CSS에서 알약보다 위에 그린다. 반환값은 알약으로 보여 줄 핀 id.
export function layoutPins(pins: PinPoint[], pinned: Set<string>, obstacles: readonly LabelBox[] = []): Set<string> {
  const ordered = [...pins.filter((p) => pinned.has(p.id)), ...pins.filter((p) => !pinned.has(p.id))]
  const shown = new Set<string>()
  const pills: LabelBox[] = []
  ordered.forEach((p, i) => {
    const box = pillBox(p)
    const blocked =
      pills.some((k) => overlaps(k, box)) ||
      obstacles.some((o) => overlaps(o, box)) ||
      pins.some((q) => q.id !== p.id && !shown.has(q.id) && overlaps(dotBox(q), box))
    if (i === 0 || pinned.has(p.id) || !blocked) {
      pills.push(box)
      shown.add(p.id)
    }
  })
  return shown
}

// 접힌 점이 알약이나 먼저 자리 잡은 점과 겹치면 숨기고 그 수를 그 표지에 센다("외 n곳"으로 묶음이 된다).
// 장애물(건물 핀)에 가린 점도 숨긴다(누를 수 없는 점을 두지 않는다). 숨긴 동은 순위 목록에 그대로 있다.
export function stackDots(pins: PinPoint[], pills: ReadonlySet<string>, obstacles: readonly LabelBox[] = []) {
  // 알약도 묶음의 주인이 된다: 알약 밑에 깔린 점은 숨기고 그 알약에 센다(점이 알약 글자를 가리지 않게).
  const placed: LabelBox[] = pins.filter((p) => pills.has(p.id)).map(pillBox)
  const hidden = new Set<string>()
  const extra = new Map<string, number>()
  for (const p of pins) {
    if (pills.has(p.id)) continue
    const box = dotBox(p)
    const host = placed.find((d) => overlaps(d, box))
    if (host) extra.set(host.id, (extra.get(host.id) ?? 0) + 1)
    if (host || obstacles.some((o) => overlaps(o, box))) hidden.add(p.id)
    else placed.push(box)
  }
  return { hidden, extra }
}

// 핀·알약에 가린 이름표는 뺀다(가려진 글자는 읽을 수 없다). 남는 이름표 id.
export function dropCovered(labels: readonly LabelBox[], covers: readonly LabelBox[]): Set<string> {
  return new Set(labels.filter((l) => !covers.some((c) => overlaps(c, l))).map((l) => l.id))
}

// 알약 자리(px). 점 위로 떠 있다(translate(-50%, -130%)).
export function pillBox(p: PinPoint): LabelBox {
  const { w, h } = pillSize(p.label)
  return { id: p.id, x: p.x - w / 2, y: p.y - h * 1.3, w, h }
}
