import type { Ref } from 'react'
import type { ApiError, Area, EmptyReason } from '../api/types'
import type { RecommendationState } from '../hooks/useRecommendation'
import type { FocusLevel, MapFocus } from '../lib/mapFocus'
import { SORT_LABELS, type SortKey } from '../lib/rank'
import type { Suggestion } from '../lib/relax'
import AreaMap from './AreaMap'
import DetailPanel from './DetailPanel'
import { Icon } from './Icon'
import ResultRail from './ResultRail'

const EMPTY_TEXT: Record<EmptyReason, string> = {
  NO_AREA_IN_BUDGET: '예산에 맞는 동네가 없어요',
  NO_AREA_IN_COMMUTE: '통근시간 안 동네가 없어요',
  NO_AREA_IN_BOTH: '예산과 통근을 함께 맞는 동네가 없어요',
}

// API 오류의 fields 경로를 화면 이름으로 바꾼다.
const API_FIELD_LABELS: Record<string, string> = {
  destination: '목적지',
  'budget.max_deposit': '보증금',
  'budget.max_rent': '월세',
  max_commute_min: '통근',
  weights: '중요도',
  area_band: '면적',
  mode: '교통',
}

export type ResultView = 'list' | 'map'

interface Props {
  state: RecommendationState
  areas: Area[]
  sorted: Area[]
  sort: SortKey
  selected: Area | undefined
  hoveredId: string | null
  focus: MapFocus
  level: FocusLevel
  summary: string
  suggestions: Suggestion[]
  view: ResultView
  headingRef: Ref<HTMLHeadingElement>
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
  onLockLevel: (level: FocusLevel) => void
  onRetry: () => void
  onApply: (suggestion: Suggestion) => void
}

function statusText(state: RecommendationState, shown: number): string {
  if (state.status === 'loading' || state.status === 'idle') return '계산 중…'
  if (state.status === 'error') return ''
  if (!state.areas.length) return state.meta.empty_reason ? EMPTY_TEXT[state.meta.empty_reason] : '맞는 동네가 없어요'
  return `후보 ${state.meta.candidates}곳 중 ${shown}곳`
}

// 결과 화면. 조건 요약 줄 → 지도(무대) + 순위 목록 → 상세 패널.
// DOM 순서(요약 줄 → 제목 → 정렬 → 지도 핀 → 목록 → 상세)가 키보드 순서다. 위치는 CSS가 정한다.
export default function Stage({ headingRef, ...p }: Props) {
  const { state, areas, sorted, selected } = p
  const success = state.status === 'success'
  const empty = success && !areas.length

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
        <p role="status" className="stage-status">
          {statusText(state, areas.length)}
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
        areas={areas}
        selectedId={selected?.adm_cd10 ?? null}
        hoveredId={p.hoveredId}
        focus={p.focus}
        dimmed={state.status === 'loading'}
        onSelect={p.onSelect}
        onHover={p.onMapHover}
        onClear={p.onClearZoom}
      />

      {state.status === 'error' && <ErrorLine error={state.error} onRetry={p.onRetry} />}
      {state.status === 'loading' && <RailSkeleton />}
      {success && areas.length > 0 && (
        <ResultRail areas={sorted} selectedId={selected?.adm_cd10 ?? null} onSelect={p.onSelect} onHover={p.onRailHover} />
      )}
      {success && (empty || p.suggestions.length > 0) && (
        <Suggestions empty={empty} suggestions={p.suggestions} onApply={p.onApply} onEdit={p.onEditConditions} />
      )}
      {success && selected && (
        <DetailPanel
          key={selected.adm_cd10}
          area={selected}
          meta={state.meta}
          level={p.level}
          onPreview={p.onPreviewLevel}
          onLock={p.onLockLevel}
          onClose={p.onCloseDetail}
        />
      )}
    </main>
  )
}

// 결과가 없거나 1~2곳일 때: 한 번 눌러 넓힐 조건과 늘어나는 곳 수.
function Suggestions({ empty, suggestions, onApply, onEdit }: { empty: boolean; suggestions: Suggestion[]; onApply: (s: Suggestion) => void; onEdit: () => void }) {
  return (
    <div className={empty ? 'suggest is-empty' : 'suggest'} role="group" aria-label="조건 넓히기">
      {suggestions.map((s) => (
        <button key={s.label} type="button" className="suggest-item" onClick={() => onApply(s)}>
          {s.label} <span className="num">→ {s.count}곳</span>
        </button>
      ))}
      {empty && suggestions.length === 0 && (
        <button type="button" className="button-secondary" onClick={onEdit}>
          조건 바꾸기
        </button>
      )}
    </div>
  )
}

function ErrorLine({ error, onRetry }: { error: ApiError; onRetry: () => void }) {
  const fields = (error.fields ?? []).map((f) => API_FIELD_LABELS[f] ?? f)
  return (
    <div role="alert" className="stage-alert">
      <p>
        {error.message}
        {fields.length > 0 && <span className="muted"> · {fields.join(', ')}</span>}
      </p>
      <button type="button" className="button-secondary" onClick={onRetry}>
        다시 시도
      </button>
    </div>
  )
}

function RailSkeleton() {
  return (
    <ol className="rail rail-skeleton" aria-hidden="true">
      {[0, 1, 2, 3, 4].map((i) => (
        <li key={i}>
          <span className="rail-item shimmer" />
        </li>
      ))}
    </ol>
  )
}
