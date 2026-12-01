import type { Weights } from '../api/types'
import { DEFAULT_WEIGHTS, WEIGHT_KEYS } from './weights'

// 먼저 성향 하나를 고르게 한다. "직접 조절"을 열면 슬라이더가 나온다.
// 페르소나와 맞춘 값이다: P1 대학생 = 가격 우선, P2 강남 직장인 = 통근 우선, P3 도심 직장인 = 균형.
export const PRESETS = [
  { id: 'price', label: '가격 우선', weights: DEFAULT_WEIGHTS },
  { id: 'commute', label: '통근 우선', weights: { cost: 20, commute: 50, station: 20, amenity: 10 } },
  { id: 'balanced', label: '균형', weights: { cost: 25, commute: 25, station: 25, amenity: 25 } },
  { id: 'station', label: '역세권', weights: { cost: 20, commute: 25, station: 45, amenity: 10 } },
] as const satisfies readonly { id: string; label: string; weights: Weights }[]

export type Preset = (typeof PRESETS)[number]

export const presetOf = (w: Weights): Preset | undefined =>
  PRESETS.find(({ weights }: { weights: Weights }) => WEIGHT_KEYS.every((key) => (weights[key] ?? 0) === (w[key] ?? 0)))

export const priorityLabel = (w: Weights) => presetOf(w)?.label ?? '직접'
