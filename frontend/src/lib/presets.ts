import type { Weights } from '../api/types'
import { FACTORS } from './weights'

// 처음부터 중요도 4개를 묻지 않고 성향 하나를 고르게 한다. "직접 조절"을 열면 슬라이더가 나온다.
// 페르소나와 맞춘 값이다: P1 대학생 = 가격 우선, P2 강남 직장인 = 통근 우선, P3 도심 직장인 = 균형.
export const PRESETS = [
  { id: 'price', label: '가격 우선', weights: { cost: 40, commute: 35, station: 15, amenity: 10 } },
  { id: 'commute', label: '통근 우선', weights: { cost: 20, commute: 50, station: 20, amenity: 10 } },
  { id: 'balanced', label: '균형', weights: { cost: 25, commute: 25, station: 25, amenity: 25 } },
  { id: 'station', label: '역세권', weights: { cost: 20, commute: 25, station: 45, amenity: 10 } },
] as const satisfies readonly { id: string; label: string; weights: Weights }[]

export type Preset = (typeof PRESETS)[number]

export const presetOf = (w: Weights): Preset | undefined =>
  PRESETS.find((p) => FACTORS.every((k) => p.weights[k] === w[k]))

export const priorityLabel = (w: Weights) => presetOf(w)?.label ?? '직접'
