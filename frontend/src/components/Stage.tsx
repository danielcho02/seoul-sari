import type { Ref } from 'react'
import type { ApiError, Area, EmptyReason } from '../api/types'
import type { RecommendationState } from '../hooks/useRecommendation'
import type { FocusLevel, MapFocus } from '../lib/mapFocus'
import { SORT_LABELS, type SortKey } from '../lib/rank'
import AreaMap from './AreaMap'
import DetailPanel from './DetailPanel'
import { SeoulLoop } from './Media'
import ResultRail from './ResultRail'

const EMPTY_TEXT: Record<EmptyReason, string> = {
  NO_AREA_IN_BUDGET: '예산에 맞는 동네가 없습니다',
  NO_AREA_IN_COMMUTE: '통근시간 안 동네가 없습니다',
  NO_AREA_IN_BOTH: '예산·통근을 함께 맞는 동네가 없습니다',
}

const RELAX_LABEL: Record<EmptyReason, string> = {
  NO_AREA_IN_BUDGET: '월세 +10만',
  NO_AREA_IN_COMMUTE: '통근 +10분',
  NO_AREA_IN_BOTH: '월세 +10만 · 통근 +10분',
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

interface Props {
  state: RecommendationState
  areas: Area[]
  sorted: Area[]
  sort: SortKey
  selected: Area | undefined
  hoveredId: string | null
  focus: MapFocus
  level: FocusLevel
  headingRef: Ref<HTMLHeadingElement>
  onSort: (key: SortKey) => void
  onSelect: (admCd10: string) => void
  onRailHover: (admCd10: string | null) => void
  onMapHover: (admCd10: string | null) => void
  onClearZoom: () => void
  onCloseDetail: () => void
  onPreviewLevel: (level: FocusLevel | null) => void
  onLockLevel: (level: FocusLevel) => void
  onRetry: () => void
  onRelax: () => void
}

function statusText(state: RecommendationState, shown: number): string {
  if (state.status === 'idle') return '조건을 고르세요'
  if (state.status === 'loading') return '계산 중…'
  if (state.status === 'error') return ''
  if (!state.areas.length) return state.meta.empty_reason ? EMPTY_TEXT[state.meta.empty_reason] : '맞는 동네가 없습니다'
  return `후보 ${state.meta.candidates}곳 중 ${shown}곳`
}

// 지도가 무대다. 결과 띠·상세 패널·상태 줄이 지도 위에 뜬다.
// DOM 순서(제목 → 정렬 → 지도 핀 → 결과 띠 → 상세)가 키보드 순서다. 위치는 CSS가 정한다.
export default function Stage({ headingRef, ...p }: Props) {
  const { state, areas, sorted, selected } = p
  const success = state.status === 'success'
  const emptyReason = success && !areas.length ? state.meta.empty_reason : null

  return (
    <main id="results" tabIndex={-1} className={`stage is-${state.status}`} aria-labelledby="results-title">
      {state.status === 'idle' && <SeoulLoop />}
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
        dimmed={state.status === 'idle' || state.status === 'loading'}
        onSelect={p.onSelect}
        onHover={p.onMapHover}
        onClear={p.onClearZoom}
      />

      {state.status === 'error' && <ErrorLine error={state.error} onRetry={p.onRetry} />}
      {emptyReason && (
        <div className="stage-empty">
          <button type="button" className="button-primary" onClick={p.onRelax}>
            {RELAX_LABEL[emptyReason]}
          </button>
        </div>
      )}
      {state.status === 'loading' && <RailSkeleton />}
      {success && areas.length > 0 && (
        <ResultRail areas={sorted} selectedId={selected?.adm_cd10 ?? null} onSelect={p.onSelect} onHover={p.onRailHover} />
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
