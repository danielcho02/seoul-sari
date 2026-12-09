import { useState, type Ref } from 'react'
import type { ApiError, Area, AreaClient, EmptyReason } from '../api/types'
import { useSafetyFacilities } from '../hooks/useSafetyFacilities'
import { useBuildingPins } from '../hooks/useBuildingPins'
import type { BuildingsState } from '../hooks/useBuildings'
import type { RecommendationState } from '../hooks/useRecommendation'
import { apiFieldLabel, ERROR_LABEL } from '../lib/apiErrors'
import { fieldErrorsFromApi } from '../lib/form'
import type { FocusLevel, MapFocus } from '../lib/mapFocus'
import { SORT_LABELS, type SortKey } from '../lib/rank'
import type { Suggestion } from '../lib/relax'
import AreaMap from './AreaMap'
import DetailPanel from './DetailPanel'
import { Icon } from './Icon'
import ResultRail from './ResultRail'
import { hasSafetyData, SAFETY_PROXY_NOTE, SAFETY_RANKING_NOTES } from '../lib/safety'
import type { MapDestination } from './SeoulMap'

// S4 meta.empty_reason → 화면 문구.
const EMPTY_TEXT: Record<EmptyReason, string> = {
  NO_AREA_IN_BUDGET: '예산에 맞는 동네가 없어요',
  NO_AREA_IN_COMMUTE: '통근시간 안 동네가 없어요',
  NO_AREA_IN_BOTH: '예산과 통근을 함께 맞는 동네가 없어요',
}

export type ResultView = 'list' | 'map'

interface Props {
  getSafetyFacilities: AreaClient['getSafetyFacilities']
  state: RecommendationState
  areas: Area[]
  sorted: Area[]
  sort: SortKey
  selected: Area | undefined
  explanation?: string
  hoveredId: string | null
  focus: MapFocus
  level: FocusLevel
  summary: string
  destination: MapDestination | null
  // null = 조건 넓히기 후보 수를 세는 중
  suggestions: Suggestion[] | null
  isSample: boolean
  view: ResultView
  headingRef: Ref<HTMLHeadingElement>
  errorRef: Ref<HTMLParagraphElement>
  onBack: () => void
  onEditConditions: () => void
  onOpenGuide: () => void
  onView: (view: ResultView) => void
  onSort: (key: SortKey) => void
  onSelect: (admCd10: string) => void
  onRailHover: (admCd10: string | null) => void
  onMapHover: (admCd10: string | null) => void
  onClearZoom: () => void
  onCloseDetail: () => void
  onPreviewLevel: (level: FocusLevel | null) => void
  onLockLevel: (level: FocusLevel, pressed?: boolean) => void
  onRetry: () => void
  onApply: (suggestion: Suggestion) => void
  // 동 상세의 건물 후보(결과 동 전체를 한 요청으로 받은 상태)
  buildings: BuildingsState
  maxRent?: number
  onRetryBuildings: () => void
  // 지도를 포커스로 다시 맞추는 신호(위치 줄·전체 보기·새 검색)
  refocusKey: number
}

function statusText(state: RecommendationState, shown: number): string {
  if (state.status === 'loading' || state.status === 'idle') return '계산 중…'
  if (state.status === 'error') return ''
  const { dest_far_from_station: destFar, unreachable } = state.meta.commute
  const far =
    (destFar ? ' · 목적지 1km 안에 역이 없어 걸어서 계산' : '') + (unreachable > 0 ? ` · 통근을 잴 수 없는 동 ${unreachable}곳 제외` : '')
  if (!state.areas.length) return (state.meta.empty_reason ? EMPTY_TEXT[state.meta.empty_reason] : '맞는 동네가 없어요') + far
  return `후보 ${state.meta.candidates}곳 중 ${shown}곳${far}`
}

