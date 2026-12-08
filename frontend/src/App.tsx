import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { mockClient } from './api/mockClient'
import type { AreaClient, AreaRequest } from './api/types'
import ConditionForm from './components/ConditionForm'
import DataGuide from './components/DataGuide'
import HealthStatus from './components/HealthStatus'
import InputScreen from './components/InputScreen'
import Sheet from './components/Sheet'
import type { MapDestination } from './components/SeoulMap'
import Stage, { type ResultView } from './components/Stage'
import { useBuildings } from './hooks/useBuildings'
import { useRecommendation, type RecommendationState } from './hooks/useRecommendation'
import {
  fieldErrorsFromApi,
  INITIAL_FORM,
  parseBuildYear,
  sameField,
  toBuildingRequest,
  toRequest,
  validateForm,
  type FieldErrors,
  type FieldName,
  type FormValues,
} from './lib/form'
import { focusOf, isWide, type FocusLevel, type MapFocus } from './lib/mapFocus'
import { priorityLabel } from './lib/presets'
import { sortAreas, type SortKey } from './lib/rank'
import { CREDITS_PAGE } from './media/media'
import { suggestRelaxations, type Suggestion } from './lib/relax'

// 화면 전환은 URL이 아니라 메모리 상태다. 브라우저 뒤로 가기만 history 상태로 받는데,
// 상태에는 단계 이름 하나만 넣는다. 목적지(좌표·역 이름)는 URL·history·저장소 어디에도 두지 않는다.
const HISTORY_KEY = 'seoulSari'
type Step = 'input' | 'results' | 'detail'
const stepOf = (state: unknown): Step | null =>
  typeof state === 'object' && state !== null && HISTORY_KEY in state ? (state as Record<string, Step>)[HISTORY_KEY] : null
const pushStep = (step: Step) => window.history.pushState({ [HISTORY_KEY]: step }, '')

// 조건 시트에서 고치면 잠깐 기다렸다가 다시 찾는다(타자 칠 때마다 부르지 않게).
const RERUN_MS = 300
// 결과가 이 수 이하이면 목록 아래에도 조건 넓히기를 보여 준다.
const PARTIAL_MAX = 2

interface Props {
  // main.tsx가 VITE_API_MODE로 고른 클라이언트(api/config.ts pickClient)를 넘긴다. 기본값은 목업이다.
  client?: AreaClient
}

// "서울대입구역 (2호선)" → "서울대입구역"
const placeName = (label: string) => label.replace(/\s*\(.*\)$/, '')

// "서울대입구역 · 1000/60 · 40분 · 가격 우선"
function summary(v: FormValues): string {
  const place = v.destination ? placeName(v.destination.label) : '목적지'
  return `${place} · ${v.maxDeposit}/${v.maxRent} · ${v.maxCommute}분 · ${priorityLabel(v.weights)}`
}

// 다시 찾을지 비교하는 열쇠. 중요도도 넣는다: 서버가 가중합 순으로 자른 상위 N이 중요도에 따라 달라진다.
const filterKey = (r: AreaRequest) => JSON.stringify(r)
// 검사를 통과한 건축연도 하한(비었거나 잘못이면 null). 건물 요청에만 쓴다.
const buildYearOf = (v: FormValues) => {
  const year = parseBuildYear(v.minBuildYear)
  return year === null || Number.isNaN(year) ? null : year
}

