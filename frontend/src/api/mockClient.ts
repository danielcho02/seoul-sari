import { PRESET_DESTINATIONS } from '../lib/form'
import { inSeoul } from '../lib/seoul'
import { FACTORS } from '../lib/weights'
import { fromBuildingEnvelope, fromEnvelope, fromSafetyFacilitiesEnvelope } from './envelope'
import { COMMUTES, DONGS, MOCK_META, UNREACHABLE, type DongFixture } from './fixtures'
import { BAND_FACTOR, buildingsEnvelope, commuteScore, KNOWN_DONG_CODES, mockSafetyMeta, NEUTRAL_SCORE, weighted } from './mockBuildings'
import type {
  Area,
  AreaBand,
  AreaClient,
  AreaRequest,
  AreaResponse,
  BuildingRequest,
  BuildingResponse,
  CommuteLeg,
  CommuteMode,
  EmptyReason,
  LatLng,
  RecommendAreas,
  RecommendBuildings,
  SafetyFacilitiesData,
  SafetyFacilitiesResponse,
} from './types'

// S4 계약을 흉내 내는 목업 클라이언트. 실제 클라이언트(httpClient)와 같은 AreaClient이고, 어느 쪽을 쓸지는 config.ts가 고른다.
// recommendNow는 계약 모양의 봉투를 내고(contract.test.ts가 검사), recommend는 실제 클라이언트와 같은 fromEnvelope를 지난다.
// 목적지 좌표는 계산에만 쓰고 어디에도 남기지 않는다.

export const MOCK_DELAY_MS = 400

// 서울 경계 상자는 lib/seoul.ts에 있다(지도 핀도 쓴다). 테스트가 이 모듈에서 읽으므로 다시 내보낸다.
export { SEOUL_BBOX } from '../lib/seoul'

const FALLBACK_TEXT = { dong: '', gu: ' 표본이 적어 구 단위 값을 썼습니다.', seoul: ' 표본이 적어 서울 전체 값을 썼습니다.' }

export const VALIDATION_ERROR_FIXTURE = {
  success: false,
  data: null,
  error: { code: 'VALIDATION_ERROR', message: '목적지가 서울 밖에 있습니다. 서울 안의 장소를 고르세요.', fields: ['destination'] },
  meta: null,
} as const satisfies AreaResponse

const validationError = (message: string, fields: string[]): Extract<AreaResponse, { success: false }> => ({
  success: false,
  data: null,
  error: { code: 'VALIDATION_ERROR', message, fields },
  meta: null,
})

// shortcut: 가장 가까운 페르소나 역의 통근표를 쓴다(실제 값은 VITE_API_MODE=live의 API).
function nearestDestination({ lat, lng }: LatLng): number {
  const dist = PRESET_DESTINATIONS.map((p) => (p.lat - lat) ** 2 + (p.lng - lng) ** 2)
  return dist.indexOf(Math.min(...dist))
}

const UNKNOWN_LABELS = { station: '교통', amenity: '생활편의' } as const
function unknownScoreText(dong: DongFixture): string {
  const missing = [dong.stationScore === null && UNKNOWN_LABELS.station, dong.amenityScore === null && UNKNOWN_LABELS.amenity].filter(Boolean)
  return missing.length ? ` ${missing.join('·')} 점수 자료가 없어 총점에서 중간값(${NEUTRAL_SCORE})으로 계산했습니다.` : ''
}

