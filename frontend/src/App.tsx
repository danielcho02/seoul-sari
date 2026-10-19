import { useEffect, useMemo, useRef, useState } from 'react'
import { recommendAreas } from './api/mockClient'
import type { AreaRequest, RecommendAreas } from './api/types'
import ConditionForm from './components/ConditionForm'
import HealthStatus from './components/HealthStatus'
import { Icon } from './components/Icon'
import Stage from './components/Stage'
import { useDialog } from './hooks/useDialog'
import { useRecommendation } from './hooks/useRecommendation'
import { INITIAL_FORM, toRequest, type FormValues } from './lib/form'
import { focusOf, type FocusLevel, type MapFocus } from './lib/mapFocus'
import { rerank, sortAreas, type SortKey } from './lib/rank'
import { normalizeWeights } from './lib/weights'
import { usedCredits } from './media/media'

// public/data/adm_dong_20260701.geojson의 attribution과 같아야 한다(App.test가 확인).
const GEO_ATTRIBUTION =
  '행정동 경계: vuski/admdongkor ver20260701 (CC BY 4.0), 원자료 통계청 SGIS 행정구역 경계(공공누리 제1유형)'

const RELAX_STEP = 10
const LIMITS = { maxRent: 500, maxCommute: 90 }

interface Props {
  // S5b에서 실제 API 클라이언트를 넘긴다. 기본값은 목업이다.
  recommend?: RecommendAreas
}

// 모바일 요약 칩: "서울대입구역 · 1000/60 · 40분"
function summary(v: FormValues): string {
  const place = v.destination ? v.destination.label.replace(/\s*\(.*\)$/, '') : '목적지'
  return `${place} · ${v.maxDeposit}/${v.maxRent} · ${v.maxCommute}분`
}

