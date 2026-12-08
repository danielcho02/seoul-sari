import type { Area, AreaMeta } from '../api/types'

export const hasSafetyData = (safety: Area['safety'] | undefined) =>
  safety?.band != null || safety?.cctv_count != null || safety?.bell_count != null

export const FACILITY_KINDS = ['cctv', 'bell'] as const

export const FACILITY_COORDINATE_NOTE = '시연 자료의 시설 5곳은 독립 자료와의 좌표 대조가 아직 끝나지 않았습니다.'
export const SAFETY_PROXY_NOTE = '방범시설(CCTV·안전비상벨) 분포로 만든 대리지표입니다. 범죄 발생 통계가 아닙니다.'

export const SAFETY_RANKING_NOTES: Record<NonNullable<AreaMeta['safety_ranking']>, string> = {
  applied: '',
  partial: '일부 후보의 추천 점수에만 안심 중요도를 반영했어요.',
  unavailable: '후보의 방범시설 자료가 없어 입력한 나머지 중요도로 추천 점수를 계산했어요.',
  fallback_partial: '일부 후보의 방범시설 자료가 없어 모든 후보의 추천 점수를 기본 중요도로 계산했어요.',
  fallback_unavailable: '전체 후보의 방범시설 자료가 없어 기본 중요도로 추천 점수를 계산했어요.',
}
