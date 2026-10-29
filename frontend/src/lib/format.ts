import type { Area, RentFallback } from '../api/types'

// '관악구 낙성대동' → '낙성대동' / '관악구'
export const dongName = (name: string) => name.split(' ').slice(1).join(' ') || name
export const guName = (name: string) => name.split(' ')[0]

export const FALLBACK_LABELS: Record<RentFallback, string> = {
  dong: '동 단위 값',
  gu: '구 단위 값(대체)',
  seoul: '서울 값(대체)',
}

export const AMENITY_LABELS: Record<string, string> = {
  convenience_store: '편의점',
  cafe: '카페',
  clinic: '병·의원',
}

// D4=A: 가장 가까운 역이 1km 넘게 먼 동에 버스 안내를 붙인다(API의 far_from_station).
export const isFarFromStation = (area: Area) => area.nearest_station.far_from_station

// 점수 0~100을 다섯 단계로 나눈다(지도 색과 순위 배지가 같은 단계를 쓴다).
export const scoreBucket = (score: number) => Math.max(0, Math.min(4, Math.floor(score / 20)))

// 지도 색은 카카오 SDK에 문자열로 넘겨야 해서 CSS 변수 대신 상수로 둔다(index.css --scale-*의 밝은 화면 값과 같다).
export const NEUTRAL_FILL = '#c3c8d0'
export const SCORE_FILLS = ['#9aa6b6', '#818d9f', '#697586', '#535f6f', '#3d4858'] as const
export const scoreFill = (score: number) => SCORE_FILLS[scoreBucket(score)]