export default function App({ recommend = recommendAreas }: Props) {
  const { state, submit, retry } = useRecommendation(recommend)
  const [values, setValues] = useState<FormValues>(INITIAL_FORM)
  const [selectedId, setSelectedId] = useState<string | null>(null)
  const [railHover, setRailHover] = useState<string | null>(null)
  const [mapHover, setMapHover] = useState<string | null>(null)
  const [level, setLevel] = useState<FocusLevel>('dong')
  const [preview, setPreview] = useState<FocusLevel | null>(null)
  const [sort, setSort] = useState<SortKey>('score')
  const [filterOpen, setFilterOpen] = useState(false)
  // 선택 없이 "전체 보기"를 누르면 결과 범위 대신 서울 전체를 보여 준다.
  const [cityView, setCityView] = useState(false)
  const heading = useRef<HTMLHeadingElement>(null)
  const filters = useRef<HTMLElement>(null)
  useDialog(filterOpen, () => setFilterOpen(false), filters, { trap: true })

  // 중요도를 움직이면 받은 결과를 바로 다시 매긴다(API는 제출 때만).
  // 지도의 427개 경로가 결과가 바뀔 때만 다시 그려지도록 같은 배열을 유지한다.
  const areas = useMemo(() => {
    const base = state.status === 'success' ? state.areas : []
    const shares = normalizeWeights(values.weights)
    return shares ? rerank(base, shares) : base
  }, [state, values.weights])
  const sorted = useMemo(() => sortAreas(areas, sort), [areas, sort])
  const selected = areas.find((a) => a.adm_cd10 === selectedId)
  // 우선순위: 상세 패널에서 미리 보는 단계 > 결과 띠 hover > 선택한 동의 고정 단계 > 결과 범위.
  const focus: MapFocus = selected && preview
    ? focusOf(selected, preview)
    : railHover
      ? { level: 'dong', code: railHover }
      : selected
        ? focusOf(selected, level)
      : areas.length && !cityView
        ? { level: 'areas', codes: areas.map((a) => a.adm_cd10) }
        : { level: 'seoul' }

  // 시트가 열린 채 화면이 넓어지면(데스크톱 배치) 시트를 닫는다.
  useEffect(() => {
    if (!filterOpen || typeof window.matchMedia !== 'function') return
    const wide = window.matchMedia('(min-width: 1024px)')
    const close = () => wide.matches && setFilterOpen(false)
    wide.addEventListener('change', close)
    return () => wide.removeEventListener('change', close)
  }, [filterOpen])

  // 요청이 끝나면 결과 제목으로 초점을 옮긴다.
  useEffect(() => {
    if (state.status === 'success' || state.status === 'error') heading.current?.focus()
  }, [state])

  function handleSubmit(request: AreaRequest) {
    setSelectedId(null)
    setFilterOpen(false)
    setCityView(false)
    submit(request)
  }

  function select(admCd10: string) {
    setSelectedId(admCd10)
    setLevel('dong')
    setPreview(null)
  }

  function closeDetail() {
    setSelectedId(null)
    setPreview(null)
  }

  // 빈 결과의 한 번 누르기 완화: 사유에 맞춰 월세·통근을 10씩 올려 다시 찾는다.
  function relax() {
    const reason = state.status === 'success' ? state.meta.empty_reason : null
    const next = { ...values }
    if (reason !== 'NO_AREA_IN_COMMUTE')
      next.maxRent = String(Math.min(LIMITS.maxRent, Number(values.maxRent) + RELAX_STEP))
    if (reason !== 'NO_AREA_IN_BUDGET')
      next.maxCommute = String(Math.min(LIMITS.maxCommute, Number(values.maxCommute) + RELAX_STEP))
    setValues(next)
    handleSubmit(toRequest(next))
  }

  return (
    <div className="app">
      <a className="skip-link" href="#results">
        결과로 건너뛰기
      </a>
      <header className="topbar">
        <h1 className="wordmark">
          서울살이 <span className="sr-only">seoul-sari</span>
        </h1>
        <div className="segmented" role="group" aria-label="추천 대상">
          <span className="seg is-on" aria-current="page">
            동네 추천
          </span>
          <button type="button" className="seg" disabled>
            건물 추천 <small>준비 중</small>
          </button>
        </div>
      </header>

      <div className="mobile-summary">
        <span className="summary-chip">{summary(values)}</span>
        <button
          type="button"
          className="button-secondary filter-open"
          aria-expanded={filterOpen}
          aria-controls="filters"
          onClick={() => setFilterOpen(true)}
        >
          <Icon name="filter" />
          필터
        </button>
      </div>

      <div className="workspace">
        <aside
          id="filters"
          ref={filters}
          className={filterOpen ? 'filters is-open' : 'filters'}
          aria-label="필터"
          role={filterOpen ? 'dialog' : undefined}
          aria-modal={filterOpen || undefined}
        >
          <div className="filters-head">
            <h2>필터</h2>
            <button type="button" className="icon-button filter-close" aria-label="필터 닫기" onClick={() => setFilterOpen(false)}>
              <Icon name="close" />
            </button>
          </div>
          <ConditionForm values={values} onChange={setValues} onSubmit={handleSubmit} busy={state.status === 'loading'} />
        </aside>

        <Stage
          state={state}
          areas={areas}
          sorted={sorted}
          sort={sort}
          selected={selected}
          hoveredId={railHover ?? mapHover}
          focus={focus}
          level={preview ?? level}
          headingRef={heading}
          onSort={setSort}
          onSelect={select}
          onRailHover={setRailHover}
          onMapHover={setMapHover}
          onClearZoom={() => (selected ? setLevel('seoul') : setCityView(true))}
          onCloseDetail={closeDetail}
          onPreviewLevel={setPreview}
          onLockLevel={(lv) => {
            setLevel(lv)
            setPreview(null)
          }}
          onRetry={retry}
          onRelax={relax}
        />
      </div>

      <footer className="foot">
        <p>
          <span>과거 실거래 기반 추정 시세(관리비 별도)</span> · <span>통근시간은 지하철 기준</span>
        </p>
        <details>
          <summary>출처</summary>
          <p>시세: 서울 열린데이터광장·국토교통부 전월세 실거래(공공누리 제1유형). 역·시간표: 서울교통공사·서울 열린데이터광장(공공누리 제1유형).</p>
          <p>{GEO_ATTRIBUTION}</p>
          <PhotoCredits />
        </details>
        <HealthStatus />
      </footer>
    </div>
  )
}

function PhotoCredits() {
  const credits = usedCredits()
  if (!credits.length) return <p>사진 출처: 아직 사진을 쓰지 않습니다.</p>
  return (
    <ul className="credits" aria-label="사진 출처">
      {credits.map(([slot, c]) => (
        <li key={slot}>
          <a href={c.source_page!} target="_blank" rel="noopener noreferrer">
            {c.label}
          </a>{' '}
          · {c.author} · {c.license}
        </li>
      ))}
    </ul>
  )
}
