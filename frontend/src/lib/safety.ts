import type { AreaMeta } from '../api/types'

export const SAFETY_PROXY_NOTE = '방범시설(CCTV·안전비상벨) 분포로 만든 대리지표입니다. 범죄 발생 통계가 아닙니다.'

export const SAFETY_RANKING_NOTES: Record<NonNullable<AreaMeta['safety_ranking']>, string> = {
  applied: '',
  partial: '일부 후보에만 안심 중요도를 반영했어요.',
  unavailable: '후보의 방범시설 자료가 없어 입력한 나머지 중요도로 정렬했어요.',
  fallback_partial: '일부 후보의 방범시설 자료가 없어 전체 목록을 기본 중요도로 정렬했어요.',
  fallback_unavailable: '전체 후보의 방범시설 자료가 없어 기본 중요도로 정렬했어요.',
}
