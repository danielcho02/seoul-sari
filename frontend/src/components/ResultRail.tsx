import { useLayoutEffect, useRef, type CSSProperties } from 'react'
import type { Area } from '../api/types'
import { dongName } from '../lib/format'
import { MOTION, prefersReducedMotion } from '../lib/motion'
import { hasGuPhoto, sggOf } from '../media/media'
import { Num } from './Icon'
import { GuPhoto } from './Media'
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
  const list = useRef<HTMLOListElement>(null)
  const before = useRef(new Map<string, [number, number]>())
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
            aria-label={`${a.rank}위 ${a.name} 월세 ${a.rent.median_rent}만원`}
            onClick={() => onSelect(a.adm_cd10)}
            // 확대 미리보기는 포인터에만 붙인다. 키보드 초점은 순서대로 지나가며 지도를 흔들지 않는다.
            onPointerEnter={() => onHover(a.adm_cd10)}
            onPointerLeave={() => onHover(null)}
          >
            <span className="rail-rank num">{a.rank}</span>
            <Thumb area={a} />
            <span className="rail-name">{dongName(a.name)}</span>
            <span className="rail-price num">
              <Num value={a.rent.median_rent} />만
            </span>
            {a.rent.fallback !== 'dong' && <span className="tag">구 단위</span>}
          </button>
        </li>
      ))}
    </ol>
  )
}

// 40×40 썸네일: 구 대표 사진, 없으면 옅은 원 위의 동 실루엣.
function Thumb({ area }: { area: Area }) {
  const sgg = sggOf(area.adm_cd10)
  if (hasGuPhoto(sgg)) return <GuPhoto sgg5={sgg} variant="thumb" />
  return <Silhouette admCd10={area.adm_cd10} className="thumb-ph" />
}