// 분·환승 수·mode는 경로 구간에서만 낸다(구간이 단일 출처).
function toArea(dong: DongFixture, legs: CommuteLeg[], band: AreaBand) {
  const f = BAND_FACTOR[band]
  const rent = Math.round(dong.rent * f.rent)
  const deposit = Math.round(dong.deposit * f.deposit)
  const minutes = legs.reduce((s, l) => s + l.minutes, 0)
  const transfers = legs.filter((l) => l.mode === 'transfer').length
  const mode: CommuteMode = legs.some((l) => l.mode === 'ride') ? 'subway' : 'walk_only'
  return {
    adm_cd10: dong.adm_cd10,
    name: dong.name,
    breakdown: { cost: dong.cost, commute: commuteScore(minutes), station: dong.stationScore, amenity: dong.amenityScore, safety: null },
    rent: {
      median_rent: rent,
      median_deposit: deposit,
      median_converted_rent: Math.round(rent + (deposit * (MOCK_META.sources.conversion_rate.rate_pct ?? 0)) / 100 / 12),
      budget_fit_share: dong.share,
      n: dong.n,
      fallback: dong.fallback,
      source: 'median' as const,
    },
    commute: { minutes, transfers, mode, legs },
    nearest_station: {
      id: `mock:${dong.station}`,
      name: dong.station,
      lines: dong.lines,
      walk_min: dong.walk,
      far_from_station: dong.far,
    },
    amenity: { convenience_store: dong.amenity[0], cafe: dong.amenity[1], clinic: dong.amenity[2] },
    reason: {
      text:
        `${dong.name}의 월세 중앙값은 ${rent}만원(보증금 ${deposit.toLocaleString('ko-KR')}만원)입니다. ` +
        (mode === 'walk_only'
          ? `목적지까지 걸어서 ${minutes}분 걸립니다.`
          : `${dong.station}까지 걸어서 ${dong.walk}분, 목적지까지 지하철로 ${minutes}분(환승 ${transfers}회) 걸립니다.`) +
        FALLBACK_TEXT[dong.fallback] +
        unknownScoreText(dong),
      source: 'template' as const,
    },
    // S10a 자료가 없어 모른다(S10b 계약: 안심 중요도와 상관없이 항상 있다).
    safety: { band: null, cctv_count: null, bell_count: null },
  }
}

function emptyReason(budgetOk: number, commuteOk: number): EmptyReason {
  if (budgetOk > 0 && commuteOk === 0) return 'NO_AREA_IN_COMMUTE'
  if (commuteOk > 0 && budgetOk === 0) return 'NO_AREA_IN_BUDGET'
  return 'NO_AREA_IN_BOTH'
}

export function recommendNow(req: AreaRequest): AreaResponse {
  if (!inSeoul(req.destination)) return VALIDATION_ERROR_FIXTURE
  // S4처럼 합이 100이 아니면 비율로 맞추고, 모두 0이면 거부한다.
  const total = FACTORS.reduce((s, k) => s + req.weights[k], 0)
  if (total === 0 && !req.weights.safety) return validationError('중요도가 모두 0입니다.', ['weights'])

  const destination = nearestDestination(req.destination)
  const commutes = COMMUTES[destination]
  const all = DONGS.filter((dong) => commutes[dong.adm_cd10]).map((dong) =>
    toArea(dong, commutes[dong.adm_cd10], req.area_band),
  )
  const fitsBudget = (a: (typeof all)[number]) =>
    a.rent.median_rent <= req.budget.max_rent && a.rent.median_deposit <= req.budget.max_deposit
  const fitsCommute = (a: (typeof all)[number]) => a.commute.minutes <= req.max_commute_min
  const candidates = all.filter((a) => fitsBudget(a) && fitsCommute(a))

  const areas: Area[] = candidates
    .map((a) => ({ ...a, score: Math.round(weighted(a.breakdown, req.weights, total) * 10) / 10 }))
    .sort((a, b) => b.score - a.score)
    .slice(0, req.limit)
    .map((a, i) => ({ rank: i + 1, ...a }))

  return {
    success: true,
    data: { areas },
    error: null,
    meta: {
      ...MOCK_META,
      commute: {
        mode: 'subway',
        dest_far_from_station: false,
        walk_only: areas.filter((a) => a.commute.mode === 'walk_only').length,
        unreachable: UNREACHABLE[destination].length,
      },
      candidates: candidates.length,
      ...mockSafetyMeta(req.weights, total, candidates.length),
      scores_missing: areas.filter((a) => a.breakdown.station === null || a.breakdown.amenity === null).length,
      empty_reason: areas.length
        ? null
        : emptyReason(all.filter(fitsBudget).length, all.filter(fitsCommute).length),
    },
  }
}

