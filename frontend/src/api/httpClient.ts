import { badResponse, clientError, fromBuildingEnvelope, fromEnvelope, fromExplanationEnvelope, fromSafetyFacilitiesEnvelope } from './envelope'
import type { AreaClient, AreaRequest, AreaResult, BuildingRequest, BuildingResult, ExplainAreas, ExplanationRequest, FailedResult } from './types'

// S4 지역 추천(POST /v1/recommendations/areas)·S6b 건물 추천(POST /v1/recommendations/buildings)을 부르는 실제 클라이언트.
// 목업(mockClient)과 같은 AreaClient다. 목적지 좌표는 요청 본문에만 싣는다. URL·저장소·로그에는 남기지 않는다(데이터 규칙 1).

export const AREAS_PATH = '/v1/recommendations/areas'
export const BUILDINGS_PATH = '/v1/recommendations/buildings'
// API Lambda 제한시간 15초(infra/template.yaml)보다 조금 길게 잡아, 서버가 먼저 끊고 오류 응답을 보낼 기회를 준다.
export const REQUEST_TIMEOUT_MS = 16_000

type Fetch = (url: string, init: RequestInit) => Promise<Response>

interface Options {
  // 비어 있으면 같은 출처(로컬 Vite 프록시). 끝의 /는 떼고 받는다(config.ts apiBaseUrl).
  baseUrl?: string
  explanationsEnabled?: boolean
  timeoutMs?: number
  // 테스트가 바꿔 끼운다. 기본은 부를 때의 전역 fetch.
  fetch?: Fetch
}

const abortError = () => new DOMException('요청이 취소되었습니다.', 'AbortError')

export function createHttpClient({ baseUrl = '', explanationsEnabled = false, timeoutMs = REQUEST_TIMEOUT_MS, fetch: doFetch }: Options = {}): AreaClient {
  const base = baseUrl.replace(/\/+$/, '')

  async function send<R>(path: string, init: RequestInit, read: (status: number, body: unknown) => R, signal?: AbortSignal): Promise<R | FailedResult> {
    if (signal?.aborted) throw abortError()
    // 호출한 쪽의 취소와 시간 제한을 한 신호로 묶는다. 둘 중 무엇으로 끝났는지는 timedOut으로 가른다.
    const controller = new AbortController()
    let timedOut = false
    const timer = setTimeout(() => {
      timedOut = true
      controller.abort(new DOMException('응답 시간 초과', 'TimeoutError'))
    }, timeoutMs)
    const cancel = () => controller.abort(abortError())
    signal?.addEventListener('abort', cancel, { once: true })
    // 본문 읽기가 신호를 따르지 않는 환경에서도 시간 제한이 걸리도록 신호와 경주시킨다.
    const stopped = new Promise<never>((_, reject) =>
      controller.signal.addEventListener('abort', () => reject(controller.signal.reason), { once: true }),
    )
    stopped.catch(() => {})

    let status: number
    let body: unknown
    // 응답 받기·본문 읽기만 감싼다. 여기서 난 예외만 연결 실패·시간 초과다.
    try {
      const res = await Promise.race([
        (doFetch ?? globalThis.fetch)(`${base}${path}`, {
          ...init,
          credentials: 'omit',
          cache: 'no-store',
          signal: controller.signal,
        }),
        stopped,
      ])
      status = res.status
      body = await Promise.race([res.json().catch(() => undefined), stopped])
    } catch {
      if (signal?.aborted) throw abortError()
      return { ok: false, error: clientError(timedOut ? 'timeout' : 'network') }
    } finally {
      clearTimeout(timer)
      signal?.removeEventListener('abort', cancel)
    }
    // 봉투 해석 중 예외(우리 코드 버그·뜻밖의 모양)는 연결 실패가 아니라 읽지 못한 응답이다.
    try {
      return read(status, body)
    } catch {
      return badResponse(status)
    }
  }

  const jsonPost = (payload: AreaRequest | BuildingRequest | ExplanationRequest): RequestInit => ({
    method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify(payload),
  })
  const explainAreas: ExplainAreas = async (areas, signal) => {
    // 추천 API가 원래 근거에 붙인 표본 범위, 역까지 거리, 점수 대체 안내를 유지한다.
    const eligible = areas.slice(0, 10).filter((area) =>
      area.rent.fallback === 'dong' && !area.nearest_station.far_from_station
      && area.breakdown.station !== null && area.breakdown.amenity !== null,
    )
    const items = eligible.map((area) => ({
      id: area.adm_cd10,
      facts: {
        adm_cd10: area.adm_cd10,
        station_id: area.nearest_station.id,
        median_rent: area.rent.median_rent,
        commute_min: area.commute.minutes,
        walk_min: area.nearest_station.walk_min,
        budget_fit_share: area.rent.budget_fit_share,
      },
    }))
    if (!items.length) return new Map()
    const ids = new Set(items.map(({ id }) => id))
    const result = await send('/v1/explanations', jsonPost({ items }), (status, body) => fromExplanationEnvelope(status, body, ids), signal)
    return result.ok ? result.texts : new Map()
  }

  const getSafetyFacilities: AreaClient['getSafetyFacilities'] = (admCd10, signal) =>
    send(`/v1/dongs/${encodeURIComponent(admCd10)}/safety-facilities`, { method: 'GET' },
      (status, body) => fromSafetyFacilitiesEnvelope(status, body, admCd10), signal)

  const recommend = (request: AreaRequest, signal?: AbortSignal): Promise<AreaResult> => send(AREAS_PATH, jsonPost(request), fromEnvelope, signal)
  const recommendBuildings = (request: BuildingRequest, signal?: AbortSignal): Promise<BuildingResult> =>
    send(BUILDINGS_PATH, jsonPost(request), fromBuildingEnvelope, signal)

  // 조건 넓히기 칩의 후보 수. 후보 수(meta.candidates)는 limit와 상관없으므로 목록은 하나만 받는다.
  async function countCandidates(request: AreaRequest, signal?: AbortSignal): Promise<number> {
    const res = await recommend({ ...request, limit: 1 }, signal)
    if (!res.ok) throw new Error(res.error.message)
    return res.meta.candidates
  }

  return { isSample: false, explainAreas: explanationsEnabled ? explainAreas : undefined, getSafetyFacilities, recommend, countCandidates, recommendBuildings }
}
