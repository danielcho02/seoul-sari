import { ERROR_CODES, FUNNEL_STEPS, SHORTAGE_REASONS, type ApiError, type AreaResponse, type AreaResult, type BuildingResponse, type BuildingResult, type ErrorBody, type ErrorCode, type FailedResult, type SafetyFacilitiesData, type SafetyFacilitiesResult } from './types'

type AreaEnvelope = Extract<AreaResponse, { success: true }>
type BuildingEnvelope = Extract<BuildingResponse, { success: true }>

// 응답 본문을 화면이 쓰는 결과로 바꾼다. 실제 클라이언트와 목업이 같은 길을 지나게 해 화면 테스트가 둘 다를 덮는다.
// 형태는 최소한만 본다(성공 여부·목록·메타, 오류 코드·문구·필드). 필드 하나하나는 contract.test.ts가 계약으로 검사한다.

// 클라이언트가 만드는 문구. 응답 본문·예외 메시지는 옮기지 않는다(내부 정보·요청 값이 섞일 수 있다).
export const CLIENT_MESSAGES = {
  timeout: '응답이 늦어요. 잠시 후 다시 시도해 주세요.',
  network: '서버에 연결하지 못했어요. 인터넷 연결을 확인하고 다시 시도해 주세요.',
  throttled: '요청이 많아 잠시 막혔어요. 잠시 후 다시 시도해 주세요.',
  badResponse: '서버 응답을 읽지 못했어요. 잠시 후 다시 시도해 주세요.',
} as const

const isObject = (v: unknown): v is Record<string, unknown> => typeof v === 'object' && v !== null && !Array.isArray(v)
const isErrorCode = (v: unknown): v is ErrorCode => (ERROR_CODES as readonly unknown[]).includes(v)

// 화면이 꼭 읽는 칸만 확인한다: 동마다 코드·순위, 메타의 후보 수·통근 요약.
const isArea = (v: unknown) => isObject(v) && typeof v.adm_cd10 === 'string' && typeof v.rank === 'number'
const isAreaSuccess = (body: Record<string, unknown>) =>
  isObject(body.data) &&
  Array.isArray(body.data.areas) &&
  body.data.areas.every(isArea) &&
  isObject(body.meta) &&
  typeof body.meta.candidates === 'number' &&
  isObject(body.meta.commute)

// 건물 응답의 건물 하나(isBuilding): 화면이 계산하는 칸(숫자·배열·편의시설 counts·basis)과 목록·핀이 쓰는 칸(id·이름·주소·이유 문장)은 본다. 표시만 하는 칸(type·면적·연도·역 이름·최근 계약·작은 표본·출처)은 보지 않는다(빠지면 그 자리만 비거나 undefined로 보인다).
const isNum = (v: unknown) => typeof v === 'number' && Number.isFinite(v)
const isStr = (v: unknown) => typeof v === 'string'
const hasNums = (v: unknown, keys: readonly string[]) => isObject(v) && keys.every((k) => isNum(v[k]))
const isLocation = (v: unknown) => v === null || hasNums(v, ['lat', 'lng'])
// 카드는 서버가 고른 shown만 그대로 보이므로(#95) shown도 null이거나 숫자 쌍이어야 한다.
const isExpected = (v: unknown) =>
  isObject(v) &&
  Array.isArray(v.steps) &&
  v.steps.every((s) => hasNums(s, ['deposit', 'rent'])) &&
  (v.shown === null || hasNums(v.shown, ['deposit', 'rent']))
// basis를 모르면 '동 기준' 꼬리표가 빠지므로 계약 값만 받는다.
const hasBasis = (v: unknown) => isObject(v) && (v.basis === 'building' || v.basis === 'dong')
const isBuilding = (v: unknown) =>
  isObject(v) &&
  isStr(v.building_id) &&
  isNum(v.rank) &&
  isStr(v.name) &&
  isStr(v.address) &&
  isNum(v.score) &&
  isLocation(v.location) &&
  hasNums(v.recent, ['median_rent', 'median_deposit', 'rent_p25', 'rent_p75', 'n']) &&
  isExpected(v.expected) &&
  hasNums(v.station, ['walk_min', 'distance_m']) &&
  hasBasis(v.station) &&
  hasNums(v.commute, ['minutes', 'transfers']) &&
  hasBasis(v.commute) &&
  hasBasis(v.amenity) &&
  isObject(v.amenity) &&
  isObject(v.amenity.counts) &&
  isObject(v.reason) &&
  isStr(v.reason.text)
const isDongRent = (v: unknown) => v === null || (hasNums(v, ['median_rent', 'median_deposit', 'n']) && isStr((v as Record<string, unknown>).fallback))
const isShortage = (v: unknown) => v === null || (SHORTAGE_REASONS as readonly unknown[]).includes(v)
const isBuildingDong = (v: unknown) =>
  isObject(v) &&
  isStr(v.adm_cd10) &&
  isNum(v.candidates) &&
  hasNums(v.funnel, FUNNEL_STEPS) &&
  isShortage(v.shortage_reason) &&
  isDongRent(v.rent) &&
  Array.isArray(v.buildings) &&
  v.buildings.every(isBuilding)
