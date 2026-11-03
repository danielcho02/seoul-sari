import { ERROR_CODES, type ApiError, type AreaResponse, type AreaResult, type ErrorCode } from './types'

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

function isEnvelope(body: unknown): body is AreaResponse {
  if (!isObject(body)) return false
  if (body.success === true)
    return (
      isObject(body.data) &&
      Array.isArray(body.data.areas) &&
      body.data.areas.every(isArea) &&
      isObject(body.meta) &&
      typeof body.meta.candidates === 'number' &&
      isObject(body.meta.commute)
    )
  if (body.success !== false || !isObject(body.error)) return false
  const { code, message, fields } = body.error
  return isErrorCode(code) && typeof message === 'string' && Array.isArray(fields) && fields.every((f) => typeof f === 'string')
}

export function clientError(kind: 'timeout' | 'network'): ApiError {
  return { kind, code: kind === 'timeout' ? 'TIMEOUT' : 'NETWORK_ERROR', status: null, message: CLIENT_MESSAGES[kind], fields: [] }
}

// 봉투가 아니거나 읽다가 깨진 응답. 429(API Gateway 스로틀)는 따로 말한다.
export function badResponse(status: number): AreaResult {
  const message = status === 429 ? CLIENT_MESSAGES.throttled : CLIENT_MESSAGES.badResponse
  return { ok: false, error: { kind: 'server', code: 'BAD_RESPONSE', status, message, fields: [] } }
}

// status: HTTP 상태. body: JSON으로 읽은 본문(읽지 못했으면 undefined).
export function fromEnvelope(status: number, body: unknown): AreaResult {
  const ok = status >= 200 && status < 300
  // 성공 봉투는 2xx에서만, 오류 봉투는 2xx가 아닐 때만 믿는다.
  if (!isEnvelope(body) || body.success !== ok) return badResponse(status)
  if (body.success) return { ok: true, areas: body.data.areas, meta: body.meta }
  const { code, message, fields } = body.error
  const kind = status === 422 || code === 'VALIDATION_ERROR' ? 'validation' : 'server'
  return { ok: false, error: { kind, code, status, message, fields } }
}
