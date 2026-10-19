import type { Area, RentFallback } from '../api/types'

export const won = (manwon: number) => `${manwon.toLocaleString('ko-KR')}만원`

export const FALLBACK_LABELS: Record<RentFallback, string> = {
  dong: '행정동 값',
  gu: '구 값으로 대체',
  seoul: '서울 값으로 대체',
}

export const AMENITY_LABELS: Record<string, string> = {
  convenience_store: '편의점',
  cafe: '카페',
  clinic: '병·의원',
}

// 숫자 노선은 "2호선", 이름이 있는 노선(신림선 등)은 그대로.
export const lineLabel = (line: string) => (/^\d+$/.test(line) ? `${line}호선` : line)

// D4=A: 가장 가까운 역이 1km 넘게 먼 동에 버스 안내를 붙인다.
// shortcut: 계약에 거리 필드가 없어 도보 15분(분속 67m 기준 약 1km)으로 가늠한다. S4가 거리를 주면 바꾼다.
const FAR_WALK_MIN = 15
export const isFarFromStation = (area: Area) => area.nearest_station.walk_min > FAR_WALK_MIN

// 점수 0~100을 다섯 단계로 나눈다(지도 색과 순위 배지가 같은 단계를 쓴다).
export const scoreBucket = (score: number) => Math.max(0, Math.min(4, Math.floor(score / 20)))

// 지도 색은 카카오 SDK에 문자열로 넘겨야 해서 CSS 변수 대신 상수로 둔다(밝은 지도 타일 위에서 고른 값).
export const NEUTRAL_FILL = '#cfc8b8'
export const SCORE_FILLS = ['#e4efe7', '#b5d8c2', '#7cbd98', '#3c966a', '#0e6a41'] as const
export const scoreFill = (score: number) => SCORE_FILLS[scoreBucket(score)]
