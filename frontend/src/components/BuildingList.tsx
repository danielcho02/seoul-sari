import { useEffect, useId, useRef, type ReactNode, type RefObject } from 'react'
import { FUNNEL_STEPS, type ApiError, type Basis, type Building, type BuildingDong, type BuildingMeta } from '../api/types'
import type { BuildingsState } from '../hooks/useBuildings'
import { apiFieldLabel, ERROR_LABEL } from '../lib/apiErrors'
import {
  BUILDING_TYPE_LABELS,
  DONG_BASIS_LABEL,
  EXPECTED_SOURCE_LABELS,
  FUNNEL_LABELS,
  isDongBasis,
  RENT_MODEL_NOTES,
  SHORTAGE,
  won,
} from '../lib/buildings'
import { AMENITY_LABELS, FALLBACK_LABELS } from '../lib/format'
import { fieldErrorsFromApi } from '../lib/form'
import './BuildingList.css'
import { prefersReducedMotion } from '../lib/motion'
import { hasSafetyData, SAFETY_PROXY_NOTE, SAFETY_RANKING_NOTES } from '../lib/safety'
import SafetyInfo from './SafetyInfo'

interface Props {
  state: BuildingsState
  announceMissingSafety?: boolean
  maxRent?: number
  headingId?: string
  headingRef?: RefObject<HTMLHeadingElement | null>
  // 이 패널의 동. 응답에는 결과 동 전체가 들어 있다(요청 하나로 묶었다).
  admCd10: string
  selectedId: string | null
  onSelect: (buildingId: string) => void
  // 핀을 찍지 못한 건물(저장 좌표 없음 + 지오코딩 실패·SDK 없음). 목록에는 그대로 두고 그렇다고 밝힌다.
  missingPins?: ReadonlySet<string>
  onRetry: () => void
  // 422가 폼에서 고칠 수 있는 칸(건축연도 등)을 가리키면 조건 시트로 가는 버튼을 보인다.
  onEditConditions?: () => void
}

// 동 상세의 건물 후보(S6b). 목록은 순위 순서의 진짜 목록이고, 행의 버튼으로 고르면 지도 핀이 같이 강조된다.
export default function BuildingList({ state, announceMissingSafety = true, maxRent, headingId, headingRef, admCd10, selectedId, onSelect, missingPins, onRetry, onEditConditions }: Props) {
  const fallbackId = useId()
  const localHeading = useRef<HTMLHeadingElement>(null)
  const id = headingId ?? fallbackId
  const heading = headingRef ?? localHeading
  const dong = state.status === 'success' ? state.dongs.find((d) => d.adm_cd10 === admCd10) : undefined
  const safetyRanking = state.status === 'success' ? state.meta.safety_ranking : undefined
  const safetyStatus = dong && dong.candidates > 0 && safetyRanking ? SAFETY_RANKING_NOTES[safetyRanking] : ''
  // 다시 시도하면 누른 버튼이 사라진다. 초점을 제목에 옮겨 패널 안에 남긴다(body로 떨어지면 Esc가 듣지 않는다).
  const retry = () => {
    heading.current?.focus()
    onRetry()
  }
  return (
    <section className="buildings" aria-labelledby={id}>
      <h3 id={id} ref={heading} tabIndex={-1}>
        건물 후보
      </h3>
      <p role="status" aria-live="polite" className="buildings-status">
        {state.status === 'loading' ? '건물 후보를 찾는 중…' : dong ? `예산은 최근 실거래 중앙값으로 판정 · 후보 ${dong.candidates}곳` : ''}
        {safetyStatus && <span className="safety-ranking-note">검색한 모든 동의 건물 후보 기준 · {safetyStatus}</span>}
      </p>
      {state.status === 'error' && <BuildingsError error={state.error} onRetry={retry} onEditConditions={onEditConditions} />}
      {state.status === 'success' && !dong && (
        <div className="buildings-missing">
          <p>이 동의 건물 후보를 받지 못했어요.</p>
          <button type="button" className="button-secondary" aria-label="건물 후보 다시 시도" onClick={retry}>
            다시 시도
          </button>
        </div>
      )}
      {state.status === 'success' && dong && <Candidates dong={dong} announceMissingSafety={announceMissingSafety} maxRent={maxRent} meta={state.meta} selectedId={selectedId} missingPins={missingPins} onSelect={onSelect} />}
    </section>
  )
}

