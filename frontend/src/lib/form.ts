import type { AreaBand, AreaRequest, BuildingRequest, Weights } from '../api/types'
import { inSeoul } from './seoul'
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
  // 선호 건축연도 하한(S6b). 건물 후보에만 쓰고, 비우면 제한 없음이라 요청에 넣지 않는다.
  minBuildYear: string
}

export type FieldName = 'destination' | 'maxDeposit' | 'maxRent' | 'maxCommute' | 'weights' | 'minBuildYear'
export type FieldErrors = Partial<Record<FieldName, string>>

// 기본값은 P1(대학생) 조건이다. 목적지만 고르면 바로 추천을 볼 수 있다.
export const INITIAL_FORM: FormValues = {
  destination: null,
  maxDeposit: '1000',
  maxRent: '60',
  maxCommute: '40',
  weights: { cost: 40, commute: 35, station: 15, amenity: 10 },
  areaBand: 'le33',
  minBuildYear: '',
}

// 계약(BuildingRequest.min_build_year)은 1900~2100이다. 화면은 올해까지만 받는다(미래 건축연도 하한은 후보를 모두 지운다).
const MIN_BUILD_YEAR = 1900

// 비어 있으면 null(제한 없음), 네 자리 정수가 아니면 NaN.
export function parseBuildYear(input: string): number | null {
  const cleaned = input.trim()
  if (!cleaned) return null
  return /^\d{4}$/.test(cleaned) ? Number(cleaned) : Number.NaN
}

export const NUMBER_FIELDS = [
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
  else if (!inSeoul(values.destination)) errors.destination = '서울 안의 목적지를 고르세요.'
  for (const f of NUMBER_FIELDS) {
    const n = parseAmount(values[f.name])
    if (Number.isNaN(n)) errors[f.name] = `${f.object} 숫자로 입력하세요.`
    else if (n < f.min || n > f.max)
      errors[f.name] = `${f.topic} ${f.min.toLocaleString('ko-KR')}~${f.max.toLocaleString('ko-KR')}${f.unit} 사이여야 합니다.`
  }
  if (!normalizeWeights(values.weights)) errors.weights = '중요도를 하나 이상 0보다 크게 두세요.'
  const year = parseBuildYear(values.minBuildYear)
  const thisYear = new Date().getFullYear()
  if (year !== null && !(year >= MIN_BUILD_YEAR && year <= thisYear))
    errors.minBuildYear = `건축연도는 ${MIN_BUILD_YEAR}~${thisYear}년 사이 네 자리로 입력하거나 비워 두세요.`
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

// 건물 요청 = 결과를 낸 지역 요청 + 대상 동(순위 순, 최대 10개) + 건축연도 하한(값이 있을 때만 보낸다).
// limit은 지역 요청 그대로이고 건물 API에서는 동마다 돌려줄 건물 수다.
export function toBuildingRequest(area: AreaRequest, admCd10s: readonly string[], minBuildYear: number | null): BuildingRequest {
  return { ...area, adm_cd10s: [...admCd10s], ...(minBuildYear === null ? {} : { min_build_year: minBuildYear }) }
}

// 422 응답의 fields(입력 경로)를 그 값을 만든 칸에 돌려준다. 폼이 고칠 수 없는 경로(limit·mode·housing_types·body 등)는
// 빼고, 오류 줄에만 이름이 남는다. 문구는 고정이고 입력값을 되풀이하지 않는다.
export const SERVER_FIELD_ERROR: Record<FieldName, string> = {
  destination: '서버가 이 목적지를 받지 않았어요. 서울 안의 장소를 다시 고르세요.',
  maxDeposit: '서버가 이 보증금을 받지 않았어요. 값을 확인하세요.',
  maxRent: '서버가 이 월세를 받지 않았어요. 값을 확인하세요.',
  maxCommute: '서버가 이 통근시간을 받지 않았어요. 값을 확인하세요.',
  weights: '서버가 이 중요도를 받지 않았어요. 다시 조절하세요.',
  minBuildYear: '서버가 이 건축연도를 받지 않았어요. 값을 확인하세요.',
}

const API_FIELD_PATHS: readonly [path: string, fields: readonly FieldName[]][] = [
  ['destination', ['destination']],
  ['budget.max_deposit', ['maxDeposit']],
  ['budget.max_rent', ['maxRent']],
  ['budget', ['maxDeposit', 'maxRent']],
  ['max_commute_min', ['maxCommute']],
  ['weights', ['weights']],
  ['min_build_year', ['minBuildYear']],
]

export function fieldErrorsFromApi(paths: readonly string[]): FieldErrors {
  const errors: FieldErrors = {}
  for (const path of paths) {
    // 'destination.lat'처럼 하위 경로도 그 칸이다. 가장 긴(먼저 둔) 접두사가 이긴다.
    const hit = API_FIELD_PATHS.find(([prefix]) => path === prefix || path.startsWith(`${prefix}.`))
    for (const field of hit?.[1] ?? []) errors[field] = SERVER_FIELD_ERROR[field]
  }
  return errors
}

// 그 칸의 값이 두 입력에서 같은가. 422를 낸 요청의 값에서 고친 칸은 서버 오류를 더 보이지 않는다.
export function sameField(a: FormValues, b: FormValues, field: FieldName): boolean {
  switch (field) {
    case 'destination':
      return a.destination?.lat === b.destination?.lat && a.destination?.lng === b.destination?.lng
    case 'weights':
      return (Object.keys(a.weights) as (keyof FormValues['weights'])[]).every((k) => a.weights[k] === b.weights[k])
    default:
      return a[field] === b[field]
  }
}
