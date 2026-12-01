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
// 그 알약 밑에 깔린 점은 CSS에서 알약보다 위에 그린다. lead(1위)를 주면 "맨 앞 핀" 대신 lead가 먼저 자리 잡은 pinned 알약에
// 덮일 때만 접는다(우선순위 선택 > 1위 > 나머지, 브라우저 QA F1). lead가 null이면 늘 알약인 맨 앞 핀이 없다. 반환값은 알약으로 보여 줄 핀 id.
export function layoutPins(
  pins: PinPoint[], pinned: Set<string>, obstacles: readonly LabelBox[] = [],
  lead?: string | null, fits: (box: LabelBox) => boolean = () => true,
): Set<string> {
  const ordered = [...pins.filter((p) => pinned.has(p.id)), ...pins.filter((p) => !pinned.has(p.id))]
  const shown = new Set<string>()
  const pills: LabelBox[] = []
  ordered.forEach((p, i) => {
    const box = pillBox(p)
    if (!fits(box)) return
    const blocked =
      pills.some((k) => overlaps(k, box)) ||
      obstacles.some((o) => overlaps(o, box)) ||
      pins.some((q) => q.id !== p.id && !shown.has(q.id) && overlaps(dotBox(q), box))
    const first = lead === undefined ? i === 0 : p.id === lead && !pills.some((k) => overlaps(k, box))
    if (first || pinned.has(p.id) || !blocked) {
      pills.push(box)
      shown.add(p.id)
    }
  })
  return shown
}

// 점끼리 두는 최소 간격(px) = 점의 누르는 자리(24px, app.css .pin.is-dot::after). 이만큼 떼어 누르는 자리끼리 겹치지 않는다(WCAG 2.5.8).
const DOT_SPACING = 24
export const spacedBox = (p: PinPoint): LabelBox => ({ id: p.id, x: p.x - DOT_SPACING / 2, y: p.y - DOT_SPACING / 2, w: DOT_SPACING, h: DOT_SPACING })
const dist2 = (a: LabelBox, p: PinPoint) => (a.x + a.w / 2 - p.x) ** 2 + (a.y + a.h / 2 - p.y) ** 2

// 접힌 점이 알약이나 먼저 자리 잡은 점과 겹치면 숨기고 그 수를 그 표지에 센다("외 n곳" 묶음).
// 동이 아닌 표지(목적지 알약)나 건물 핀에 가렸으면 가장 가까운 동 표지에 센다. 셀 곳이 없으면 숨기지 않는다.
// dongIds를 주지 않으면 모든 표지를 동으로 본다. 숨긴 동은 순위 목록에 그대로 있다.
export function stackDots(pins: PinPoint[], pills: ReadonlySet<string>, obstacles: readonly LabelBox[] = [], dongIds?: ReadonlySet<string>) {
  const isDong = (id: string) => !dongIds || dongIds.has(id)
  const placed: LabelBox[] = pins.filter((p) => pills.has(p.id)).map(pillBox)
  const hidden = new Set<string>()
  const extra = new Map<string, number>()
  for (const p of pins) {
    if (pills.has(p.id)) continue
    const box = spacedBox(p)
    const host = placed.find((d) => overlaps(d, box))
    if (!host && !obstacles.some((o) => overlaps(o, box))) {
      placed.push(box)
      continue
    }
    const dongs = placed.filter((d) => isDong(d.id))
    const owner = host && isDong(host.id) ? host : dongs.sort((a, b) => dist2(a, p) - dist2(b, p))[0]
    if (!owner) {
      placed.push(box)
      continue
    }
    hidden.add(p.id)
    extra.set(owner.id, (extra.get(owner.id) ?? 0) + 1)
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