function BuildingsError({ error, onRetry, onEditConditions }: { error: ApiError; onRetry: () => void; onEditConditions?: () => void }) {
  const fields = [...new Set(error.fields.map(apiFieldLabel))]
  const editable = error.kind === 'validation' && Object.keys(fieldErrorsFromApi(error.fields)).length > 0
  return (
    <div className="stage-alert buildings-alert">
      <p role="alert">
        <strong>{ERROR_LABEL[error.kind](error.status)}</strong> {error.message}
        {fields.length > 0 && <span className="muted"> · {fields.join(', ')}</span>}
      </p>
      <div className="stage-alert-actions">
        {editable && onEditConditions && (
          <button type="button" className="button-secondary" aria-haspopup="dialog" onClick={onEditConditions}>
            조건 고치기
          </button>
        )}
        <button type="button" className="button-secondary" aria-label="건물 후보 다시 시도" onClick={onRetry}>
          다시 시도
        </button>
      </div>
    </div>
  )
}

interface CandidatesProps {
  announceMissingSafety: boolean
  maxRent?: number
  dong: BuildingDong
  meta: BuildingMeta
  selectedId: string | null
  missingPins?: ReadonlySet<string>
  onSelect: (buildingId: string) => void
}

function Candidates({ dong, announceMissingSafety, maxRent, meta, selectedId, missingPins, onSelect }: CandidatesProps) {
  const hasKnownSafety = dong.buildings.some((building) => hasSafetyData(building.safety))
  const note = RENT_MODEL_NOTES[meta.sources.rent_model_status]
  const list = useRef<HTMLUListElement>(null)
  // 지도 핀으로 고르면 그 행이 보이게 스크롤한다(움직임 줄이기면 바로).
  useEffect(() => {
    const row = Array.from(list.current?.children ?? []).find((li) => (li as HTMLElement).dataset.building === selectedId)
    row?.scrollIntoView?.({ block: 'nearest', behavior: prefersReducedMotion() ? 'auto' : 'smooth' })
  }, [selectedId])
  return (
    <>
      {note && <p className="buildings-note">{note}</p>}
      {hasKnownSafety && <p className="buildings-note safety-proxy">{SAFETY_PROXY_NOTE}</p>}
      {announceMissingSafety && dong.buildings.length > 0 && !hasKnownSafety && (
        <p className="buildings-note">표시된 건물의 방범시설 자료 없음</p>
      )}
      {dong.shortage_reason && <Shortage dong={dong} minCandidates={meta.min_candidates} />}
      {dong.buildings.length === 0 ? (
        <p className="buildings-empty">조건에 맞는 건물 후보가 없어요.</p>
      ) : (
        <ul ref={list} className="building-list" aria-label="건물 후보 목록">
          {dong.buildings.map((b) => (
            <BuildingItem
              key={b.building_id}
              building={b}
              maxRent={maxRent}
              showMissingSafety={hasKnownSafety}
              dong={dong}
              selected={b.building_id === selectedId}
              noPin={!!missingPins?.has(b.building_id)}
              onSelect={onSelect}
            />
          ))}
        </ul>
      )}
    </>
  )
}

// 후보가 5개 미만인 동: 까닭 한 줄 + 하드 필터 단계별 남은 수. 처음으로 모자라진 단계는 글로 짚는다(색만으로 알리지 않는다).
function Shortage({ dong, minCandidates }: { dong: BuildingDong; minCandidates: number }) {
  const { step, text } = SHORTAGE[dong.shortage_reason!]
  return (
    <div className="shortage">
      <p>{text}</p>
      {step && (
        <ol className="funnel" aria-label="후보가 줄어든 단계">
          {FUNNEL_STEPS.filter((k, i) => i === 0 || k === step || dong.funnel[k] < dong.funnel[FUNNEL_STEPS[i - 1]]).map((k) => (
            <li key={k} className={k === step ? 'is-short' : undefined}>
              {FUNNEL_LABELS[k]} <span className="num">{dong.funnel[k]}</span>
              {k === step && <strong> 여기서 {minCandidates}개 미만</strong>}
            </li>
          ))}
        </ol>
      )}
    </div>
  )
}

interface ItemProps {
  showMissingSafety: boolean
  maxRent?: number
  building: Building
  dong: BuildingDong
  selected: boolean
  noPin: boolean
  onSelect: (buildingId: string) => void
}

