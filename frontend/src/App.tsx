import { useEffect, useRef, useState } from 'react'
import { recommendAreas } from './api/mockClient'
import type { ApiError, AreaRequest, EmptyReason, RecommendAreas } from './api/types'
import AreaDetail from './components/AreaDetail'
import AreaMap from './components/AreaMap'
import ConditionForm from './components/ConditionForm'
import HealthStatus from './components/HealthStatus'
import ResultList from './components/ResultList'
import { useRecommendation, type RecommendationState } from './hooks/useRecommendation'

// public/data/adm_dong_20260701.geojson의 attribution과 같아야 한다(App.test가 확인).
const GEO_ATTRIBUTION =
  '행정동 경계: vuski/admdongkor ver20260701 (CC BY 4.0), 원자료 통계청 SGIS 행정구역 경계(공공누리 제1유형)'

const EMPTY_TEXT: Record<EmptyReason, string> = {
  NO_AREA_IN_BUDGET: '예산 안에 드는 동이 없습니다. 최대 월세나 보증금을 올려 보세요.',
  NO_AREA_IN_COMMUTE: '통근시간 안에 드는 동이 없습니다. 최대 통근시간을 늘려 보세요.',
  NO_AREA_IN_BOTH: '예산과 통근시간을 함께 만족하는 동이 없습니다. 두 조건 중 하나를 넓혀 보세요.',
}

// API 오류의 fields 경로를 화면 이름으로 바꾼다.
const API_FIELD_LABELS: Record<string, string> = {
  destination: '목적지',
  'budget.max_deposit': '최대 보증금',
  'budget.max_rent': '최대 월세',
  max_commute_min: '최대 통근시간',
  weights: '중요도',
  area_band: '선호 면적',
  mode: '교통수단',
}

function statusText(state: RecommendationState): string {
  switch (state.status) {
    case 'idle':
      return '조건을 입력하고 추천 받기를 누르면 여기에 동네가 나옵니다.'
    case 'loading':
      return '추천을 계산하는 중…'
    case 'error':
      return ''
    case 'success':
      if (state.areas.length === 0)
        return state.meta.empty_reason ? EMPTY_TEXT[state.meta.empty_reason] : '조건에 맞는 동이 없습니다.'
      return `후보 ${state.meta.candidates}곳 중 ${state.areas.length}곳을 추천합니다.`
  }
}

interface Props {
  // S5b에서 실제 API 클라이언트를 넘긴다. 기본값은 목업이다.
  recommend?: RecommendAreas
}

export default function App({ recommend = recommendAreas }: Props) {
  const { state, submit, retry } = useRecommendation(recommend)
  const [selectedId, setSelectedId] = useState<string | null>(null)
  const resultsHeading = useRef<HTMLHeadingElement>(null)
  const detailHeading = useRef<HTMLHeadingElement>(null)
  const focusDetail = useRef(false)

  const areas = state.status === 'success' ? state.areas : []
  const selected = areas.find((a) => a.adm_cd10 === selectedId)

  // 요청이 끝나면 결과 제목으로 초점을 옮겨 키보드·스크린 리더 사용자가 바로 결과를 읽게 한다.
  useEffect(() => {
    if (state.status === 'success' || state.status === 'error') resultsHeading.current?.focus()
  }, [state])

  useEffect(() => {
    if (!focusDetail.current) return
    focusDetail.current = false
    detailHeading.current?.focus()
  }, [selectedId])

  function handleSubmit(request: AreaRequest) {
    setSelectedId(null)
    submit(request)
  }

  function select(admCd10: string) {
    // 같은 동을 다시 고르면 상태가 바뀌지 않으므로 바로 초점을 옮긴다.
    if (admCd10 === selectedId) return detailHeading.current?.focus()
    focusDetail.current = true
    setSelectedId(admCd10)
  }

  return (
    <>
      <a className="skip-link" href="#results">
        결과로 건너뛰기
      </a>
      <header className="masthead">
        <h1>
          서울살이 <span lang="en">seoul-sari</span>
        </h1>
        <p className="tagline">예산·통근·생활편의로 고르는 서울 동네 추천</p>
      </header>

      <main className="layout">
        <section className="panel panel-form" aria-labelledby="form-title">
          <h2 id="form-title">조건</h2>
          <ConditionForm onSubmit={handleSubmit} busy={state.status === 'loading'} />
        </section>

        {/* tabIndex -1: 건너뛰기 링크가 초점을 확실히 옮기게 한다. aria-busy는 상태 알림을 막을 수 있어 쓰지 않는다. */}
        <section
          id="results"
          tabIndex={-1}
          className={state.status === 'loading' ? 'panel panel-results is-loading' : 'panel panel-results'}
          aria-labelledby="results-title"
        >
          <div className="results-head">
            <h2 id="results-title" ref={resultsHeading} tabIndex={-1}>
              추천 결과
            </h2>
            <p className="notice">과거 실거래 기반 추정 시세(관리비 별도)</p>
          </div>
          <p role="status" className={state.status === 'success' && !areas.length ? 'results-status empty' : 'results-status'}>
            {statusText(state)}
          </p>
          {state.status === 'error' && <ErrorAlert error={state.error} onRetry={retry} />}

          <AreaMap areas={areas} selectedId={selectedId} onSelect={select} />

          {areas.length > 0 && state.status === 'success' && (
            <div className="results-body">
              <ResultList areas={areas} selectedId={selectedId} onSelect={select} />
              <div className="detail-slot">
                {selected ? (
                  <AreaDetail area={selected} meta={state.meta} headingRef={detailHeading} />
                ) : (
                  <p className="field-hint">카드의 상세 보기를 누르면 여기에 동 정보가 자세히 나옵니다.</p>
                )}
              </div>
            </div>
          )}
        </section>
      </main>

      <footer className="site-footer">
        <p>
          시세: 서울 열린데이터광장 전월세가 정보·국토교통부 전월세 실거래가(공공누리 제1유형). 역·시간표: 서울교통공사,
          서울 열린데이터광장(공공누리 제1유형).
        </p>
        <p>{GEO_ATTRIBUTION}</p>
        <HealthStatus />
      </footer>
    </>
  )
}

function ErrorAlert({ error, onRetry }: { error: ApiError; onRetry: () => void }) {
  const fields = (error.fields ?? []).map((f) => API_FIELD_LABELS[f] ?? f)
  return (
    <div role="alert" className="alert">
      <p>
        <strong>{error.code === 'VALIDATION_ERROR' ? '입력 조건을 확인하세요.' : '추천을 불러오지 못했습니다.'}</strong>{' '}
        {error.message}
      </p>
      {fields.length > 0 && <p>확인할 항목: {fields.join(', ')}</p>}
      <button type="button" className="button-secondary" onClick={onRetry}>
        다시 시도
      </button>
    </div>
  )
}
