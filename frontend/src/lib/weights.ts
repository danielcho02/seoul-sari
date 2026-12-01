import type { FactorKey, Weights } from '../api/types'

export const FACTORS: readonly FactorKey[] = ['cost', 'commute', 'station', 'amenity']

export const WEIGHT_KEYS = [...FACTORS, 'safety'] as const
export const DEFAULT_WEIGHTS: Weights = { cost: 40, commute: 35, station: 15, amenity: 10, safety: 0 }

export const FACTOR_LABELS: Record<keyof Weights, string> = {
  cost: '주거비',
  commute: '통근',
  station: '역 접근성',
  amenity: '생활편의',
  safety: '안심',
}

// 최대 나머지 방식: 내림한 뒤 모자란 점수를 나머지가 큰 항목부터 1점씩 준다. 합이 정확히 100이 된다.
export function normalizeWeights(raw: Weights): Weights | null {
  const values = WEIGHT_KEYS.map((key) => raw[key] ?? 0)
  const total = values.reduce((sum, value) => sum + value, 0)
  if (total <= 0) return null
  const exact = values.map((value) => (value * 100) / total)
  const floors = exact.map(Math.floor)
  let left = 100 - floors.reduce((a, b) => a + b, 0)
  const byRemainder = WEIGHT_KEYS.map((_, i) => i).sort((a, b) => exact[b] - floors[b] - (exact[a] - floors[a]))
  const result = [...floors]
  for (const i of byRemainder) {
    if (left-- <= 0) break
    result[i] += 1
  }
  const [cost, commute, station, amenity, safety] = result
  // 0은 API의 기본값이므로 기존 네 항목 요청과 같은 형태로 보낸다.
  return { cost, commute, station, amenity, ...(safety > 0 ? { safety } : {}) }
}