function BuildingItem({ building: b, dong, selected, noPin, onSelect, maxRent, showMissingSafety }: ItemProps) {
  const estimate = b.expected.shown
  // 비교는 카드에 표시하는 소수 첫째 자리와 같은 정밀도를 사용한다.
  const overTenths = estimate != null && maxRent != null ? Math.round(estimate.rent * 10) - maxRent * 10 : 0
  const overText = overTenths < 10 ? `${overTenths}천 원` : `${(overTenths / 10).toLocaleString('ko-KR')}만 원`
  return (
    <li className={selected ? 'building is-selected' : 'building'} data-building={b.building_id}>
      <h4 className="building-name">
        <button type="button" className="building-pick" aria-pressed={selected} onClick={() => onSelect(b.building_id)}>
          <span className="building-rank num">{b.rank}</span> {b.name}
        </button>
      </h4>
      <p className="building-sub">
        {BUILDING_TYPE_LABELS[b.type]} · {b.address}
        {noPin && <span className="tag">지도 핀 없음</span>}
      </p>
      <dl className="building-at-a-glance">
        {estimate && <div className="building-estimate">
          <dt>예상 월세</dt>
          <dd><strong>{won(estimate.rent)}</strong> <small>보증금 {won(estimate.deposit, 1)} · {EXPECTED_SOURCE_LABELS[b.expected.source]}</small></dd>
        </div>}
        <div><dt>실거래 월세</dt><dd>{won(b.recent.median_rent)}</dd></div>
        <div><dt>통근</dt><dd>{b.commute.minutes}분{b.commute.transfers > 0 && ` · 환승 ${b.commute.transfers}회`} <BasisTag basis={b.commute.basis} /></dd></div>
        <div><dt>전용면적</dt><dd>{b.area_m2 == null ? '모름' : `${b.area_m2}㎡`}</dd></div>
      </dl>
      {overTenths > 0 && <p className="budget-over">예상 월세 {overText} 초과</p>}
      <SafetyInfo safety={b.safety} basis={b.safety?.basis} showMissing={showMissingSafety} />
      <details className="basis building-basis">
        <summary aria-label={`추천 이유: ${b.rank}위 ${b.name}`}>추천 이유</summary>
        <Facts building={b} dong={dong} />
        <p>{b.reason.text}</p>
      </details>
    </li>
  )
}

const BasisTag = ({ basis }: { basis: Basis }) => (isDongBasis(basis) ? <small className="basis-note">{DONG_BASIS_LABEL}</small> : null)

type FactsProps = { building: Building; dong: BuildingDong }

function Facts({ building, dong }: FactsProps) {
  return (
    <dl className="building-facts">
      <RentFacts building={building} dong={dong} />
      <PlaceFacts building={building} />
    </dl>
  )
}

// 최근 실거래와 표본이 작은 건물의 동 시세를 자세히 표시한다.
function RentFacts({ building: b, dong }: FactsProps) {
  const { recent } = b
  return (
    <>
      <div>
        <dt>최근 실거래</dt>
        <dd>
          월세 {won(recent.median_rent)} · 보증금 {won(recent.median_deposit)}{' '}
          <small>
            (월세 {recent.rent_p25}~{recent.rent_p75}만 · 표본 {recent.n}건 · 최근 계약 {recent.latest_contract})
          </small>
        </dd>
      </div>
      {recent.small_sample && (
        <div className="building-compare">
          <dt>동 시세</dt>
          <dd>
            {dong.rent
              ? `월세 ${won(dong.rent.median_rent)} · 보증금 ${won(dong.rent.median_deposit)} (${FALLBACK_LABELS[dong.rent.fallback]}, 표본 ${dong.rent.n.toLocaleString('ko-KR')}건)`
              : '동 시세 없음'}{' '}
            <small>표본이 {recent.n}건뿐이라 나란히 보세요</small>
          </dd>
        </div>
      )}
    </>
  )
}

const Fact = ({ term, children }: { term: string; children: ReactNode }) => (
  <div>
    <dt>{term}</dt>
    <dd>{children}</dd>
  </div>
)

// 건물: 면적·연도, 위치에서 나온 값(역·통근·편의시설, 동 기준이면 글로 밝힌다), 적합도.
function PlaceFacts({ building: b }: { building: Building }) {
  const { station, amenity } = b
  const amenities = Object.entries(amenity.counts).map(([k, v]) => `${AMENITY_LABELS[k] ?? k} ${v ?? '—'}`)
  return (
    <>
      <Fact term="건축">{b.build_year === null ? '모름' : `${b.build_year}년`}</Fact>
      <Fact term="역">
        {station.name} 도보 {station.walk_min}분 · {station.distance_m.toLocaleString('ko-KR')}m <BasisTag basis={station.basis} />
      </Fact>
      <Fact term="편의시설">
        {amenities.join(' · ')} <BasisTag basis={amenity.basis} />
      </Fact>
      <Fact term="적합도">{b.score.toLocaleString('ko-KR', { maximumFractionDigits: 1 })}점</Fact>
    </>
  )
}
