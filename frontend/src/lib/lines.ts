import type { LineId } from '../api/types'

// 노선 이름·공식 색은 public/data/subway_osm.geojson과 같다(lines.test.ts가 대조한다). short는 배지 글자.
export const LINE_STYLES: Record<LineId, { name: string; short: string; color: string }> = {
  '1': { name: '1호선', short: '1', color: '#0052A4' },
  '2': { name: '2호선', short: '2', color: '#00A84D' },
  '3': { name: '3호선', short: '3', color: '#EF7C1C' },
  '4': { name: '4호선', short: '4', color: '#00A5DE' },
  '5': { name: '5호선', short: '5', color: '#996CAC' },
  '6': { name: '6호선', short: '6', color: '#CD7C2F' },
  '7': { name: '7호선', short: '7', color: '#747F00' },
  '8': { name: '8호선', short: '8', color: '#E6186C' },
  '9': { name: '9호선', short: '9', color: '#BDB092' },
  신분당: { name: '신분당선', short: '신분당', color: '#D4003B' },
  경의중앙: { name: '경의중앙선', short: '경의중앙', color: '#77C4A3' },
  공항철도: { name: '공항철도', short: '공항', color: '#0090D2' },
  수인분당: { name: '수인분당선', short: '수인분당', color: '#FABE00' },
  경춘: { name: '경춘선', short: '경춘', color: '#0C8E72' },
  우이신설: { name: '우이신설선', short: '우이', color: '#B0CE18' },
  신림: { name: '신림선', short: '신림', color: '#6789CA' },
}

// API가 모르는 노선 id를 주면(S5b) 화면이 깨지지 않게 회색 배지에 id를 그대로 쓴다.
const UNKNOWN_COLOR = '#6b7280'
export const lineStyle = (id: string) => LINE_STYLES[id as LineId] ?? { name: id, short: id, color: UNKNOWN_COLOR }

const INK = '#111827'

// WCAG 상대 휘도. color는 #RRGGBB.
function luminance(color: string): number {
  const [r, g, b] = [1, 3, 5].map((i) => {
    const c = parseInt(color.slice(i, i + 2), 16) / 255
    return c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4
  })
  return 0.2126 * r + 0.7152 * g + 0.0722 * b
}

// 색 배지 안 글자: 흰색과 잉크 중 대비가 큰 쪽.
export function badgeInk(color: string): '#ffffff' | '#111827' {
  const l = luminance(color) + 0.05
  return 1.05 / l >= l / (luminance(INK) + 0.05) ? '#ffffff' : INK
}
