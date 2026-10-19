// docs/plan.md 부록 A의 계약 초안. S4부터는 docs/api/openapi.json이 기준이다.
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
  | { mode: 'walk'; minutes: number; to_station?: string; from_station?: string }
  | { mode: 'ride'; line: LineId; from_station: string; to_station: string; stops: number; minutes: number }
  | { mode: 'transfer'; station: string; minutes: number }

// walk_only: 걷기만으로 가는 동(legs는 걷기 하나).
export type CommuteMode = 'subway' | 'walk_only'

export interface Area {
  rank: number
  adm_cd10: string
  name: string
  score: number
  breakdown: Weights
  rent: {
    median_rent: number
    median_deposit: number
    budget_fit_share: number
    n: number
    fallback: RentFallback
  }
  commute: { minutes: number; transfers: number; mode: CommuteMode; legs: CommuteLeg[] }
  nearest_station: { id: string; name: string; lines: LineId[]; walk_min: number; far_from_station: boolean }
  amenity: Record<string, number>
  reason: { text: string; source: 'template' | 'llm' }
}

export type EmptyReason = 'NO_AREA_IN_BUDGET' | 'NO_AREA_IN_COMMUTE' | 'NO_AREA_IN_BOTH'

export interface AreaMeta {
  rent_period: string
  sources: { rent: string; conversion_rate: { as_of: string; stale: boolean } }
  candidates: number
  empty_reason: EmptyReason | null
}

export interface ApiError {
  code: string
  message: string
  fields?: string[]
}

export type Envelope<T, M> =
  | { success: true; data: T; error: null; meta: M }
  | { success: false; data: null; error: ApiError; meta: null }

export type AreaResponse = Envelope<{ areas: Area[] }, AreaMeta>

// S5b에서 실제 API 클라이언트로 바꿔 끼우는 경계.
export type RecommendAreas = (request: AreaRequest, signal?: AbortSignal) => Promise<AreaResponse>
