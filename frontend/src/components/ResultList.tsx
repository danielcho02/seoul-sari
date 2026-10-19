import type { Area } from '../api/types'
import { FALLBACK_LABELS, isFarFromStation, lineLabel, scoreBucket, won } from '../lib/format'
import { FACTOR_LABELS, FACTORS } from '../lib/weights'

interface Props {
  areas: Area[]
  selectedId: string | null
  onSelect: (admCd10: string) => void
}

export default function ResultList({ areas, selectedId, onSelect }: Props) {
  return (
    <ol className="result-list" aria-label="추천 동 순위">
      {areas.map((a) => (
        <li key={a.adm_cd10}>
          <AreaCard area={a} selected={a.adm_cd10 === selectedId} onSelect={onSelect} />
        </li>
      ))}
    </ol>
  )
}

function AreaCard({ area: a, selected, onSelect }: { area: Area; selected: boolean; onSelect: (id: string) => void }) {
  const headingId = `area-${a.adm_cd10}`
  return (
    <article className={selected ? 'card card-selected' : 'card'} aria-labelledby={headingId}>
      <header className="card-head">
        <span className={`rank bucket-${scoreBucket(a.score)}`}>
          {a.rank}
          <small>위</small>
        </span>
        <h3 id={headingId}>{a.name}</h3>
        <span className="score">
          {a.score.toFixed(1)}
          <small>점</small>
        </span>
      </header>

      <dl className="figures">
        <div>
          <dt>월세 중앙값</dt>
          <dd className="figure">{won(a.rent.median_rent)}</dd>
        </div>
        <div>
          <dt>보증금 중앙값</dt>
          <dd className="figure">{won(a.rent.median_deposit)}</dd>
        </div>
        <div>
          <dt>통근</dt>
          <dd className="figure">
            {a.commute.minutes}분<span className="transfers">환승 {a.commute.transfers}회</span>
          </dd>
        </div>
      </dl>
      <p className={a.rent.fallback === 'dong' ? 'meta-line' : 'meta-line meta-warn'}>
        표본 {a.rent.n.toLocaleString('ko-KR')}건 · {FALLBACK_LABELS[a.rent.fallback]}
      </p>
      <p className="meta-line">
        {a.nearest_station.name} {a.nearest_station.lines.map(lineLabel).join('·')} · 도보 {a.nearest_station.walk_min}분
      </p>
      {isFarFromStation(a) && <p className="meta-line meta-warn">버스 이용 시 달라질 수 있음</p>}

      <ul className="breakdown" aria-label="항목별 점수">
        {FACTORS.map((k) => (
          <li key={k} className={`factor-${k}`}>
            <span className="breakdown-label">{FACTOR_LABELS[k]}</span>
            <span className="bar" aria-hidden="true">
              <span style={{ transform: `scaleX(${a.breakdown[k] / 100})` }} />
            </span>
            <span className="breakdown-value">{a.breakdown[k]}</span>
          </li>
        ))}
      </ul>

      <p className="reason">{a.reason.text}</p>

      <button type="button" className="button-secondary" aria-pressed={selected} onClick={() => onSelect(a.adm_cd10)}>
        {a.name} 상세 보기
      </button>
    </article>
  )
}
