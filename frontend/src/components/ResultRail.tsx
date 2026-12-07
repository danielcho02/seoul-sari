import { useId, useLayoutEffect, useRef, type CSSProperties } from 'react'
import type { Area } from '../api/types'
import { dongName, isFarFromStation } from '../lib/format'
import { MOTION, prefersReducedMotion } from '../lib/motion'
import { hasSafetyData } from '../lib/safety'
import { Num } from './Icon'
import RouteStrip from './RouteStrip'
import SafetyInfo from './SafetyInfo'
import Silhouette from './Silhouette'

interface Props {
  areas: Area[]
  selectedId: string | null
  onSelect: (admCd10: string) => void
  onHover: (admCd10: string | null) => void
}

// 순위 목록. 데스크톱은 지도 아래 가장자리에 붙은 가로 띠, 모바일은 세로 목록(CSS).
// 순서가 바뀌면 FLIP으로 제자리까지 미끄러진다.
export default function ResultRail({ areas, selectedId, onSelect, onHover }: Props) {
  const safetyId = useId()
  const list = useRef<HTMLOListElement>(null)
  const before = useRef(new Map<string, [number, number]>())
  const hasKnownSafety = areas.some((area) => hasSafetyData(area.safety))
  const order = areas.map((a) => a.adm_cd10).join()

  useLayoutEffect(() => {
    const items = Array.from(list.current?.querySelectorAll<HTMLElement>('[data-code]') ?? [])
    const animate = !prefersReducedMotion()
    for (const el of items) {
      // offsetLeft/Top은 목록 스크롤과 무관하다.
      const prev = before.current.get(el.dataset.code!)
      const dx = prev ? prev[0] - el.offsetLeft : 0
      const dy = prev ? prev[1] - el.offsetTop : 0
      if (animate && (dx || dy) && typeof el.animate === 'function')
        el.animate([{ transform: `translate(${dx}px, ${dy}px)` }, { transform: 'none' }], {
          duration: MOTION.normal,
          easing: 'cubic-bezier(0.22, 1, 0.36, 1)',
        })
    }
    before.current = new Map(items.map((el) => [el.dataset.code!, [el.offsetLeft, el.offsetTop]]))
  }, [order])

  return (
    <ol ref={list} className="rail" aria-label="추천 동 순위">
      {areas.map((a, i) => (
        // --i: 들어올 때 차례(app.css의 60ms 간격 등장)
        <li key={a.adm_cd10} data-code={a.adm_cd10} style={{ '--i': i } as CSSProperties}>
          <button
            type="button"
            className="rail-item"
            aria-pressed={a.adm_cd10 === selectedId}
            aria-label={railLabel(a)}
            aria-describedby={hasKnownSafety ? `${safetyId}-${a.adm_cd10}` : undefined}
            onClick={() => onSelect(a.adm_cd10)}
            // 확대 미리보기는 포인터에만 붙인다. 키보드 초점은 순서대로 지나가며 지도를 흔들지 않는다.
            onPointerEnter={() => onHover(a.adm_cd10)}
            onPointerLeave={() => onHover(null)}
          >
            <span className="rail-rank num">{a.rank}</span>
            {/* 같은 구가 여러 번 나와도 겹치지 않게, 목록에는 구 사진 대신 그 동의 경계 모양을 둔다. */}
            <Silhouette admCd10={a.adm_cd10} className="thumb-ph" />
            <span className="rail-name">{dongName(a.name)}</span>
            <span className="rail-price num">
              <Num value={a.rent.median_rent} />만
            </span>
            <span className="rail-meta num">
              통근 {a.commute.minutes}분 · 역 도보 {a.nearest_station.walk_min}분
            </span>
            {/* hover·초점에서 둘째 줄 자리에 경로 도식(장식, 읽을 내용은 버튼 이름에 있다) */}
            <RouteStrip commute={a.commute} variant="compact" />
            {(a.rent.fallback !== 'dong' || isFarFromStation(a)) && (
              <span className="rail-tags">
                {a.rent.fallback !== 'dong' && <span className="tag">구 단위</span>}
                {isFarFromStation(a) && <span className="tag">역 1km+</span>}
              </span>
            )}
            <SafetyInfo id={`${safetyId}-${a.adm_cd10}`} safety={a.safety} basis="dong" showMissing={hasKnownSafety} />
          </button>
        </li>
      ))}
    </ol>
  )
}

// "1위 관악구 낙성대동 월세 48만원, 통근 11분, 역 도보 7분"(+ 역에서 1km 넘게 멂)
function railLabel(a: Area): string {
  const far = isFarFromStation(a) ? ', 역에서 1km 넘게 멂' : ''
  return `${a.rank}위 ${a.name} 월세 ${a.rent.median_rent}만원, 통근 ${a.commute.minutes}분, 역 도보 ${a.nearest_station.walk_min}분${far}`
}
