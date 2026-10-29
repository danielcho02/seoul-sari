import type { FactorKey, Weights } from '../api/types'

export const FACTORS: readonly FactorKey[] = ['cost', 'commute', 'station', 'amenity']

export const FACTOR_LABELS: Record<FactorKey, string> = {
  cost: '주거비',
  commute: '통근',
  station: '역 접근성',
  amenity: '생활편의',
}

// 최대 나머지 방식: 내림한 뒤 모자란 점수를 나머지가 큰 항목부터 1점씩 준다. 합이 정확히 100이 된다.
export function normalizeWeights(raw: Weights): Weights | null {
  const total = FACTORS.reduce((sum, k) => sum + raw[k], 0)
  if (total <= 0) return null
  const exact = FACTORS.map((k) => (raw[k] * 100) / total)
  const floors = exact.map(Math.floor)
  let left = 100 - floors.reduce((a, b) => a + b, 0)
  const byRemainder = FACTORS.map((_, i) => i).sort((a, b) => exact[b] - floors[b] - (exact[a] - floors[a]))
  const result = [...floors]
  for (const i of byRemainder) {
    if (left-- <= 0) break
    result[i] += 1
  }
  return Object.fromEntries(FACTORS.map((k, i) => [k, result[i]])) as Weights
}
