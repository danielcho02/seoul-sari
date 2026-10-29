import type { AreaBand, AreaRequest, Weights } from '../api/types'
import { normalizeWeights } from './weights'

// 목적지는 화면 상태와 요청 본문에만 둔다(데이터 규칙 1). label은 화면 표시용이라 요청에 넣지 않는다.
export interface Destination {
  label: string
  lat: number
  lng: number
}

// 카카오 키가 없을 때 고르는 부록 B 페르소나 역. 좌표는 공공데이터 역 좌표.
export const PRESET_DESTINATIONS: readonly Destination[] = [
  { label: '서울대입구역 (2호선)', lat: 37.4812, lng: 126.9527 },
  { label: '강남역 (2호선·신분당선)', lat: 37.4979, lng: 127.0276 },
  { label: '광화문역 (5호선)', lat: 37.571, lng: 126.9768 },
]

export interface FormValues {
  destination: Destination | null
  maxDeposit: string
  maxRent: string
  maxCommute: string
  weights: Weights
  areaBand: AreaBand
}

export type FieldName = 'destination' | 'maxDeposit' | 'maxRent' | 'maxCommute' | 'weights'
export type FieldErrors = Partial<Record<FieldName, string>>

// 기본값은 P1(대학생) 조건이다. 목적지만 고르면 바로 추천을 볼 수 있다.
export const INITIAL_FORM: FormValues = {
  destination: null,
  maxDeposit: '1000',
  maxRent: '60',
  maxCommute: '40',
  weights: { cost: 40, commute: 35, station: 15, amenity: 10 },
  areaBand: 'le33',
}

const NUMBER_FIELDS = [
  { name: 'maxDeposit', object: '최대 보증금을', topic: '최대 보증금은', min: 0, max: 50_000, unit: '만원' },
  { name: 'maxRent', object: '최대 월세를', topic: '최대 월세는', min: 10, max: 500, unit: '만원' },
  { name: 'maxCommute', object: '최대 통근시간을', topic: '최대 통근시간은', min: 10, max: 90, unit: '분' },
] as const

// 쉼표와 앞뒤 공백만 허용하고 0 이상의 정수가 아니면 NaN.
export function parseAmount(input: string): number {
  const cleaned = input.trim().replaceAll(',', '')
  return /^\d+$/.test(cleaned) ? Number(cleaned) : Number.NaN
}

export function validateForm(values: FormValues): FieldErrors {
  const errors: FieldErrors = {}
  if (!values.destination) errors.destination = '목적지를 고르세요.'
  for (const f of NUMBER_FIELDS) {
    const n = parseAmount(values[f.name])
    if (Number.isNaN(n)) errors[f.name] = `${f.object} 숫자로 입력하세요.`
    else if (n < f.min || n > f.max)
      errors[f.name] = `${f.topic} ${f.min.toLocaleString('ko-KR')}~${f.max.toLocaleString('ko-KR')}${f.unit} 사이여야 합니다.`
  }
  if (!normalizeWeights(values.weights)) errors.weights = '중요도를 하나 이상 0보다 크게 두세요.'
  return errors
}

// validateForm을 통과한 값만 넘긴다.
export function toRequest(values: FormValues): AreaRequest {
  const { lat, lng } = values.destination!
  return {
    destination: { lat, lng },
    budget: { max_deposit: parseAmount(values.maxDeposit), max_rent: parseAmount(values.maxRent) },
    max_commute_min: parseAmount(values.maxCommute),
    mode: 'subway',
    weights: normalizeWeights(values.weights)!,
    area_band: values.areaBand,
    // D2(MVP 주거유형) 결정 전에는 네 유형을 모두 보낸다.
    housing_types: ['apartment', 'officetel', 'rowhouse', 'detached'],
    limit: 10,
  }
}
