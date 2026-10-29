import type { Area } from '../api/types'

export type SortKey = 'score' | 'rent' | 'commute'

export const SORT_LABELS: Record<SortKey, string> = {
  score: '점수순',
  rent: '월세 낮은순',
  commute: '통근 짧은순',
}

const BY: Record<SortKey, (a: Area, b: Area) => number> = {
  score: (a, b) => a.rank - b.rank,
  rent: (a, b) => a.rent.median_rent - b.rent.median_rent || a.rank - b.rank,
  commute: (a, b) => a.commute.minutes - b.commute.minutes || a.rank - b.rank,
}

export const sortAreas = (areas: readonly Area[], key: SortKey): Area[] => [...areas].sort(BY[key])
