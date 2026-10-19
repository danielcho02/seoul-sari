import type { Ref } from 'react'
import type { Area, AreaMeta } from '../api/types'
import { AMENITY_LABELS, FALLBACK_LABELS, isFarFromStation, lineLabel, won } from '../lib/format'

interface Props {
  area: Area
  meta: AreaMeta
  headingRef: Ref<HTMLHeadingElement>
}

export default function AreaDetail({ area: a, meta, headingRef }: Props) {
  const headingId = `detail-${a.adm_cd10}`
  return (
    <section className="detail" aria-labelledby={headingId}>
      <h3 id={headingId} ref={headingRef} tabIndex={-1}>
        {a.name} 상세
      </h3>
      <dl className="detail-grid">
        <div>
          <dt>종합 점수</dt>
          <dd>{a.score.toFixed(1)}점 · {a.rank}위</dd>
        </div>
        <div>
          <dt>월세·보증금 중앙값</dt>
          <dd>
            {won(a.rent.median_rent)} / {won(a.rent.median_deposit)}
          </dd>
        </div>
        <div>
          <dt>예산 안 거래 비율</dt>
          <dd>{Math.round(a.rent.budget_fit_share * 100)}%</dd>
        </div>
        <div>
          <dt>표본</dt>
          <dd>
            {a.rent.n.toLocaleString('ko-KR')}건 · {FALLBACK_LABELS[a.rent.fallback]}
          </dd>
        </div>
        <div>
          <dt>집계 기간</dt>
          <dd>{meta.rent_period}</dd>
        </div>
        <div>
          <dt>통근(지하철)</dt>
          <dd>
            {a.commute.minutes}분 · 환승 {a.commute.transfers}회
          </dd>
        </div>
        <div>
          <dt>가까운 역</dt>
          <dd>
            {a.nearest_station.name} ({a.nearest_station.lines.map(lineLabel).join('·')}) · 도보{' '}
            {a.nearest_station.walk_min}분
            {isFarFromStation(a) && <span className="meta-warn"> · 버스 이용 시 달라질 수 있음</span>}
          </dd>
        </div>
        {Object.entries(a.amenity).map(([k, v]) => (
          <div key={k}>
            <dt>{AMENITY_LABELS[k] ?? k}</dt>
            <dd>{v}곳</dd>
          </div>
        ))}
      </dl>
      <p className="reason">{a.reason.text}</p>
      <p className="field-hint">
        {a.reason.source === 'template' ? '계산된 수치로 만든 안내 문장입니다.' : 'AI가 계산된 수치만 보고 쓴 문장입니다.'}
        {meta.sources.conversion_rate.stale && ' 전월세전환율은 최신 값을 받지 못해 지난 값을 썼습니다.'}
      </p>
    </section>
  )
}
