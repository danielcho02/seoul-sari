// docs/plan.md 부록 A의 계약 초안. S4부터는 docs/api/openapi.json이 기준이다.
// 금액은 만원, 시간은 분, 비율은 0~1.

export type FactorKey = 'cost' | 'commute' | 'station' | 'amenity'
export type Weights = Record<FactorKey, number>
// 부록 A에는 le33만 나온다. 나머지 두 값은 S4에서 openapi.json으로 확정한다.
export type AreaBand = 'le33' | '33_60' | 'gt60'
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
  commute: { minutes: number; transfers: number }
  nearest_station: { id: string; name: string; lines: string[]; walk_min: number }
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
