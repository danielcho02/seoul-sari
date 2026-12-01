import { EXPECTED_SOURCE_LABELS, won } from '../lib/buildings'
import { STATION_COORDS } from '../lib/stations'
import { DEFAULT_WEIGHTS, FACTORS } from '../lib/weights'
import { DONGS, MOCK_META, type DongFixture } from './fixtures'
import type { AreaBand, AreaMeta, AreaRequest, Building, BuildingDong, BuildingRequest, BuildingResponse, BuildingType, CommuteLeg, ExpectedSource, Funnel, ShortageReason } from './types'

// S6b 건물 목업. 동 목업(fixtures.ts)마다 아래 템플릿 7개로 건물을 만든다(실측 아님).
// 화면이 그려야 하는 경우가 모두 나오게 짰다: 건물·동 기준 통근, 저장 좌표 있음·없음(좌표 없는 아파트 포함),
// 작은 표본, 건축연도 모름, 예상 월세 출처 셋, 후보가 모자란 동(SPARSE·필터). mockBuildings.test.ts가 확인한다.

export const BAND_FACTOR: Record<AreaBand, { rent: number; deposit: number }> = {
  le33: { rent: 1, deposit: 1 },
  '33to60': { rent: 1.4, deposit: 1.5 },
  gt60: { rent: 1.9, deposit: 2.5 },
}

export const commuteScore = (minutes: number) => Math.max(0, Math.min(100, Math.round(100 - (minutes - 5) * 2)))

// S4 점수: 모르는 교통·생활편의 점수(null)는 중간 백분위 50으로 넣고, 분모는 늘 중요도 전체 합이다.
// (S4·S6b는 후보끼리 백분위를 낸다. 목업 점수는 지어낸 고정값이라 백분위 계산은 흉내 내지 않는다.)
export const NEUTRAL_SCORE = 50
export function weighted(breakdown: Record<(typeof FACTORS)[number], number | null>, weights: AreaRequest['weights'], total: number): number {
  // 이 목업의 모든 방범시설 자료가 결측이라 안심만 선택한 요청에는 기본 중요도를 적용한다.
  const effective = total > 0 ? weights : DEFAULT_WEIGHTS
  return FACTORS.reduce((s, k) => s + (breakdown[k] ?? NEUTRAL_SCORE) * effective[k], 0) / (total || 100)
}

export function mockSafetyMeta(weights: AreaRequest['weights'], total: number, candidates: number): Pick<AreaMeta, 'safety_ranking'> {
  if (!weights.safety || !candidates) return {}
  return { safety_ranking: total > 0 ? 'unavailable' : 'fallback_unavailable' }
}

// S6b sari.api.buildings의 MIN_CANDIDATES·SMALL_SAMPLE과 같은 값.
export const MIN_CANDIDATES = 5
const SMALL_SAMPLE = 10
const RENT_MODEL = { as_of: '2026-09-01', base_date: '2026-08-31' }

interface Template {
  type: BuildingType
  // null = 연립다세대처럼 건물명이 지번으로 채워진 경우(D2). 화면에는 지번이 이름으로 보인다.
  name: string | null
  rent: number
  deposit: number
  area: number
  year: number | null
  n: number
  // 저장 좌표(D1: OA-15818 아파트만). 있으면 통근·역·편의시설이 건물 기준이다.
  located: boolean
  source: ExpectedSource
  walk: number
}