// 결과 화면. 조건 요약 줄 → 지도(무대) + 순위 목록 → 상세 패널.
// DOM 순서(요약 줄 → 제목 → 정렬 → 지도 핀 → 목록 → 상세)가 키보드 순서다. 위치는 CSS가 정한다.
export default function Stage({ headingRef, errorRef, ...p }: Props) {
  const { state, areas, sorted, selected } = p
  const success = state.status === 'success'
  const empty = success && !areas.length
  const safetyRanking = success ? state.meta.safety_ranking : undefined
  const safetyStatus = safetyRanking ? SAFETY_RANKING_NOTES[safetyRanking] : ''
  const rankingAlreadyExplainsMissing = safetyRanking === 'unavailable' || safetyRanking === 'fallback_unavailable'
  const showRail = success && areas.length > 0
  const showSuggestions = success && !!p.suggestions?.length
  const showFooter = showRail || state.status === 'loading'

  // 고른 건물은 지도 핀과 상세 목록이 함께 쓴다. 다른 동을 열거나 새 결과가 오면(selected가 바뀌면) 잊는다.
  // 렌더 중에 이전 값과 비교해 바로 고친다(React 문서의 "props가 바뀌면 상태 조정" 방식, 효과 없이).
  const [selectedBuildingId, setSelectedBuildingId] = useState<string | null>(null)
  const [pickedIn, setPickedIn] = useState(selected)
  if (pickedIn !== selected) {
    setPickedIn(selected)
    setSelectedBuildingId(null)
  }
  const selectBuilding = (id: string) => setSelectedBuildingId(id)
  // 열린 동의 건물만 지도에 찍는다. 저장 좌표가 없으면 브라우저에서 지오코딩해 표시만 한다(메모리에만).
  const dongBuildings =
    p.buildings.status === 'success' && selected ? (p.buildings.dongs.find((d) => d.adm_cd10 === selected.adm_cd10)?.buildings ?? null) : null
  const hasAreaSafety = areas.some((a) => hasSafetyData(a.safety))
  const { pins: buildingPins, missing: missingPins } = useBuildingPins(dongBuildings)
  const facilities = useSafetyFacilities(success && selected ? selected.adm_cd10 : null, p.getSafetyFacilities)

  return (
    <main id="main" tabIndex={-1} className={`stage is-${state.status} view-${p.view}`} aria-labelledby="results-title">
      <div className="results-bar">
        <button type="button" className="icon-button back" aria-label="조건 입력으로" onClick={p.onBack}>
          <Icon name="chevron" />
        </button>
        <button type="button" className="summary-chip" aria-haspopup="dialog" aria-label={`조건 바꾸기: ${p.summary}`} onClick={p.onEditConditions}>
          <Icon name="filter" />
          <span>{p.summary}</span>
        </button>
        <div className="segmented view-toggle" role="group" aria-label="보기">
          {(['list', 'map'] as const).map((v) => (
            <button key={v} type="button" className={p.view === v ? 'seg is-on' : 'seg'} aria-pressed={p.view === v} onClick={() => p.onView(v)}>
              {v === 'list' ? '목록' : '지도'}
            </button>
          ))}
        </div>
        <button type="button" className="text-button" onClick={p.onOpenGuide}>
          데이터 안내
        </button>
      </div>

      <header className="stage-head">
        <h2 id="results-title" ref={headingRef} tabIndex={-1}>
          추천 동네{areas.length > 0 && <> <span className="num">{areas.length}곳</span></>}
        </h2>
        {/* 상태(계산 중·결과 수·빈 결과 사유)는 정중히, 오류는 아래 경고 줄이 끼어들어 읽는다. */}
        <p role="status" aria-live="polite" className="stage-status">
          {statusText(state, areas.length)}
          {safetyStatus && <span className="safety-ranking-note">전체 동 후보 기준 · {safetyStatus}</span>}
          {hasAreaSafety && <span className="safety-proxy">{SAFETY_PROXY_NOTE}</span>}
          {showRail && (!selected || safetyStatus) && !hasAreaSafety && !rankingAlreadyExplainsMissing && (
            <span className="safety-availability">{safetyStatus ? '표시된 동의 방범시설 자료 없음' : '방범시설 자료 없음'}</span>
          )}
        </p>
        {areas.length > 1 && (
          <label className="sort">
            <span className="sr-only">정렬</span>
            <select value={p.sort} onChange={(e) => p.onSort(e.target.value as SortKey)}>
              {Object.entries(SORT_LABELS).map(([key, label]) => (
                <option key={key} value={key}>
                  {label}
                </option>
              ))}
            </select>
          </label>
        )}
      </header>

      <AreaMap
        facilities={facilities}
        isSample={p.isSample}
        areas={areas}
        selectedId={selected?.adm_cd10 ?? null}
        hoveredId={p.hoveredId}
        focus={p.focus}
        destination={p.destination}
        dimmed={state.status === 'loading'}
        onSelect={p.onSelect}
        onHover={p.onMapHover}
        onClear={p.onClearZoom}
        buildingPins={buildingPins}
        selectedBuildingId={selectedBuildingId}
        onSelectBuilding={selectBuilding}
        refocusKey={p.refocusKey}
      />

      {state.status === 'error' && <ErrorLine error={state.error} messageRef={errorRef} onRetry={p.onRetry} onEdit={p.onEditConditions} />}
      {showFooter && (
        <div className="stage-footer">
          {state.status === 'loading' && <RailSkeleton />}
          {showSuggestions && <Suggestions title={null} suggestions={p.suggestions} onApply={p.onApply} onEdit={p.onEditConditions} />}
          {showRail && <ResultRail areas={sorted} selectedId={selected?.adm_cd10 ?? null} onSelect={p.onSelect} onHover={p.onRailHover} />}
        </div>
      )}
      {empty && (
        <Suggestions title={statusText(state, 0)} suggestions={p.suggestions} onApply={p.onApply} onEdit={p.onEditConditions} />
      )}
      {success && selected && (
        <DetailPanel
          key={selected.adm_cd10}
          area={selected}
          explanation={p.explanation}
          meta={state.meta}
          isSample={p.isSample}
          level={p.level}
          onPreview={p.onPreviewLevel}
          onLock={p.onLockLevel}
          onClose={p.onCloseDetail}
          buildings={p.buildings}
          maxRent={p.maxRent}
          selectedBuildingId={selectedBuildingId}
          onSelectBuilding={selectBuilding}
          missingPins={missingPins}
          onRetryBuildings={p.onRetryBuildings}
          onEditConditions={p.onEditConditions}
        />
      )}
    </main>
  )
}

