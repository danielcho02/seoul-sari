import type { Area, RentFallback } from '../api/types'

// '관악구 낙성대동' → '낙성대동' / '관악구'
export const dongName = (name: string) => name.split(' ').slice(1).join(' ') || name
export const guName = (name: string) => name.split(' ')[0]

export const FALLBACK_LABELS: Record<RentFallback, string> = {
  dong: '동 단위 값',
  gu: '구 단위 값(대체)',
  seoul: '서울 값(대체)',
}

// 예산 안 비율(%). 이유 문장은 파이썬 round(share * 100)이라 정확히 .5면 짝수 쪽으로 간다(Math.round는 위로).
// shortcut: the API sends the share rounded to 4 decimals, so a rare raw value just past .5 can show 1%p off the reason sentence; send an integer percent from the API if that matters.
export function budgetPercent(share: number): number {
  const p = share * 100
  const r = Math.round(p)
  return Math.abs(p % 1) === 0.5 && r % 2 !== 0 ? r - 1 : r
}

export const AMENITY_LABELS: Record<string, string> = {
  convenience_store: '편의점',
  cafe: '카페',
  clinic: '병·의원',
  pharmacy: '약국',
  restaurant: '음식점',
  supermarket: '슈퍼마켓',
}

// D4=A: 가장 가까운 역이 1km 넘게 먼 동에 버스 안내를 붙인다(API의 far_from_station).
export const isFarFromStation = (area: Area) => area.nearest_station.far_from_station

// 점수 색은 그 검색 결과 안에서 3단계(아래·가운데·위 3분의 1)다. 결과는 점수가 몰려 있어 0~100 절대 구간으로는
// 단계 차이가 보이지 않았다(브라우저 QA U2, 결정 D5). 그래서 같은 색이 다른 검색에서는 다른 점수대일 수 있고, 범례에 그 검색의 범위를 적는다.
export interface ScoreSteps {
  // 가운데 단계와 위 단계가 시작하는 점수
  cuts: [number, number]
  // 단계별 [가장 낮은 점수, 가장 높은 점수]. 그 단계에 결과가 없으면 null.
  ranges: ([number, number] | null)[]
}

export function scoreSteps(scores: number[]): ScoreSteps {
  const sorted = [...scores].sort((a, b) => a - b)
  const n = sorted.length
  if (!n) return { cuts: [Infinity, Infinity], ranges: [null, null, null] }
  const cuts: [number, number] = [sorted[Math.floor(n / 3)], sorted[Math.floor((2 * n) / 3)]]
  const ranges: ([number, number] | null)[] = [null, null, null]
  for (const s of sorted) {
    const i = scoreStep(s, { cuts, ranges })
    const r = ranges[i]
    ranges[i] = r ? [r[0], s] : [s, s]
  }
  return { cuts, ranges }
}

export const scoreStep = (score: number, { cuts }: ScoreSteps) => (score >= cuts[1] ? 2 : score >= cuts[0] ? 1 : 0)

// 범례 글자: 정수 점수 범위. 양 끝이 같은 정수면 하나만.
export function stepLabel([lo, hi]: [number, number]) {
  const [a, b] = [Math.round(lo), Math.round(hi)]
  return a === b ? `${a}` : `${a}–${b}`
}

// 지도 색은 카카오 SDK에 문자열로 넘겨야 해서 CSS 변수 대신 상수로 둔다(index.css --scale-*의 밝은 화면 값과 같다).
export const NEUTRAL_FILL = '#c3c8d0'
export const SCORE_FILLS = ['#8873de', '#5739d0', '#2d1b74'] as const
export const scoreFill = (score: number, steps: ScoreSteps) => SCORE_FILLS[scoreStep(score, steps)]