const TEMPLATES: readonly Template[] = [
  { type: 'apartment', name: '청솔', rent: 6, deposit: 1.2, area: 29.8, year: 2016, n: 18, located: true, source: 'model', walk: -2 },
  { type: 'officetel', name: '스카이뷰', rent: 2, deposit: 1, area: 21.5, year: 2019, n: 24, located: false, source: 'baseline', walk: 0 },
  { type: 'rowhouse', name: null, rent: -6, deposit: 0.6, area: 26.4, year: 2004, n: 6, located: false, source: 'recent_median', walk: 0 },
  // 좌표를 매칭하지 못한 아파트: 유형이 아파트여도 동 기준이다.
  { type: 'apartment', name: '한빛', rent: 4, deposit: 1, area: 31.2, year: null, n: 12, located: false, source: 'recent_median', walk: 0 },
  { type: 'officetel', name: '리버뷰', rent: 0, deposit: 0.8, area: 19.8, year: 2012, n: 9, located: false, source: 'model', walk: 0 },
  { type: 'rowhouse', name: '해오름빌라', rent: -3, deposit: 0.7, area: 30.1, year: 1998, n: 14, located: false, source: 'baseline', walk: 0 },
  { type: 'apartment', name: '푸른숲', rent: 9, deposit: 1.5, area: 32.9, year: 2009, n: 11, located: true, source: 'recent_median', walk: 3 },
]
const TYPE_SUFFIX: Record<BuildingType, string> = { apartment: 'apt', officetel: 'oft', rowhouse: 'row' }
const BAND_AREA: Record<AreaBand, number> = { le33: 0, '33to60': 20, gt60: 45 }
// 후보 건물이 3개뿐인 동(FEW_BUILDINGS).
const SPARSE = new Set(['1162077500', '1111057000'])
// 60㎡ 초과 통계는 아파트에만 있다(FEW_IN_AREA_BAND).
const hasBand = (t: Template, band: AreaBand) => band !== 'gt60' || t.type === 'apartment'

const clamp = (n: number) => Math.max(0, Math.min(100, Math.round(n)))
const roundTo = (n: number, step: number) => Math.round(n / step) * step
const guOf = (name: string) => name.split(' ')[0]

interface Draft {
  building: Omit<Building, 'rank' | 'score' | 'breakdown' | 'reason' | 'safety'>
  // 건물 보증금 p75(지어낸 값). 예상 월세 단계 상한에 쓴다(shownStep).
  depositP75: number
  year: number | null
  stationScore: number | null
  amenityScore: number | null
}

// shortcut: 주소는 "구 + 행정동 이름 + 지번"으로 지어냈다(법정동이 아니다). 실제 값은 API의 지번 주소다.
function draft(dong: DongFixture, t: Template, i: number, band: AreaBand, legs: CommuteLeg[] | undefined): Draft {
  const f = BAND_FACTOR[band]
  const rent = Math.round((dong.rent + t.rent) * f.rent)
  const deposit = roundTo(dong.deposit * t.deposit * f.deposit, 50)
  const jibun = `${100 + i * 7}-${i + 1}`
  const address = `서울특별시 ${dong.name} ${jibun}`
  const [lat, lng] = STATION_COORDS[dong.station] ?? [37.5665, 126.978]
  const walk = t.located ? Math.max(1, dong.walk + t.walk) : dong.walk
  const dongMinutes = legs?.reduce((s, l) => s + l.minutes, 0)
  const minutes = dongMinutes === undefined ? undefined : t.located ? dongMinutes - dong.walk + walk : dongMinutes
  const basis = t.located ? ('building' as const) : ('dong' as const)
  const [store, cafe, clinic] = dong.amenity
  return {
    depositP75: roundTo(deposit * 1.5, 50),
    year: t.year,
    stationScore: t.located ? clamp(100 - walk * 6) : dong.stationScore,
    amenityScore: t.located && dong.amenityScore !== null ? clamp(dong.amenityScore + 5) : dong.amenityScore,
    building: {
      building_id: `${dong.adm_cd10}${String(i).padStart(9, '0')}-${TYPE_SUFFIX[t.type]}`,
      name: t.name ? `${guOf(dong.name).replace('구', '')} ${t.name}` : jibun,
      type: t.type,
      address,
      location: t.located ? { lat: lat + 0.0011 * (i + 1), lng: lng - 0.0009 * (i + 1) } : null,
      area_band: band,
      area_m2: Math.round((t.area + BAND_AREA[band]) * 10) / 10,
      build_year: t.year,
      recent: recentOf(t, i, rent, deposit),
      expected: expected(t.source, rent, deposit),
      station: { id: `mock:${dong.station}`, name: dong.station, lines: dong.lines, walk_min: walk, distance_m: walk * 70, far_from_station: t.located ? walk > 15 : dong.far, basis },
      // 닿지 않는 동은 퍼널의 통근 단계에서 빠진다(아래 minutes가 없으면 후보가 아니다).
      commute: { minutes: minutes ?? 0, transfers: legs?.filter((l) => l.mode === 'transfer').length ?? 0, mode: legs?.some((l) => l.mode === 'ride') ? 'subway' : 'walk_only', basis },
      amenity: t.located
        ? { counts: { convenience_store: Math.ceil(store / 4) + i, cafe: Math.ceil(cafe / 4), clinic: clinic === null ? null : Math.ceil(clinic / 3) }, basis }
        : { counts: { convenience_store: store, cafe, clinic }, basis },
    },
  }
}

