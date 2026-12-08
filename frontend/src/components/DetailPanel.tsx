import { useEffect, useId, useRef, useState } from 'react'
import type { Area, AreaMeta } from '../api/types'
import type { BuildingsState } from '../hooks/useBuildings'
import { useDialog } from '../hooks/useDialog'
import { useExit } from '../hooks/useMotion'
import { AMENITY_LABELS, budgetPercent, dongName, FALLBACK_LABELS, guName, isFarFromStation } from '../lib/format'
import type { FocusLevel } from '../lib/mapFocus'
import { prefersReducedMotion } from '../lib/motion'
import { hasSafetyData, SAFETY_PROXY_NOTE } from '../lib/safety'
import { FACTOR_LABELS, FACTORS } from '../lib/weights'
import { hasDongPhoto } from '../media/media'
import BuildingList from './BuildingList'
import SafetyInfo from './SafetyInfo'
import { Icon, Num } from './Icon'
import { DongPhoto } from './Media'
import RouteStrip from './RouteStrip'
import Silhouette from './Silhouette'

interface Props {
  area: Area
  explanation?: string
  meta: AreaMeta
  isSample: boolean
  level: FocusLevel
  onPreview: (level: FocusLevel | null) => void
  // pressed: 위치 줄 단추를 눌렀다(Esc로 서울 전체로 돌아갈 때는 없음)
  onLock: (level: FocusLevel, pressed?: boolean) => void
  onClose: () => void
  buildings: BuildingsState
  maxRent?: number
  selectedBuildingId: string | null
  onSelectBuilding: (buildingId: string) => void
  missingPins: ReadonlySet<string>
  onRetryBuildings: () => void
  onEditConditions: () => void
}

const PHOTO_DELAY_MS = 600
const SAFEMAP_URL = 'https://www.safemap.go.kr/main/smap_renewal.do'
const LEVEL_TAGS: Record<FocusLevel, string> = { seoul: '시', gu: '구', dong: '동', station: '역' }

