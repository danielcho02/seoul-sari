import { useEffect, useRef, useState } from 'react'
import type { Area, AreaMeta } from '../api/types'
import type { BuildingsState } from '../hooks/useBuildings'
import { useDialog } from '../hooks/useDialog'
import { useExit } from '../hooks/useMotion'
import { AMENITY_LABELS, dongName, FALLBACK_LABELS, guName, isFarFromStation } from '../lib/format'
import type { FocusLevel } from '../lib/mapFocus'
import { prefersReducedMotion } from '../lib/motion'
import { FACTOR_LABELS, FACTORS } from '../lib/weights'
import { guCredit, hasGuPhoto, needsCredit, sggOf } from '../media/media'
import BuildingList from './BuildingList'
import { Icon, Num } from './Icon'
import { GuPhoto } from './Media'
import RouteStrip from './RouteStrip'
import Silhouette from './Silhouette'

interface Props {
  area: Area
  meta: AreaMeta
  isSample: boolean
  level: FocusLevel
  onPreview: (level: FocusLevel | null) => void
  onLock: (level: FocusLevel) => void
  onClose: () => void
  // 사진 밑 "출처": 데이터 안내를 그 구 사진 항목에 초점을 두고 연다.
  onShowCredit: (sgg5: string) => void
  buildings: BuildingsState
  selectedBuildingId: string | null
  onSelectBuilding: (buildingId: string) => void
  missingPins: ReadonlySet<string>
  onRetryBuildings: () => void
  onEditConditions: () => void
}

const PHOTO_DELAY_MS = 600
const LEVEL_TAGS: Record<FocusLevel, string> = { seoul: '시', gu: '구', dong: '동', station: '역' }

// 선택한 동의 상세. 데스크톱은 지도 오른쪽에 뜨는 패널, 모바일은 아래 시트(CSS).
// 위치 줄(서울·구·동·역)에 올리거나 초점을 주면 지도가 그 범위로 움직이고, 누르면 그 범위에 고정한다.
export default function DetailPanel({ area: a, meta, isSample, level, onPreview, onLock, onClose, onShowCredit, ...b }: Props) {
  const root = useRef<HTMLElement>(null)
  const heading = useRef<HTMLHeadingElement>(null)
  // 위치 줄에서 Esc는 서울 전체로(이미 서울이면 닫기), 그 밖에서는 패널을 닫는다.
  const [closing, close] = useExit(onClose)
  useDialog(true, close, root, {
    initialFocus: heading,
    onEscape: (e) => ((e.target as HTMLElement).dataset.level && level !== 'seoul' ? onLock('seoul') : close()),
  })
  const sgg = sggOf(a.adm_cd10)
  const credit = guCredit(sgg)
  const photo = usePhotoReveal(sgg, level === 'dong')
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
      {/* 동 실루엣에서 구 대표 사진으로 넘어간다. 사진은 그 동이 아니라 구를 대표한다고 밝힌다. */}
      <figure className={photo ? 'detail-media show-photo' : 'detail-media'}>
        <Silhouette admCd10={a.adm_cd10} className="media media-hero hero-ph" />
        <span className="photo-layer">
          <GuPhoto sgg5={sgg} variant="hero" />
        </span>
        {hasGuPhoto(sgg) && credit && (
          <figcaption>
            {guName(a.name)} 대표 사진
            {needsCredit(credit) && (
              <>
                {' · '}
                {credit.author && `${credit.author} · `}
                <button type="button" className="credit-link" aria-label={`${guName(a.name)} 사진 출처`} onClick={() => onShowCredit(sgg)}>
                  출처
                </button>
              </>
            )}
          </figcaption>
        )}
      </figure>
      <button type="button" className="icon-button detail-close" aria-label="닫기" onClick={close}>
        <Icon name="close" />
      </button>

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
            onClick={() => onLock(lv)}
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

      {/* 지도 경로의 글 대체: 도보 → 노선 배지와 역 → 환승 → 도보, 합계 */}
      <RouteStrip commute={a.commute} />

      <dl className="big4">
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

      {(a.rent.fallback !== 'dong' || isFarFromStation(a)) && (
        <p className="tags">
          {a.rent.fallback !== 'dong' && <span className="tag tag-warn">{FALLBACK_LABELS[a.rent.fallback]}</span>}
          {isFarFromStation(a) && <span className="tag tag-warn">버스 이용 시 달라질 수 있음</span>}
        </p>
      )}

      {/* 데이터 품질은 접지 않고 늘 보인다. */}
      <p className="quality">
        표본 {a.rent.n.toLocaleString('ko-KR')}건 · {FALLBACK_LABELS[a.rent.fallback]} · {meta.rent_period}
      </p>

      <details className="basis">
        <summary>근거</summary>
        <p>{a.reason.text}</p>
        <p className="muted">
          {Object.entries(a.amenity)
            .map(([k, v]) => `${AMENITY_LABELS[k] ?? k} ${v ?? '—'}`)
            .join(' · ')}
        </p>
      </details>

      <BuildingList
        state={b.buildings}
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

// 동 단계에 0.6초 머물면 실루엣에서 구 사진으로 바꾼다. 사진이 없으면 실루엣을 그대로 둔다.
function usePhotoReveal(sgg5: string, atDong: boolean): boolean {
  const hasPhoto = hasGuPhoto(sgg5)
  const [shown, setShown] = useState(false)
  useEffect(() => {
    if (!hasPhoto || !atDong || prefersReducedMotion()) return
    const timer = setTimeout(() => setShown(true), PHOTO_DELAY_MS)
    return () => clearTimeout(timer)
  }, [hasPhoto, atDong, sgg5])
  return hasPhoto && (shown || prefersReducedMotion())
}