function recentOf(t: Template, i: number, rent: number, deposit: number): Building['recent'] {
  return {
    median_rent: rent,
    median_deposit: deposit,
    rent_p25: Math.max(1, rent - 3),
    rent_p75: rent + 4,
    n: t.n,
    latest_contract: `2026-08-${String(10 + i).padStart(2, '0')}`,
    small_sample: t.n < SMALL_SAMPLE,
  }
}

// model·baseline은 보증금 단계 5개(전환율 5.5%로 월세를 낮춘다), recent_median은 최근 중앙값 한 단계.
// shown은 요청의 보증금 상한을 알아야 해서 scored가 채운다.
function expected(source: ExpectedSource, rent: number, deposit: number): Building['expected'] {
  if (source === 'recent_median') return { source, steps: [{ deposit, rent }], shown: null }
  const bump = source === 'baseline' ? 1 : 0
  const steps = [500, 1000, 2000, 3000, 5000].map((d) => ({ deposit: d, rent: Math.max(1, Math.round(rent + bump + ((deposit - d) * 5.5) / 100 / 12)) }))
  return { source, steps, shown: null }
}

// sari.recommend_buildings.shown_step의 목업 거울(#95, PRD 5.5). 실제 값은 API가 정한다.
const QUANTILE_SAMPLE = 5
function shownStep(d: Draft, maxDeposit: number): Building['expected']['shown'] {
  const { expected: e, recent } = d.building
  const affordable = e.steps.filter((s) => s.deposit <= maxDeposit)
  if (!affordable.length) return null
  if (e.source === 'recent_median') return affordable[affordable.length - 1]
  const q = recent.n >= QUANTILE_SAMPLE ? d.depositP75 : recent.median_deposit
  const under = affordable.filter((s) => s.deposit <= q)
  return under.length ? under[under.length - 1] : affordable[0]
}

const FUNNEL_REASONS: [keyof Funnel, ShortageReason][] = [
  ['buildings', 'FEW_BUILDINGS'],
  ['area_band', 'FEW_IN_AREA_BAND'],
  ['budget', 'FEW_IN_BUDGET'],
  ['build_year', 'FEW_IN_BUILD_YEAR'],
  ['commute', 'FEW_IN_COMMUTE'],
]

// 하드 필터 퍼널: 요청 유형 → 선호 면적 통계 → 예산 → 건축연도 하한 → 통근 상한. 단계마다 남은 수를 센다.
const ALL_TYPES = ['apartment', 'officetel', 'rowhouse', 'detached'] as const
function filterDong(req: BuildingRequest, dong: DongFixture, legs: CommuteLeg[] | undefined) {
  const types = req.housing_types ?? ALL_TYPES
  const pool = (SPARSE.has(dong.adm_cd10) ? TEMPLATES.slice(0, 3) : TEMPLATES).map((t, i) => [t, i] as const)
  const typed = pool.filter(([t]) => (types as string[]).includes(t.type))
  const banded = typed.filter(([t]) => hasBand(t, req.area_band))
  const drafts = banded.map(([t, i]) => draft(dong, t, i, req.area_band, legs))
  const inBudget = drafts.filter((d) => d.building.recent.median_rent <= req.budget.max_rent && d.building.recent.median_deposit <= req.budget.max_deposit)
  const floor = req.min_build_year
  const inYear = inBudget.filter((d) => floor == null || (d.year !== null && d.year >= floor))
  const passed = legs ? inYear.filter((d) => d.building.commute.minutes <= req.max_commute_min) : []
  const funnel: Funnel = { buildings: typed.length, area_band: banded.length, budget: inBudget.length, build_year: inYear.length, commute: passed.length }
  const onlyDetached = types.every((t) => t === 'detached')
  const reason = onlyDetached ? 'NO_BUILDING_TYPE' : passed.length >= MIN_CANDIDATES ? null : (FUNNEL_REASONS.find(([k]) => funnel[k] < MIN_CANDIDATES)?.[1] ?? null)
  return { passed, funnel, reason }
}