// S6b 건물 추천. 지역 조건 검증은 S4와 같은 recommendNow로 하고(API도 S4 검증기를 쓴다), 대상 동·건축연도를 더 본다.
const ADM_CD10 = /^11\d{8}$/
const BUILD_YEAR = [1900, 2100] as const
const MAX_DONGS = 10
export function recommendBuildingsNow(req: BuildingRequest): BuildingResponse {
  const { adm_cd10s: codes, min_build_year: floor, ...area } = req
  const base = recommendNow(area)
  if (!base.success) return base
  if (codes.length < 1 || codes.length > MAX_DONGS || new Set(codes).size !== codes.length)
    return validationError('대상 행정동은 서로 다른 1~10개여야 합니다.', ['adm_cd10s'])
  const bad = codes.findIndex((cd) => !ADM_CD10.test(cd) || !KNOWN_DONG_CODES.has(cd))
  if (bad >= 0) return validationError('알 수 없는 행정동 코드입니다.', [`adm_cd10s.${bad}`])
  if (floor != null && (!Number.isInteger(floor) || floor < BUILD_YEAR[0] || floor > BUILD_YEAR[1]))
    return validationError('건축연도 하한은 1900~2100 사이여야 합니다.', ['min_build_year'])
  return buildingsEnvelope(req, COMMUTES[nearestDestination(req.destination)])
}

const abortError = () => new DOMException('요청이 취소되었습니다.', 'AbortError')

// API처럼 실패는 422 봉투로 낸다(목업이 내는 오류는 입력 검증뿐이다).
const statusOf = (res: { success: boolean }) => (res.success ? 200 : 422)

// 목업 지연. 실제 클라이언트처럼 호출자가 취소하면 AbortError로 reject한다.
function delayed<T>(delayMs: number, signal: AbortSignal | undefined, make: () => T): Promise<T> {
  return new Promise((resolve, reject) => {
    if (signal?.aborted) return reject(abortError())
    const timer = setTimeout(() => resolve(make()), delayMs)
    signal?.addEventListener('abort', () => {
      clearTimeout(timer)
      reject(abortError())
    })
  })
}

export function createMockRecommend(delayMs: number): RecommendAreas {
  return (req, signal) =>
    delayed(delayMs, signal, () => {
      const res = recommendNow(req)
      return fromEnvelope(statusOf(res), res)
    })
}

export function createMockRecommendBuildings(delayMs: number): RecommendBuildings {
  return (req, signal) =>
    delayed(delayMs, signal, () => {
      const res = recommendBuildingsNow(req)
      return fromBuildingEnvelope(statusOf(res), res)
    })
}

// 조건 완화 제안에 쓰는 후보 수. 실제 API처럼 비동기이고, 오류는 0이 아니라 reject로 알린다.
export async function countCandidates(req: AreaRequest, signal?: AbortSignal): Promise<number> {
  if (signal?.aborted) throw abortError()
  const res = recommendNow(req)
  if (!res.success) throw new Error(res.error.message)
  return res.meta.candidates
}

// 예시 지점은 동 경계 안에 임의로 배치했다. 이 좌표는 실제 시설 위치와 무관하다.
const sampleFacilities: Record<string, Pick<SafetyFacilitiesData, 'cctv' | 'bell'> | undefined> = {
  '1162059500': { cctv: [{ lat: 37.477, lng: 126.944 }], bell: [] },
  '1162058500': { cctv: null, bell: [{ lat: 37.467, lng: 126.960 }] },
  '1162057500': { cctv: [], bell: [] },
}

export function safetyFacilitiesNow(admCd10: string): SafetyFacilitiesResponse {
  if (!KNOWN_DONG_CODES.has(admCd10)) return validationError('알 수 없는 행정동 코드입니다.', ['adm_cd10'])
  return { success: true, data: { adm_cd10: admCd10, ...(sampleFacilities[admCd10] ?? { cctv: null, bell: null }) }, error: null, meta: null }
}

// 추천과 후보 수를 한 객체로 묶어 실제 클라이언트와 함께 바꿔 끼운다. 숫자는 지어낸 값이라 isSample이다.
export const mockClient: AreaClient = {
  isSample: true,
  getSafetyFacilities: (admCd10, signal) => delayed(MOCK_DELAY_MS, signal, () => {
    const res = safetyFacilitiesNow(admCd10)
    return fromSafetyFacilitiesEnvelope(statusOf(res), res, admCd10)
  }),
  recommend: createMockRecommend(MOCK_DELAY_MS),
  countCandidates,
  recommendBuildings: createMockRecommendBuildings(MOCK_DELAY_MS),
}
