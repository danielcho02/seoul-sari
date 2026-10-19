import type { Area, Weights } from '../api/types'
import { FACTORS } from './weights'

export type SortKey = 'score' | 'rent' | 'commute'

export const SORT_LABELS: Record<SortKey, string> = {
  score: '점수순',
  rent: '월세 낮은순',
  commute: '통근 짧은순',
}

const weighted = (a: Area, w: Weights) => Math.round(FACTORS.reduce((s, k) => s + a.breakdown[k] * w[k], 0) / 10) / 10

// 중요도를 바꾸면 API를 다시 부르지 않고 받은 항목별 점수로 순위만 다시 매긴다(하드 필터는 그대로).
export function rerank(areas: readonly Area[], weights: Weights): Area[] {
  return areas
    .map((a) => ({ ...a, score: weighted(a, weights) }))
    .sort((a, b) => b.score - a.score)
    .map((a, i) => ({ ...a, rank: i + 1 }))
}

const BY: Record<SortKey, (a: Area, b: Area) => number> = {
  score: (a, b) => a.rank - b.rank,
  rent: (a, b) => a.rent.median_rent - b.rent.median_rent || a.rank - b.rank,
  commute: (a, b) => a.commute.minutes - b.commute.minutes || a.rank - b.rank,
}

export const sortAreas = (areas: readonly Area[], key: SortKey): Area[] => [...areas].sort(BY[key])