function scored(d: Draft, req: BuildingRequest, total: number): Omit<Building, 'rank'> {
  const b = d.building
  const breakdown = { cost: clamp(100 - (b.recent.median_rent - 30) * 2.5), commute: commuteScore(b.commute.minutes), station: d.stationScore, amenity: d.amenityScore, safety: null }
  const score = Math.round(weighted(breakdown, req.weights, total) * 10) / 10
  const withShown = { ...b, expected: { ...b.expected, shown: shownStep(d, req.budget.max_deposit) } }
  // S10a 자료가 없어 모른다. basis는 좌표가 있으면 building(S10b 계약).
  const safety = { band: null, cctv_count: null, bell_count: null, basis: b.location ? ('building' as const) : ('dong' as const) }
  return { ...withShown, score, breakdown, reason: { text: reasonText(withShown), source: 'template' }, safety }
}

function reasonText(b: Draft['building']): string {
  const basis = b.commute.basis === 'dong' ? '(동 기준)' : ''
  const sample = b.recent.small_sample ? ` 최근 거래가 ${b.recent.n}건뿐이라 동 시세와 함께 보세요.` : ''
  const step = b.expected.shown
  const estimate = step && b.expected.source !== 'recent_median'
    ? `보증금 ${won(step.deposit, 1)}원이면 예상 월세는 ${won(step.rent)}원입니다(${EXPECTED_SOURCE_LABELS[b.expected.source]}). `
    : ''
  return (
    `최근 12개월 월세 중앙값은 ${b.recent.median_rent}만원(보증금 ${b.recent.median_deposit.toLocaleString('ko-KR')}만원)입니다. ` +
    estimate +
    `${b.station.name}까지 걸어서 ${b.station.walk_min}분${basis}, 목적지까지 ${b.commute.minutes}분${basis} 걸립니다.` +
    sample
  )
}

function toDong(req: BuildingRequest, dong: DongFixture, legs: CommuteLeg[] | undefined, total: number): BuildingDong {
  const f = BAND_FACTOR[req.area_band]
  const { passed, funnel, reason } = filterDong(req, dong, legs)
  const minutes = legs?.reduce((s, l) => s + l.minutes, 0)
  const buildings = passed
    .map((d) => scored(d, req, total))
    .sort((a, b) => b.score - a.score || a.building_id.localeCompare(b.building_id))
    .slice(0, req.limit)
    .map((b, i) => ({ rank: i + 1, ...b }))
  return {
    adm_cd10: dong.adm_cd10,
    name: dong.name,
    rent: { median_rent: Math.round(dong.rent * f.rent), median_deposit: Math.round(dong.deposit * f.deposit), n: dong.n, fallback: dong.fallback },
    commute:
      legs && minutes !== undefined
        ? { minutes, transfers: legs.filter((l) => l.mode === 'transfer').length, mode: legs.some((l) => l.mode === 'ride') ? 'subway' : 'walk_only' }
        : null,
    candidates: passed.length,
    funnel,
    shortage_reason: reason,
    buildings,
  }
}

// 검증을 통과한 요청만 받는다(mockClient.recommendBuildingsNow). commutes는 가장 가까운 페르소나 목적지의 통근표다.
export function buildingsEnvelope(req: BuildingRequest, commutes: Readonly<Record<string, CommuteLeg[]>>): BuildingResponse {
  const total = FACTORS.reduce((s, k) => s + req.weights[k], 0)
  const dongs = req.adm_cd10s.map((cd) => toDong(req, DONGS.find((d) => d.adm_cd10 === cd)!, commutes[cd], total))
  const returned = dongs.flatMap((d) => d.buildings)
  const candidates = dongs.reduce((s, d) => s + d.candidates, 0)
  return {
    success: true,
    data: { dongs },
    error: null,
    meta: {
      rent_period: MOCK_META.rent_period,
      sources: { ...MOCK_META.sources, rent_model: RENT_MODEL, rent_model_status: 'ok' },
      commute: {
        mode: 'subway',
        dest_far_from_station: false,
        building_basis: returned.filter((b) => b.commute.basis === 'building').length,
        dong_basis: returned.filter((b) => b.commute.basis === 'dong').length,
      },
      candidates,
      ...mockSafetyMeta(req.weights, total, candidates),
      min_candidates: MIN_CANDIDATES,
      detached_dong_only: (req.housing_types ?? ALL_TYPES).includes('detached'),
    },
  }
}

export const KNOWN_DONG_CODES: ReadonlySet<string> = new Set(DONGS.map((d) => d.adm_cd10))
