import { PRESET_DESTINATIONS } from '../lib/form'
import { FACTORS } from '../lib/weights'
import { COMMUTES, DONGS, MOCK_META, type DongFixture } from './fixtures'
import type { Area, AreaBand, AreaRequest, AreaResponse, CommuteLeg, CommuteMode, EmptyReason, LatLng, RecommendAreas } from './types'

// 부록 A 계약을 흉내 내는 목업 클라이언트. S5b에서 같은 RecommendAreas 타입의 실제 클라이언트로 바꾼다.
// 목적지 좌표는 계산에만 쓰고 어디에도 남기지 않는다.

export const MOCK_DELAY_MS = 400

// 서울 경계 상자(S4의 Pydantic 검증과 같은 의도).
const SEOUL_BOUNDS = { minLat: 37.41, maxLat: 37.72, minLng: 126.76, maxLng: 127.19 }

const BAND_FACTOR: Record<AreaBand, { rent: number; deposit: number }> = {
  le33: { rent: 1, deposit: 1 },
  '33to60': { rent: 1.4, deposit: 1.5 },
  gt60: { rent: 1.9, deposit: 2.5 },
}

const FALLBACK_TEXT = { dong: '', gu: ' 표본이 적어 구 단위 값을 썼습니다.', seoul: ' 표본이 적어 서울 전체 값을 썼습니다.' }

export const VALIDATION_ERROR_FIXTURE = {
  success: false,
  data: null,
  error: { code: 'VALIDATION_ERROR', message: '목적지가 서울 밖에 있습니다. 서울 안의 장소를 고르세요.', fields: ['destination'] },
  meta: null,
} as const satisfies AreaResponse

const validationError = (message: string, fields: string[]): AreaResponse => ({
  success: false,
  data: null,
  error: { code: 'VALIDATION_ERROR', message, fields },
  meta: null,
})

function inSeoul({ lat, lng }: LatLng): boolean {
  const b = SEOUL_BOUNDS
  return lat >= b.minLat && lat <= b.maxLat && lng >= b.minLng && lng <= b.maxLng
}

// shortcut: 가장 가까운 페르소나 역의 통근표를 쓴다. S5b에서 실제 API로 바뀐다.
function nearestCommutes({ lat, lng }: LatLng) {
  const dist = PRESET_DESTINATIONS.map((p) => (p.lat - lat) ** 2 + (p.lng - lng) ** 2)
  return COMMUTES[dist.indexOf(Math.min(...dist))]
}

const commuteScore = (minutes: number) => Math.max(0, Math.min(100, Math.round(100 - (minutes - 5) * 2)))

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
    breakdown: { cost: dong.cost, commute: commuteScore(minutes), station: dong.stationScore, amenity: dong.amenityScore },
    rent: { median_rent: rent, median_deposit: deposit, budget_fit_share: dong.share, n: dong.n, fallback: dong.fallback },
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
        FALLBACK_TEXT[dong.fallback],
      source: 'template' as const,
    },
  }
}

function emptyReason(budgetOk: number, commuteOk: number): EmptyReason {
  if (budgetOk > 0 && commuteOk === 0) return 'NO_AREA_IN_COMMUTE'
  if (commuteOk > 0 && budgetOk === 0) return 'NO_AREA_IN_BUDGET'
  return 'NO_AREA_IN_BOTH'
}

export function recommendNow(req: AreaRequest): AreaResponse {
  if (!inSeoul(req.destination)) return VALIDATION_ERROR_FIXTURE
  if (FACTORS.reduce((s, k) => s + req.weights[k], 0) !== 100)
    return validationError('중요도의 합이 100이 아닙니다.', ['weights'])

  const commutes = nearestCommutes(req.destination)
  const all = DONGS.filter((dong) => commutes[dong.adm_cd10]).map((dong) =>
    toArea(dong, commutes[dong.adm_cd10], req.area_band),
  )
  const fitsBudget = (a: (typeof all)[number]) =>
    a.rent.median_rent <= req.budget.max_rent && a.rent.median_deposit <= req.budget.max_deposit
  const fitsCommute = (a: (typeof all)[number]) => a.commute.minutes <= req.max_commute_min
  const candidates = all.filter((a) => fitsBudget(a) && fitsCommute(a))

  const areas: Area[] = candidates
    .map((a) => ({ ...a, score: Math.round(FACTORS.reduce((s, k) => s + a.breakdown[k] * req.weights[k], 0) / 10) / 10 }))
    .sort((a, b) => b.score - a.score)
    .slice(0, req.limit)
    .map((a, i) => ({ rank: i + 1, ...a }))

  return {
    success: true,
    data: { areas },
    error: null,
    meta: {
      ...MOCK_META,
      candidates: candidates.length,
      empty_reason: areas.length
        ? null
        : emptyReason(all.filter(fitsBudget).length, all.filter(fitsCommute).length),
    },
  }
}

const abortError = () => new DOMException('요청이 취소되었습니다.', 'AbortError')

export function createMockRecommend(delayMs: number): RecommendAreas {
  return (req, signal) =>
    new Promise((resolve, reject) => {
      if (signal?.aborted) return reject(abortError())
      const timer = setTimeout(() => resolve(recommendNow(req)), delayMs)
      signal?.addEventListener('abort', () => {
        clearTimeout(timer)
        reject(abortError())
      })
    })
}

export const recommendAreas: RecommendAreas = createMockRecommend(MOCK_DELAY_MS)

// 조건 완화 제안에 쓰는 후보 수(목업 즉시 계산). S5b에서는 API로 세는 함수로 바꾼다.
export function countCandidates(req: AreaRequest): number {
  const res = recommendNow(req)
  return res.success ? res.meta.candidates : 0
}
