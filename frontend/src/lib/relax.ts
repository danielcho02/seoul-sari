import type { AreaRequest } from '../api/types'
import { parseAmount, toRequest, validateForm, type FormValues } from './form'

// 결과가 없거나 적을 때 한 번 눌러 넓힐 조건. 몇 곳이 늘어나는지 미리 세어 보여 준다.
const step = (key: 'maxRent' | 'maxCommute' | 'maxDeposit', by: number) => (v: FormValues) => ({
  ...v,
  [key]: String(parseAmount(v[key]) + by),
})

const RELAXATIONS: { label: string; apply: (v: FormValues) => FormValues }[] = [
  { label: '월세 +10만', apply: step('maxRent', 10) },
  { label: '통근 +10분', apply: step('maxCommute', 10) },
  { label: '보증금 +500만', apply: step('maxDeposit', 500) },
  { label: '월세 +10만 · 통근 +10분', apply: (v) => step('maxCommute', 10)(step('maxRent', 10)(v)) },
]

export interface Suggestion {
  label: string
  count: number
  values: FormValues
}

const MAX_SUGGESTIONS = 3

// count는 넓힌 조건의 후보 수를 돌려준다(AreaClient.countCandidates). 세지 못한 칩은 빼고, 0이나 추정값으로 채우지 않는다.
export async function suggestRelaxations(
  values: FormValues,
  current: number,
  count: (request: AreaRequest, signal?: AbortSignal) => Promise<number>,
  signal?: AbortSignal,
): Promise<Suggestion[]> {
  const tries = RELAXATIONS.flatMap(({ label, apply }) => {
    const next = apply(values)
    return Object.keys(validateForm(next)).length ? [] : [{ label, values: next }]
  })
  const counted = await Promise.allSettled(tries.map((t) => count(toRequest(t.values), signal)))
  return tries
    .flatMap((t, i) => {
      const r = counted[i]
      return r.status === 'fulfilled' && r.value > current ? [{ ...t, count: r.value }] : []
    })
    .sort((a, b) => b.count - a.count)
    .slice(0, MAX_SUGGESTIONS)
}