// 선택한 동의 상세. 데스크톱은 지도 오른쪽에 뜨는 패널, 모바일은 아래 시트(CSS).
// 위치 줄(서울·구·동·역)에 올리거나 초점을 주면 지도가 그 범위로 움직이고, 누르면 그 범위에 고정한다.
export default function DetailPanel({ area: a, explanation, meta, isSample, level, onPreview, onLock, onClose, ...b }: Props) {
  const root = useRef<HTMLElement>(null)
  const heading = useRef<HTMLHeadingElement>(null)
  const buildingHeading = useRef<HTMLHeadingElement>(null)
  const buildingHeadingId = useId()
  const candidates = b.buildings.status === 'success'
    ? b.buildings.dongs.find((dong) => dong.adm_cd10 === a.adm_cd10)?.buildings
    : undefined
  const buildingCount = candidates?.length
  const hasDongSafety = hasSafetyData(a.safety)
  const allDisplayedSafetyMissing = !!candidates?.length && !candidates.some(({ safety }) => hasSafetyData(safety))
  function jumpToBuildings() {
    const target = buildingHeading.current
    if (!target) return
    target.focus({ preventScroll: true })
    target.scrollIntoView?.({ block: 'start', behavior: prefersReducedMotion() ? 'auto' : 'smooth' })
  }
  const closeButton = useRef<HTMLButtonElement>(null)
  // 위치 줄에서 Esc는 서울 전체로(이미 서울이면 닫기), 그 밖에서는 패널을 닫는다.
  const [closing, close] = useExit(onClose)
  useDialog(true, close, root, {
    initialFocus: heading,
    onEscape: (e) => ((e.target as HTMLElement).dataset.level && level !== 'seoul' ? onLock('seoul') : close()),
  })
  useEffect(() => {
    const button = closeButton.current
    if (!button) return
    const rect = button.getBoundingClientRect()
    if (rect.top < 0 || rect.bottom > window.innerHeight) {
      button.scrollIntoView?.({ block: 'nearest', behavior: 'instant' })
    }
  }, [a.adm_cd10])
  const photo = usePhotoReveal(a.adm_cd10, level === 'dong')
  // 가장 높은 항목 하나만 강조색으로 칠한다. 모르는 점수(null)는 고르지 않는다.
  const known = (k: (typeof FACTORS)[number]) => a.breakdown[k] ?? -1
  const topFactor = FACTORS.reduce((best, k) => (known(k) > known(best) ? k : best))

  const segments: [FocusLevel, string][] = [
    ['seoul', '서울특별시'],
    ['gu', guName(a.name)],
    ['dong', dongName(a.name)],
    ['station', a.nearest_station.name],
  ]

  return (
    <section ref={root} className={closing ? 'detail is-closing' : 'detail'} aria-label={`${a.name} 상세`}>
      <button ref={closeButton} type="button" className="icon-button detail-close" aria-label="닫기" onClick={close}>
        <Icon name="close" />
      </button>
      {/* 동 실루엣에서 그 동의 사진으로 넘어간다. 동 사진이 없으면 실루엣만 둔다(구 사진으로 대신하지 않는다).
          사진 밑 글은 두지 않는다(저작자·라이선스는 사진 출처 페이지에). */}
      <figure className={photo ? 'detail-media show-photo' : 'detail-media'}>
        <Silhouette admCd10={a.adm_cd10} className="media media-hero hero-ph" />
        {hasDongPhoto(a.adm_cd10) && (
          <span className="photo-layer">
            <DongPhoto key={a.adm_cd10} admCd10={a.adm_cd10} />
          </span>
        )}
      </figure>
      <div className="where" role="group" aria-label="지도 범위">
        {segments.map(([lv, label]) => (
          <button
            key={lv}
            type="button"
            className="where-seg"
            data-level={lv}
            aria-pressed={level === lv}
            onPointerEnter={() => onPreview(lv)}
            onPointerLeave={() => onPreview(null)}
            onFocus={() => onPreview(lv)}
            onBlur={() => onPreview(null)}
            onClick={() => onLock(lv, true)}
          >
            <span className="where-tag" aria-hidden="true">
              {LEVEL_TAGS[lv]}
            </span>
            {label}
          </button>
        ))}
      </div>

      <h2 ref={heading} tabIndex={-1} className="detail-title">
        {dongName(a.name)}
        <span className="detail-score">
          <Num value={a.score} digits={1} />
        </span>
      </h2>

      {/* 예시 데이터면 아래 시세·표본 수도 지어낸 값이다. 모바일 지도 보기에서는 헤더 꼬리표가 가려지므로 제목 바로 밑에 둔다. */}
      {isSample && (
        <p className="detail-sample">
          <span className="tag tag-warn">예시 데이터</span>
        </p>
      )}

      <div className="detail-quick">
        <p className="detail-metric-label">
          동네 시세와 이동 시간
          {a.rent.fallback !== 'dong' && <> · <span className="tag tag-warn">{FALLBACK_LABELS[a.rent.fallback]}</span></>}
        </p>
        <dl className="big4" aria-label="실거래 중앙값과 이동 시간">
          <div>
            <dt>월세</dt>
            <dd>
              <Num value={a.rent.median_rent} />
              <small>만</small>
            </dd>
          </div>
          <div>
            <dt>보증금</dt>
            <dd>
              <Num value={a.rent.median_deposit} />
              <small>만</small>
            </dd>
          </div>
          <div>
            <dt>통근</dt>
            <dd>
              <Num value={a.commute.minutes} />
              <small>분</small>
            </dd>
          </div>
          <div>
            <dt>역 도보</dt>
            <dd>
              <Num value={a.nearest_station.walk_min} />
              <small>분</small>
            </dd>
          </div>
        </dl>
        <button type="button" className="detail-jump" aria-controls={buildingHeadingId} onClick={jumpToBuildings}>
          {buildingCount ? `건물 ${buildingCount}곳 보기` : '건물 후보 보기'}
          <span aria-hidden="true">↓</span>
        </button>
      </div>

      <RouteStrip commute={a.commute} />

      <ul className="factors" aria-label="항목별 점수">
        {FACTORS.map((k) => (
          <li key={k} className={k === topFactor ? 'is-top' : undefined}>
            <span>{FACTOR_LABELS[k]}</span>
            <span className="factor-bar" aria-hidden="true">
              <span style={{ transform: `scaleX(${(a.breakdown[k] ?? 0) / 100})` }} />
            </span>
            <span className="num">{a.breakdown[k] ?? '—'}</span>
          </li>
        ))}
      </ul>

      {isFarFromStation(a) && (
        <p className="tags"><span className="tag tag-warn">버스 이용 시 달라질 수 있음</span></p>
      )}

      {/* 데이터 품질은 접지 않고 늘 보인다. 대체 단위는 위 경고 꼬리표가 이미 말하니 동 단위일 때만 단위를 적는다. */}
      <p className="quality">
        표본 {a.rent.n.toLocaleString('ko-KR')}건 · {a.rent.fallback === 'dong' && `${FALLBACK_LABELS.dong} · `}
        {meta.rent_period} ·{' '}
        <span className="quality-share">예산 안 거래 {budgetPercent(a.rent.budget_fit_share)}%</span>
      </p>

      <details className="basis">
        <summary>근거</summary>
        <p>{explanation ?? a.reason.text}</p>
        {explanation && <p className="muted">제공된 추천 수치를 바탕으로 Claude가 작성한 설명입니다.</p>}
        <p className="muted">
          {Object.entries(a.amenity)
            .map(([k, v]) => `${AMENITY_LABELS[k] ?? k} ${v ?? '—'}`)
            .join(' · ')}
        </p>
      </details>

      <div className="detail-safety">
        <SafetyInfo
          safety={a.safety}
          basis="dong"
          showMissing
          missingLabel={allDisplayedSafetyMissing ? '동·표시 건물 방범시설 자료 없음' : '동 방범시설 자료 없음'}
        />
        {hasDongSafety && <p className="safety-proxy">{SAFETY_PROXY_NOTE}</p>}
      </div>

      {/* S10c(B): 점수·순위와 무관한 참고 링크. 키 없이 공개 첫 화면으로만 연결한다(동 위치 딥링크 불가). */}
      <p className="quality">
        <a
          className="text-button"
          href={SAFEMAP_URL}
          target="_blank"
          rel="noopener noreferrer"
          aria-describedby="safemap-note"
        >
          생활안전지도에서 범죄주의구간 보기 <span className="sr-only">(새 창에서 열림)</span>
          <span aria-hidden="true">↗</span>
        </a>
      </p>
      <p id="safemap-note" className="quality">
        참고용 외부 정보 · 출처: 경찰청, 생활안전지도 · 동 위치가 아닌 첫 화면으로 열립니다.
      </p>

      <BuildingList
        state={b.buildings}
        announceMissingSafety={hasDongSafety}
        maxRent={b.maxRent}
        headingId={buildingHeadingId}
        headingRef={buildingHeading}
        admCd10={a.adm_cd10}
        selectedId={b.selectedBuildingId}
        onSelect={b.onSelectBuilding}
        missingPins={b.missingPins}
        onRetry={b.onRetryBuildings}
        onEditConditions={b.onEditConditions}
      />
    </section>
  )
}

// 동 단계에 0.6초 머물면 실루엣에서 그 동의 사진으로 바꾼다. 동 사진이 없으면 실루엣을 그대로 둔다.
function usePhotoReveal(admCd10: string, atDong: boolean): boolean {
  const hasPhoto = hasDongPhoto(admCd10)
  const [shown, setShown] = useState(false)
  useEffect(() => {
    if (!hasPhoto || !atDong || prefersReducedMotion()) return
    const timer = setTimeout(() => setShown(true), PHOTO_DELAY_MS)
    return () => clearTimeout(timer)
  }, [hasPhoto, atDong, admCd10])
  return hasPhoto && (shown || prefersReducedMotion())
}
