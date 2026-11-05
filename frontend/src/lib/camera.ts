import type { Box, Insets } from './mapFocus'

// 지도 카메라(viewBox) 계산. 휠·끌기·두 손가락·버튼·방향키가 모두 이 함수들로 viewBox를 바꾼다(useMapCamera).
// SVG는 preserveAspectRatio="xMidYMid meet"라 짧은 쪽에 맞추고 가운데 정렬한다. 화면 px ↔ 지도 좌표 변환은 그 규칙을 따른다.

export interface Size {
  w: number
  h: number
}

export type Point = [number, number]

export interface CameraLimits {
  // 지도 전체(지도 좌표). 보이는 곳의 가운데가 이 밖으로 나가지 않는다.
  bounds: Box
  // 확대 한계(가장 좁은 폭)와 축소 한계(가장 넓은 폭), 지도 좌표
  minW: number
  maxW: number
  // 패널·막대가 덮는 가장자리(px). 가운데는 덮이지 않은 자리에서 잰다.
  insets: Insets
}

function meet([, , w, h]: Box, size: Size) {
  const s = Math.min(size.w / w, size.h / h)
  return { s, ox: (size.w - w * s) / 2, oy: (size.h - h * s) / 2 }
}

export function screenToMap(vb: Box, size: Size, [px, py]: Point): Point {
  const { s, ox, oy } = meet(vb, size)
  return [vb[0] + (px - ox) / s, vb[1] + (py - oy) / s]
}

// factor > 1이면 확대. 포인터 아래 지도 지점은 화면에서 그대로다(meet 여백은 확대해도 같다).
export function zoomAt(vb: Box, size: Size, point: Point, factor: number, limits?: Pick<CameraLimits, 'minW' | 'maxW'>): Box {
  const [mx, my] = screenToMap(vb, size, point)
  const [x, y, w, h] = vb
  // 한계 너머 배율은 clampCamera가 상자 가운데 기준으로 되돌려 포인터 아래 지점이 밀린다. 그래서 배율을 먼저 깎는다.
  const f = limits ? w / Math.min(limits.maxW, Math.max(limits.minW, w / factor)) : factor
  return [mx - (mx - x) / f, my - (my - y) / f, w / f, h / f]
}

// 손가락이 dx·dy(px)만큼 움직이면 지도 내용도 같이 움직인다.
export function panBy(vb: Box, size: Size, dx: number, dy: number): Box {
  const { s } = meet(vb, size)
  return [vb[0] - dx / s, vb[1] - dy / s, vb[2], vb[3]]
}

// 확대 범위를 지키고, 덮이지 않은 자리의 가운데가 지도 위에 남게 한다(서울을 화면 밖으로 끌어내지 못한다).
// 그 안에서는 어디든 갈 수 있어 모바일 상세 시트·패널에 가린 곳도 끌어서 본다.
export function clampCamera(vb: Box, size: Size, { bounds, minW, maxW, insets }: CameraLimits): Box {
  const w = Math.min(maxW, Math.max(minW, vb[2]))
  const h = (vb[3] * w) / vb[2]
  const sized: Box = [vb[0] + (vb[2] - w) / 2, vb[1] + (vb[3] - h) / 2, w, h]
  const centerPx: Point = [(insets.left + size.w - insets.right) / 2, (insets.top + size.h - insets.bottom) / 2]
  const [cx, cy] = screenToMap(sized, size, centerPx)
  const [bx, by, bw, bh] = bounds
  const dx = Math.min(bx + bw, Math.max(bx, cx)) - cx
  const dy = Math.min(by + bh, Math.max(by, cy)) - cy
  return [sized[0] + dx, sized[1] + dy, w, h]
}
