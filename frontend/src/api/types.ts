// 계약 타입은 손으로 쓰지 않는다. S4 docs/api/openapi.json → `npm run gen:api` → schema.gen.ts에서 이름만 붙여 다시 내보낸다.
// 계약·사본·생성 파일이 같은지는 codegen.test.ts가, 목업 응답이 계약에 맞는지는 contract.test.ts가 본다.
// 금액은 만원, 시간은 분, 비율은 0~1.
import type { components } from './schema.gen'

type Schemas = components['schemas']

export type AreaRequest = Schemas['AreaRequest']
export type LatLng = Schemas['Destination']
export type Weights = Schemas['Weights']
// 상세 점수와 기존 목업 순위에서 쓰는 네 항목. 안심 백분위는 화면에 표시하지 않는다.
export type FactorKey = Exclude<keyof Weights, 'safety'>
export type AreaBand = AreaRequest['area_band']
export type HousingType = NonNullable<AreaRequest['housing_types']>[number]

export type Area = Schemas['Area']
// 교통·생활편의 점수는 null일 수 있다 = 그 점수를 모른다(총점에는 중간값 50으로 들어간다).
export type Breakdown = Schemas['Breakdown']
export type RentFallback = Schemas['Rent']['fallback']
// 경로 한 구간. ride의 minutes에는 평균 탑승 대기가 들어 있어 구간 minutes의 합이 commute.minutes와 같다.
export type CommuteLeg = Schemas['Commute']['legs'][number]
// walk_only: 걷기만으로 가는 동(legs는 걷기 하나).
export type CommuteMode = Schemas['Commute']['mode']
export type AreaMeta = Schemas['AreaMeta']
export type EmptyReason = NonNullable<AreaMeta['empty_reason']>

export type ErrorBody = Schemas['ErrorBody']
export type ErrorCode = ErrorBody['code']
export type LineId = Schemas['RideLeg']['line']
export type AreaResponse = Schemas['AreaEnvelope'] | Schemas['ErrorEnvelope']

// S6b 건물 추천(POST /v1/recommendations/buildings). 요청은 지역 조건 + 대상 동(1~10개) + 건축연도 하한(선택).
export type BuildingRequest = Schemas['BuildingRequest']
export type Building = Schemas['Building']
export type BuildingType = Building['type']
export type BuildingDong = Schemas['BuildingDong']
export type BuildingMeta = Schemas['BuildingMeta']
export type DongRent = Schemas['DongRent']
export type Funnel = Schemas['Funnel']
// building = 저장 좌표(D1: OA-15818 아파트) 기준, dong = 동 대표점 값(화면에 "동 기준"으로 밝힌다).
export type Basis = Schemas['BuildingCommute']['basis']
export type ShortageReason = NonNullable<BuildingDong['shortage_reason']>
export type ExpectedSource = Schemas['Expected']['source']
export type RentModelStatus = Schemas['BuildingSources']['rent_model_status']
export type BuildingResponse = Schemas['BuildingEnvelope'] | Schemas['ErrorEnvelope']

// 생성 타입은 런타임 값을 만들지 않는다. 화면이 순회하는 열거값만 여기 두고, 생성된 유니언과 같은지 컴파일 때 확인한다.
// 어긋나면 아래 두 별칭이 tsc 오류를 낸다(런타임 코드 없음).
// any는 무엇과도 같다고 나오므로 따로 막는다.
type IsAny<T> = 0 extends 1 & T ? true : false
type Same<A, B> = IsAny<A> extends true ? false : IsAny<B> extends true ? false : [A] extends [B] ? ([B] extends [A] ? true : false) : false
type Assert<T extends true> = T

// 노선 id. public/data/subway_osm.geojson의 line 값과 같다.
export const LINE_IDS = ['1', '2', '3', '4', '5', '6', '7', '8', '9', '신분당', '경의중앙', '공항철도', '수인분당', '경춘', '우이신설', '신림'] as const
export type LineIdsMatchContract = Assert<Same<(typeof LINE_IDS)[number], LineId>>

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
export type ErrorCodesMatchContract = Assert<Same<(typeof ERROR_CODES)[number], ErrorCode>>