export default function App({ client = mockClient }: Props) {
  const { state, explanations, submit, retry } = useRecommendation(client.recommend, client.isSample ? undefined : client.explainAreas)
  const count = client.countCandidates
  const [values, setValues] = useState<FormValues>(INITIAL_FORM)
  const [screen, setScreen] = useState<'input' | 'results'>('input')
  // 결과·상세에서 새로고침했으면 입력부터 다시 한다는 것을 한 번 알려 준다.
  const [reloadNote, setReloadNote] = useState(() => {
    const step = stepOf(window.history.state)
    return step === 'results' || step === 'detail'
  })
  const [sheet, setSheet] = useState<'conditions' | 'guide' | null>(null)
  const [view, setView] = useState<ResultView>('list')
  // 좁은 화면에서 지도로 갔다 오면 목록 길이가 바뀌어 스크롤 자리를 잃는다. 떠날 때 재 두고 돌아오면 되돌린다.
  const listScroll = useRef<number | null>(null)
  const showView = (next: ResultView) => {
    if (next === view) return
    if (next === 'map') listScroll.current = window.scrollY
    setView(next)
  }
  useEffect(() => {
    if (view !== 'list' || listScroll.current === null) return
    window.scrollTo(0, listScroll.current)
    listScroll.current = null
  }, [view])
  const [selectedId, setSelectedId] = useState<string | null>(null)
  const [railHover, setRailHover] = useState<string | null>(null)
  const [mapHover, setMapHover] = useState<string | null>(null)
  const [level, setLevel] = useState<FocusLevel>('dong')
  const [preview, setPreview] = useState<FocusLevel | null>(null)
  const [sort, setSort] = useState<SortKey>('score')
  // 선택 없이 "전체 보기"를 누르면 결과 범위 대신 서울 전체를 보여 준다.
  const [cityView, setCityView] = useState(false)
  const heading = useRef<HTMLHeadingElement>(null)
  // 오류 문장. 오류가 오면 여기로 초점을 옮겨, 제목 읽기가 경고 읽기를 끊지 않게 한다.
  const errorMessage = useRef<HTMLParagraphElement>(null)
  const lastSent = useRef('')
  const [sentDest, setSentDest] = useState<MapDestination | null>(null)
  // 결과를 낸 지역 요청과 건축연도 하한. 건물 요청은 이 둘 + 결과 동으로 만든다(목적지 좌표는 메모리에만).
  const [sentRequest, setSentRequest] = useState<AreaRequest | null>(null)
  // 지도를 포커스로 다시 맞추라는 신호. 사용자가 지도를 직접 움직였어도 새 검색·위치 줄·전체 보기 때는 다시 맞춘다(결정 2).
  const [refocusKey, setRefocusKey] = useState(0)
  const [buildYear, setBuildYear] = useState<number | null>(null)

  // 지도의 427개 경로가 결과가 바뀔 때만 다시 그려지도록 같은 배열을 유지한다.
  const areas = useMemo(() => (state.status === 'success' ? state.areas : []), [state])
  const sorted = useMemo(() => sortAreas(areas, sort), [areas, sort])
  const selected = areas.find((a) => a.adm_cd10 === selectedId)
  // 동 상세가 처음 열릴 때 결과 동 전체(순위 순)를 한 요청에 묶어 부른다. 동을 바꿔도 다시 부르지 않는다.
  const buildingRequest = useMemo(
    () => (sentRequest && areas.length ? toBuildingRequest(sentRequest, areas.map((a) => a.adm_cd10), buildYear) : null),
    [sentRequest, areas, buildYear],
  )
  const buildings = useBuildings(client.recommendBuildings, buildingRequest, screen === 'results' && !!selected)
  // 422로 거절된 칸 중 아직 고치지 않은 칸. 조건 시트와 입력 화면이 그 칸에 오류를 띄운다.
  // 다시 찾으면(loading) 모두 사라지고, 그 칸을 거절된 요청의 값에서 바꿔도 사라진다(되돌리면 다시 보인다).
  const [failedValues, setFailedValues] = useState<FormValues>(INITIAL_FORM)
  // 건물 요청의 422도 같은 칸에 띄운다. 건축연도는 그 요청의 값(buildYear)과, 나머지는 결과를 낸 요청의 값과 비교한다.
  const buildingState = buildings.state
  const serverErrors = useMemo<FieldErrors | undefined>(() => {
    const areaPaths = state.status === 'error' && state.error.kind === 'validation' ? state.error.fields : []
    const buildingPaths = buildingState.status === 'error' && buildingState.error.kind === 'validation' ? buildingState.error.fields : []
    const stillOpen = ([f]: [string, unknown]) =>
      f === 'minBuildYear' ? buildYearOf(values) === buildYear : sameField(values, failedValues, f as FieldName)
    const open = Object.entries({ ...fieldErrorsFromApi(buildingPaths), ...fieldErrorsFromApi(areaPaths) }).filter(stillOpen)
    return open.length ? Object.fromEntries(open) : undefined
  }, [state, buildingState, values, failedValues, buildYear])
  // 조건 넓히기 칩은 클라이언트에 후보 수를 물어 채운다. 결과가 올 때마다 한 번, 그 결과를 낸 조건(sentValues)에서 넓혀 센다.
  // 칩은 그 칩을 센 결과와 같을 때만 보이고, null은 아직 세는 중이다. 실패한 칩은 보이지 않는다.
  const sentValues = useRef<FormValues>(INITIAL_FORM)
  const [counted, setCounted] = useState<{ state: RecommendationState; items: Suggestion[] } | null>(null)
  const needsCount = state.status === 'success' && state.areas.length <= PARTIAL_MAX
  const suggestions = !needsCount ? [] : counted?.state === state ? counted.items : null
  useEffect(() => {
    if (state.status !== 'success' || state.areas.length > PARTIAL_MAX) return
    const controller = new AbortController()
    const settle = (items: Suggestion[]) => !controller.signal.aborted && setCounted({ state, items })
    // 칩마다의 실패는 allSettled가 받는다. 거부로 오는 것은 넓히기 단계 자체의 오류(예: count가 동기로 throw)다.
    // 칩 없이 다 센 것으로 두어 '조건 바꾸기'를 보인다. console에는 남기지 않는다(오류에 목적지가 섞일 수 있어 privacy.test가 막는다).
    suggestRelaxations(sentValues.current, state.areas.length, count, controller.signal).then(settle, () => settle([]))
    return () => controller.abort()
  }, [state, count])
  // 우선순위: 상세 패널에서 미리 보는 단계 > 결과 목록 hover > 선택한 동의 고정 단계 > 결과 범위.
  const focus: MapFocus =
    selected && preview
      ? focusOf(selected, preview)
      : railHover
        ? { level: 'dong', code: railHover }
        : selected
          ? focusOf(selected, level)
          : areas.length && !cityView
            ? { level: 'areas', codes: areas.map((a) => a.adm_cd10) }
            : { level: 'seoul' }

  useEffect(() => {
    window.history.replaceState({ [HISTORY_KEY]: 'input' }, '')
    const onPop = (e: PopStateEvent) => {
      const step = stepOf(e.state)
      setSelectedId(null)
      setPreview(null)
      setSheet(null)
      setScreen(step === 'results' || step === 'detail' ? 'results' : 'input')
    }
    window.addEventListener('popstate', onPop)
    return () => window.removeEventListener('popstate', onPop)
  }, [])

  // 요청이 끝나면 결과 제목으로 초점을 옮긴다. 조건 시트(모달)가 열려 있으면 그 안의 초점을 그대로 둔다.
  const sheetOpen = useRef(false)
  useEffect(() => {
    sheetOpen.current = sheet !== null
  }, [sheet])
  useEffect(() => {
    if (sheetOpen.current) return
    if (state.status === 'success') heading.current?.focus()
    else if (state.status === 'error') errorMessage.current?.focus()
  }, [state])
  // 입력 화면에서 넘어오면 제출 버튼이 사라진다. 초점을 결과 제목으로 옮겨 페이지 맨 위로 떨어지지 않게 한다.
  useEffect(() => {
    if (screen === 'results' && !sheetOpen.current) heading.current?.focus()
  }, [screen])

  const run = useCallback(
    (request: AreaRequest, label: string, sent: FormValues) => {
      lastSent.current = filterKey(request)
      sentValues.current = sent
      setFailedValues(sent)
      // 지도의 목적지 핀은 결과를 낸 요청의 목적지다(고치는 중인 입력값이 아니라).
      setSentDest({ name: placeName(label), ...request.destination })
      setSentRequest(request)
      setBuildYear(buildYearOf(sent))
      setRefocusKey((n) => n + 1)
      setSelectedId(null)
      setCityView(false)
      if (stepOf(window.history.state) === 'detail') window.history.replaceState({ [HISTORY_KEY]: 'results' }, '')
      submit(request)
    },
    [submit, setFailedValues],
  )

  // 결과 화면에서 조건을 고치면(시트) 곧바로 다시 찾는다. 건축연도만 바뀌면 지역은 그대로 두고 건물 요청만 바꾼다.
  useEffect(() => {
    if (screen !== 'results' || Object.keys(validateForm(values)).length) return
    const request = toRequest(values)
    const year = buildYearOf(values)
    const sameArea = filterKey(request) === lastSent.current
    if (sameArea && year === buildYear) return
    // 지역이 같은지는 타이머가 울릴 때 다시 본다: 그 사이 "결과 보기"로 이미 보냈으면 또 찾지 않는다.
    const timer = setTimeout(
      () => (filterKey(request) === lastSent.current ? setBuildYear(year) : run(request, values.destination?.label ?? '', values)),
      RERUN_MS,
    )
    return () => clearTimeout(timer)
  }, [values, screen, run, buildYear])

  function start(request: AreaRequest) {
    // 결과 화면에서 지역 조건이 그대로면(건축연도만 바뀜) 지역을 다시 찾지 않는다. 지난 검색이 실패했으면 다시 찾는다.
    const sameArea = screen === 'results' && filterKey(request) === lastSent.current && state.status !== 'error'
    if (sameArea) setBuildYear(buildYearOf(values))
    else run(request, values.destination?.label ?? '', values)
    setReloadNote(false)
    setSheet(null)
    if (screen === 'input') {
      setScreen('results')
      pushStep('results')
    }
  }

  function backToInput() {
    const step = stepOf(window.history.state)
    if (step === 'detail') window.history.go(-2)
    else if (step === 'results') window.history.back()
    else setScreen('input')
  }

  function select(admCd10: string) {
    setSelectedId(admCd10)
    setLevel('dong')
    setPreview(null)
    if (stepOf(window.history.state) !== 'detail') pushStep('detail')
  }

  function closeDetail() {
    setPreview(null)
    if (stepOf(window.history.state) === 'detail') window.history.back()
    else setSelectedId(null)
  }

  function apply(suggestion: Suggestion) {
    // 칩은 지난 지역 검색 때의 값으로 만들었다. 그 뒤 바꾼 건축연도(칩은 넓히지 않는다)는 지금 값을 쓴다.
    const next = { ...suggestion.values, minBuildYear: values.minBuildYear }
    if (Object.keys(validateForm(next)).length) {
      setSheet('conditions')
      return
    }
    setValues(next)
    run(toRequest(next), next.destination?.label ?? '', next)
  }

  return (
    <div className={`app on-${screen}`}>
      <a className="skip-link" href="#main">
        본문으로 건너뛰기
      </a>
      <header className="topbar">
        <h1 className="wordmark">
          {/* 로고 A(docs/design/logo/a-lockup-*.svg). 글자는 currentColor(--text), 노선은 --accent라 밝은·어두운 화면을 토큰이 바꾼다. */}
          <svg className="logo" viewBox="0 0 121.43 40" aria-hidden="true" focusable="false">
            <g fill="none" strokeWidth="2.86" strokeLinecap="round" strokeLinejoin="round">
              <path stroke="currentColor" d="M9.29 7.14L1.43 38.57M7.5 14.29L17.14 38.57M25.71 7.14V38.57M20 22.86H25.71M32.86 18.57H58.57M45.71 18.57V21.43M34.29 27.14H57.14V32.86H34.29V38.57H57.14M72.14 7.14L65.71 21.43M70.21 11.43L78.57 21.43M87.14 7.14V21.43M87.14 14.29H92.86M65.71 27.14H87.14V32.86H65.71V38.57H87.14M120 7.14V38.57" />
              <path stroke="var(--accent)" d="M48.24 6.76L53.57 1.43H90L102.09 13.52M42.14 9.29a3.57 3.57 0 1 0 7.14 0a3.57 3.57 0 1 0 -7.14 0M100 18.57a7.14 7.14 0 1 0 14.29 0a7.14 7.14 0 1 0 -14.29 0" />
            </g>
          </svg>
          <span className="sr-only">서울살이 seoul-sari</span>
        </h1>
        {client.isSample && (
          <p className="sample-flag" role="note" aria-label="예시 데이터">
            예시 데이터 <span aria-hidden="true">—</span> 실제 시세 아님
          </p>
        )}
        <div className="segmented" role="group" aria-label="추천 대상">
          <span className="seg is-on" aria-current="page">
            동네 추천
          </span>
          <button type="button" className="seg" disabled>
            건물 추천 <small>준비 중</small>
          </button>
        </div>
      </header>

      {screen === 'input' ? (
        <InputScreen
          values={values}
          onChange={setValues}
          onSubmit={start}
          busy={state.status === 'loading'}
          reloadNote={reloadNote}
          serverErrors={serverErrors}
        />
      ) : (
        <Stage
          getSafetyFacilities={client.getSafetyFacilities}
          state={state}
          areas={areas}
          sorted={sorted}
          sort={sort}
          selected={selected}
          explanation={selected && explanations?.get(selected.adm_cd10)}
          hoveredId={railHover ?? mapHover}
          focus={focus}
          level={preview ?? level}
          summary={summary(values)}
          destination={sentDest}
          suggestions={suggestions}
          isSample={client.isSample}
          view={view}
          headingRef={heading}
          errorRef={errorMessage}
          onBack={backToInput}
          onEditConditions={() => setSheet('conditions')}
          onOpenGuide={() => setSheet('guide')}
          onView={showView}
          onSort={setSort}
          onSelect={select}
          onRailHover={setRailHover}
          onMapHover={setMapHover}
          onClearZoom={() => {
            setRefocusKey((n) => n + 1)
            if (selected) setLevel('seoul')
            else setCityView(true)
          }}
          onCloseDetail={closeDetail}
          onPreviewLevel={setPreview}
          onLockLevel={(lv, pressed) => {
            setRefocusKey((n) => n + 1)
            setLevel(lv)
            setPreview(null)
            // 좁은 화면의 목록 보기에는 지도가 없다. 단계를 누르면 지도로 넘어가 그 단계를 보여 준다(브라우저 QA F2).
            // Esc로 서울 전체로 돌아갈 때는 보기를 바꾸지 않는다.
            if (pressed && !isWide()) showView('map')
          }}
          onRetry={() => {
            // 다시 시도 버튼은 오류 줄과 함께 사라진다. 초점을 결과 제목에 맡겨 둔다.
            heading.current?.focus()
            retry()
          }}
          onApply={apply}
          buildings={buildings.state}
          onRetryBuildings={buildings.retry}
          refocusKey={refocusKey}
        />
      )}

      <footer className="foot">
        <p className="legal">
          {/* 예시 데이터일 때는 실거래 기반이라고 쓰지 않는다. */}
          {!client.isSample && <><span>과거 실거래 기반 추정 시세(관리비 별도)</span> · </>}
          <span>통근시간은 지하철 기준</span>
        </p>
        {/* 새 탭: 같은 탭으로 가면 메모리에만 있는 검색 결과를 잃는다. */}
        <a className="text-button" href={CREDITS_PAGE} target="_blank" rel="noopener noreferrer">
          사진 출처 <span className="sr-only">(새 탭에서 열림)</span>
        </a>
        <button type="button" className="text-button" onClick={() => setSheet('guide')}>
          데이터 안내
        </button>
        <HealthStatus />
      </footer>

      {sheet === 'conditions' && (
        <Sheet title="조건" onClose={() => setSheet(null)} returnFocus={heading}>
          <ConditionForm
            values={values}
            onChange={setValues}
            onSubmit={start}
            busy={state.status === 'loading'}
            mode="sheet"
            submitLabel="결과 보기"
            serverErrors={serverErrors}
          />
        </Sheet>
      )}
      {sheet === 'guide' && (
        <Sheet title="데이터 안내" onClose={() => setSheet(null)} className="sheet-wide" returnFocus={heading}>
          <DataGuide meta={state.status === 'success' ? state.meta : null} isSample={client.isSample} />
        </Sheet>
      )}
    </div>
  )
}
