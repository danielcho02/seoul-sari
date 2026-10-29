// 계약의 기준은 S4 docs/api/openapi.json이다. 사본 src/api/openapi.snapshot.json과 맞는지 contract.test.ts가 확인한다.
// 금액은 만원, 시간은 분, 비율은 0~1.

export type FactorKey = 'cost' | 'commute' | 'station' | 'amenity'
export type Weights = Record<FactorKey, number>
export type AreaBand = 'le33' | '33to60' | 'gt60'
export type HousingType = 'apartment' | 'officetel' | 'rowhouse' | 'detached'

export interface LatLng {
  lat: number
  lng: number
}

export interface AreaRequest {
  destination: LatLng
  budget: { max_deposit: number; max_rent: number }
  max_commute_min: number
  mode: 'subway'
  weights: Weights
  area_band: AreaBand
  housing_types: HousingType[]
  limit: number
}

export type RentFallback = 'dong' | 'gu' | 'seoul'

// 노선 id. public/data/subway_osm.geojson의 line 값과 같다.
export const LINE_IDS = ['1', '2', '3', '4', '5', '6', '7', '8', '9', '신분당', '경의중앙', '공항철도', '수인분당', '경춘', '우이신설', '신림'] as const
export type LineId = (typeof LINE_IDS)[number]

// 경로 한 구간. 역 이름은 '역'을 뺀 이름(subway_osm.geojson의 name)이다.
// ride의 minutes에는 평균 탑승 대기가 들어 있어 구간 minutes의 합이 commute.minutes와 같다.
export type CommuteLeg =
  | { mode: 'walk'; minutes: number; to_station?: string | null; from_station?: string | null }
  | { mode: 'ride'; line: LineId; from_station: string; to_station: string; stops: number; minutes: number }
  | { mode: 'transfer'; station: string; minutes: number }

// walk_only: 걷기만으로 가는 동(legs는 걷기 하나).
export type CommuteMode = 'subway' | 'walk_only'

// 교통·생활편의 점수는 null일 수 있다 = 그 점수를 모른다(가중합에서 빼고 계산한다).
export interface Breakdown {
  cost: number
  commute: number
  station: number | null
  amenity: number | null
}

export interface Area {
  rank: number
  adm_cd10: string
  name: string
  score: number
  breakdown: Breakdown
  rent: {
    median_rent: number
    median_deposit: number
    // 월세 + 보증금 × 전월세전환율 / 12의 중앙값. 전환율이 없으면 null.
    median_converted_rent: number | null
    budget_fit_share: number
    n: number
    fallback: RentFallback
    source: 'median'
  }
  commute: { minutes: number; transfers: number; mode: CommuteMode; legs: CommuteLeg[] }
  nearest_station: { id: string; name: string; lines: string[]; walk_min: number; far_from_station: boolean }
  // 시설 종류별 개수. null = 그 종류를 모른다.
  amenity: Record<string, number | null>
  reason: { text: string; source: 'template' }
}

export type EmptyReason = 'NO_AREA_IN_BUDGET' | 'NO_AREA_IN_COMMUTE' | 'NO_AREA_IN_BOTH'

export interface AreaMeta {
  rent_period: string
  sources: {
    rent: string
    conversion_rate: { as_of: string | null; stale: boolean; rate_pct: number | null }
    scores: string | null
  }
  commute: {
    mode: 'subway'
    // 목적지 1km 안에 역이 없어 모든 동을 도보만으로 계산했다.
    dest_far_from_station: boolean
    walk_only: number
    // 지하철로 닿지 않고 도보도 상한을 넘어 통근을 못 재서 뺀 행정동 수(전체 기준).
    unreachable: number
  }
  candidates: number
  // 점수를 몰라 가중합에서 뺀 항목이 있는 동의 수.
  scores_missing: number
  empty_reason: EmptyReason | null
}

export const ERROR_CODES = [
  'VALIDATION_ERROR',
  'NOT_FOUND',
  'METHOD_NOT_ALLOWED',
  'HTTP_ERROR',
  'DB_UNAVAILABLE',
  'COMMUTE_DATA_UNAVAILABLE',
  'RENT_DATA_UNAVAILABLE',
  'INTERNAL_ERROR',
] as const
export type ErrorCode = (typeof ERROR_CODES)[number]

export interface ErrorBody {
  code: ErrorCode
  message: string
  fields: string[]
}

// 화면이 다루는 오류. NETWORK_ERROR는 응답을 못 받았을 때 클라이언트가 만든다(계약 밖).
export type ApiError = ErrorBody | { code: 'NETWORK_ERROR'; message: string; fields: string[] }

export type Envelope<T, M> =
  | { success: true; data: T; error: null; meta: M }
  | { success: false; data: null; error: ErrorBody; meta: null }

export type AreaResponse = Envelope<{ areas: Area[] }, AreaMeta>

export type RecommendAreas = (request: AreaRequest, signal?: AbortSignal) => Promise<AreaResponse>

// S5b에서 실제 API 클라이언트로 통째로 바꿔 끼우는 경계. 추천과 조건 넓히기 후보 수를 같은 출처에서 낸다.
export interface AreaClient {
  // 지어낸 예시 데이터면 true. 화면이 배너를 띄우고 실거래 문구·출처를 숨긴다.
  isSample: boolean
  recommend: RecommendAreas
  // 조건을 넓혔을 때의 후보 수. 실패하면 reject한다(0으로 바꾸지 않는다). 화면은 그 칩을 숨긴다.
  countCandidates: (request: AreaRequest, signal?: AbortSignal) => Promise<number>
}