const isBuildingSuccess = (body: Record<string, unknown>) =>
  isObject(body.data) &&
  Array.isArray(body.data.dongs) &&
  body.data.dongs.every(isBuildingDong) &&
  isObject(body.meta) &&
  typeof body.meta.candidates === 'number' &&
  typeof body.meta.min_candidates === 'number' &&
  isObject(body.meta.sources)

function isErrorBody(error: unknown): error is ErrorBody {
  if (!isObject(error)) return false
  const { code, message, fields } = error
  return isErrorCode(code) && typeof message === 'string' && Array.isArray(fields) && fields.every((f) => typeof f === 'string')
}

export function clientError(kind: 'timeout' | 'network'): ApiError {
  return { kind, code: kind === 'timeout' ? 'TIMEOUT' : 'NETWORK_ERROR', status: null, message: CLIENT_MESSAGES[kind], fields: [] }
}

// 봉투가 아니거나 읽다가 깨진 응답. 429(API Gateway 스로틀)는 따로 말한다.
export function badResponse(status: number): FailedResult {
  const message = status === 429 ? CLIENT_MESSAGES.throttled : CLIENT_MESSAGES.badResponse
  return { ok: false, error: { kind: 'server', code: 'BAD_RESPONSE', status, message, fields: [] } }
}

// 두 엔드포인트가 같이 쓰는 봉투 읽기. 성공 봉투는 2xx에서만, 오류 봉투는 2xx가 아닐 때만 믿는다.
function readEnvelope<T>(status: number, body: unknown, isSuccess: (body: Record<string, unknown>) => boolean): { ok: true; body: T } | FailedResult {
  const ok = status >= 200 && status < 300
  if (!isObject(body)) return badResponse(status)
  if (body.success === true) return ok && isSuccess(body) ? { ok: true, body: body as T } : badResponse(status)
  if (body.success !== false || ok || !isErrorBody(body.error)) return badResponse(status)
  const { code, message, fields } = body.error
  const kind = status === 422 || code === 'VALIDATION_ERROR' ? 'validation' : 'server'
  return { ok: false, error: { kind, code, status, message, fields } }
}

// status: HTTP 상태. body: JSON으로 읽은 본문(읽지 못했으면 undefined).
export function fromEnvelope(status: number, body: unknown): AreaResult {
  const res = readEnvelope<AreaEnvelope>(status, body, isAreaSuccess)
  return res.ok ? { ok: true, areas: res.body.data.areas, meta: res.body.meta } : res
}

export function fromBuildingEnvelope(status: number, body: unknown): BuildingResult {
  const res = readEnvelope<BuildingEnvelope>(status, body, isBuildingSuccess)
  return res.ok ? { ok: true, dongs: res.body.data.dongs, meta: res.body.meta } : res
}

// 실패한 카드의 템플릿은 추천 API가 이미 제공했다. 이번 요청에 대응하는 생성 문장만 교체한다.
export function fromExplanationEnvelope(status: number, body: unknown, ids: Set<string>) {
  const result = readEnvelope<{ data: { items: unknown[] } }>(status, body, (value) =>
    value.error === null && value.meta === null && isObject(value.data) && Array.isArray(value.data.items),
  )
  if (!result.ok) return result
  const texts = new Map<string, string>()
  const seen = new Set<string>()
  for (const item of result.body.data.items) {
    if (!isObject(item) || typeof item.id !== 'string' || !ids.has(item.id)) continue
    if (seen.has(item.id)) {
      texts.delete(item.id)
      continue
    }
    seen.add(item.id)
    if (item.source === 'llm' && typeof item.text === 'string' && item.text.trim()) texts.set(item.id, item.text.trim())
  }
  return { ok: true as const, texts }
}

const isFacilityList = (value: unknown) => value === null || (Array.isArray(value) && value.every((point) =>
  isObject(point) && typeof point.lat === 'number' && Math.abs(point.lat) <= 90 &&
  typeof point.lng === 'number' && Math.abs(point.lng) <= 180,
))

export function fromSafetyFacilitiesEnvelope(status: number, body: unknown, admCd10: string): SafetyFacilitiesResult {
  const res = readEnvelope<{ data: SafetyFacilitiesData }>(status, body, (envelope) =>
    envelope.error === null && envelope.meta === null && isObject(envelope.data) &&
    envelope.data.adm_cd10 === admCd10 && isFacilityList(envelope.data.cctv) && isFacilityList(envelope.data.bell),
  )
  return res.ok ? { ok: true, data: res.body.data } : res
}