// 결과가 없거나 1~2곳일 때: 한 번 눌러 넓힐 조건과 늘어나는 곳 수.
// 결과가 없으면 지도 가운데에 사유 한 줄을 크게 둔다(같은 문장을 상태 영역이 이미 읽어 주므로 화면용만).
function Suggestions({ title, suggestions, onApply, onEdit }: { title: string | null; suggestions: Suggestion[] | null; onApply: (s: Suggestion) => void; onEdit: () => void }) {
  return (
    <div className={title ? 'suggest is-empty' : 'suggest'}>
      {title && (
        <p className="suggest-title" aria-hidden="true">
          {title}
        </p>
      )}
      <div className="suggest-actions" role="group" aria-label="조건 넓히기">
        {suggestions?.map((s) => (
          <button key={s.label} type="button" className="suggest-item" onClick={() => onApply(s)}>
            {s.label} <span className="num">→ {s.count}곳</span>
          </button>
        ))}
        {title && suggestions?.length === 0 && (
          <button type="button" className="button-secondary" onClick={onEdit}>
            조건 바꾸기
          </button>
        )}
      </div>
    </div>
  )
}

// 오류 한 줄과 다시 시도. 경고(role=alert)는 문장에만 두고 버튼은 그 옆에 둔다(버튼 이름이 경고에 섞여 읽히지 않게).
// App이 오류가 오면 이 문장으로 초점을 옮긴다. 422가 폼에서 고칠 수 있는 칸을 가리키면 조건 시트로 가는 버튼을 앞에 둔다.
interface ErrorLineProps {
  error: ApiError
  messageRef: Ref<HTMLParagraphElement>
  onRetry: () => void
  onEdit: () => void
}

function ErrorLine({ error, messageRef, onRetry, onEdit }: ErrorLineProps) {
  const fields = [...new Set(error.fields.map(apiFieldLabel))]
  const editable = error.kind === 'validation' && Object.keys(fieldErrorsFromApi(error.fields)).length > 0
  return (
    <div className="stage-alert">
      <p role="alert" ref={messageRef} tabIndex={-1}>
        <strong>{ERROR_LABEL[error.kind](error.status)}</strong> {error.message}
        {fields.length > 0 && <span className="muted"> · {fields.join(', ')}</span>}
      </p>
      <div className="stage-alert-actions">
        {editable && (
          <button type="button" className="button-secondary" aria-haspopup="dialog" onClick={onEdit}>
            조건 고치기
          </button>
        )}
        <button type="button" className="button-secondary" onClick={onRetry}>
          다시 시도
        </button>
      </div>
    </div>
  )
}

// 결과 줄과 같은 모양(순위·썸네일·이름·가격)의 회색 뼈대. 자리가 그대로라 결과가 와도 화면이 튀지 않는다.
function RailSkeleton() {
  return (
    <ol className="rail rail-skeleton" aria-hidden="true">
      {[0, 1, 2, 3, 4].map((i) => (
        <li key={i}>
          <span className="rail-item shimmer">
            <span className="sk sk-rank" />
            <span className="sk sk-thumb" />
            <span className="sk sk-name" />
            <span className="sk sk-price" />
          </span>
        </li>
      ))}
    </ol>
  )
}