// 퍼널 단계는 계약 순서(하드 필터 순서)다. 화면은 이 순서로 단계별 남은 수를 보인다.
export const FUNNEL_STEPS = ['buildings', 'area_band', 'budget', 'build_year', 'commute'] as const
export type FunnelStepsMatchContract = Assert<Same<(typeof FUNNEL_STEPS)[number], keyof Funnel>>
export const SHORTAGE_REASONS = ['NO_BUILDING_TYPE', 'FEW_BUILDINGS', 'FEW_IN_AREA_BAND', 'FEW_IN_BUDGET', 'FEW_IN_BUILD_YEAR', 'FEW_IN_COMMUTE'] as const
export type ShortageReasonsMatchContract = Assert<Same<(typeof SHORTAGE_REASONS)[number], ShortageReason>>
export const EXPECTED_SOURCES = ['model', 'baseline', 'recent_median'] as const
export type ExpectedSourcesMatchContract = Assert<Same<(typeof EXPECTED_SOURCES)[number], ExpectedSource>>

// ── 화면이 받는 결과(계약 밖, 클라이언트가 만든다) ──
// validation: 422(입력 필드 경로가 fields에 있다). server: 그 밖의 HTTP 오류·봉투가 아닌 응답.
// timeout: 제한 시간 안에 답이 없었다. network: 응답을 아예 못 받았다(오프라인·DNS·CORS).
export type ApiErrorKind = 'validation' | 'server' | 'timeout' | 'network'
// TIMEOUT·NETWORK_ERROR·BAD_RESPONSE(봉투가 아니거나 모르는 코드)는 클라이언트가 붙인다.
export type ClientErrorCode = 'TIMEOUT' | 'NETWORK_ERROR' | 'BAD_RESPONSE'

export interface ApiError {
  kind: ApiErrorKind
  code: ErrorCode | ClientErrorCode
  // HTTP 상태. 응답을 못 받았으면 null.
  status: number | null
  // 화면에 그대로 보이는 한국어 문장. API 메시지는 고정 문구라 그대로 쓰고, 응답 본문·예외 메시지는 옮기지 않는다.
  message: string
  fields: string[]
}

export type FailedResult = { ok: false; error: ApiError }
export type SafetyFacilitiesData = Schemas['SafetyFacilitiesData']
export type SafetyFacilitiesResponse = Schemas['SafetyFacilitiesEnvelope'] | Schemas['ErrorEnvelope']
export type SafetyFacilitiesResult = { ok: true; data: SafetyFacilitiesData } | FailedResult
export type AreaResult = { ok: true; areas: Area[]; meta: AreaMeta } | FailedResult
export type BuildingResult = { ok: true; dongs: BuildingDong[]; meta: BuildingMeta } | FailedResult

// 호출한 쪽이 signal로 취소하면 AbortError로 reject한다(결과를 쓸 곳이 없다). 그 밖의 실패는 AreaResult로 돌려준다.
export type ExplanationRequest = Schemas['ExplanationRequest']
export type ExplainAreas = (areas: Area[], signal: AbortSignal) => Promise<ReadonlyMap<string, string>>
export type RecommendAreas = (request: AreaRequest, signal?: AbortSignal) => Promise<AreaResult>
export type RecommendBuildings = (request: BuildingRequest, signal?: AbortSignal) => Promise<BuildingResult>

// 목업과 실제 API 클라이언트가 같이 따르는 경계(config.ts의 pickClient가 고른다). 추천과 조건 넓히기 후보 수를 같은 출처에서 낸다.
export interface AreaClient {
  // 지어낸 예시 데이터면 true. 화면이 배너를 띄우고 실거래 문구·출처를 숨긴다.
  isSample: boolean
  getSafetyFacilities: (admCd10: string, signal?: AbortSignal) => Promise<SafetyFacilitiesResult>
  explainAreas?: ExplainAreas
  recommend: RecommendAreas
  // 조건을 넓혔을 때의 후보 수. 실패하면 reject한다(0으로 바꾸지 않는다). 화면은 그 칩을 숨긴다.
  countCandidates: (request: AreaRequest, signal?: AbortSignal) => Promise<number>
  // 동 상세의 건물 후보. 대상 동을 한 요청에 묶어 보낸다(스로틀 2 rps — 동마다 따로 부르지 않는다).
  recommendBuildings: RecommendBuildings
}
