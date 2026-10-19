import { useLayoutEffect, useRef } from 'react'
import type { Area } from '../api/types'
import { useDongMap } from '../hooks/useDongMap'
import { dongName } from '../lib/format'
import { MOTION, prefersReducedMotion } from '../lib/motion'
import { Num } from './Icon'
import { GuMedia } from './Media'
import { guSlot, mediaCredit } from '../media/media'

interface Props {
  areas: Area[]
  selectedId: string | null
  onSelect: (admCd10: string) => void
  onHover: (admCd10: string | null) => void
}

// 지도 아래에 붙는 결과 띠. 순서가 바뀌면 FLIP으로 제자리까지 미끄러진다.
export default function ResultRail({ areas, selectedId, onSelect, onHover }: Props) {
  const list = useRef<HTMLOListElement>(null)
  const before = useRef(new Map<string, DOMRect>())
  const order = areas.map((a) => a.adm_cd10).join()

  useLayoutEffect(() => {
    const items = Array.from(list.current?.querySelectorAll<HTMLElement>('[data-code]') ?? [])
    const animate = !prefersReducedMotion()
    for (const el of items) {
      const prev = before.current.get(el.dataset.code!)
      const now = el.getBoundingClientRect()
      const dx = prev ? prev.left - now.left : 0
      if (animate && dx && typeof el.animate === 'function')
        el.animate([{ transform: `translateX(${dx}px)` }, { transform: 'none' }], {
          duration: MOTION.normal,
          easing: 'cubic-bezier(0.22, 1, 0.36, 1)',
        })
    }
    before.current = new Map(items.map((el) => [el.dataset.code!, el.getBoundingClientRect()]))
  }, [order])

  return (
    <ol ref={list} className="rail" aria-label="추천 동 순위">
      {areas.map((a) => (
        <li key={a.adm_cd10} data-code={a.adm_cd10}>
          <button
            type="button"
            className="rail-item"
            aria-pressed={a.adm_cd10 === selectedId}
            aria-label={`${a.rank}위 ${a.name} 월세 ${a.rent.median_rent}만원`}
            onClick={() => onSelect(a.adm_cd10)}
            onPointerEnter={() => onHover(a.adm_cd10)}
            onPointerLeave={() => onHover(null)}
            onFocus={() => onHover(a.adm_cd10)}
            onBlur={() => onHover(null)}
          >
            <Thumb area={a} />
            <span className="rail-rank">{a.rank}</span>
            <span className="rail-name">{dongName(a.name)}</span>
            <span className="rail-price">
              <Num value={a.rent.median_rent} />만
            </span>
            {a.rent.fallback !== 'dong' && <span className="tag">구 단위</span>}
          </button>
        </li>
      ))}
    </ol>
  )
}

// 사진이 없으면 회색 판 위에 그 동의 실제 경계 실루엣을 그린다.
export function Thumb({ area, size = 'thumb' }: { area: Area; size?: 'thumb' | 'hero' }) {
  const map = useDongMap()
  if (mediaCredit(guSlot(area.adm_cd10))?.downloaded) return <GuMedia admCd10={area.adm_cd10} size={size} />
  const shape = map.status === 'ready' ? map.map.byCode.get(area.adm_cd10) : undefined
  return (
    <span className={`media media-${size} media-ph`} aria-hidden="true">
      {shape && (
        <svg className="silhouette" viewBox={shape.box.join(' ')} preserveAspectRatio="xMidYMid meet">
          <path d={shape.d} />
        </svg>
      )}
    </span>
  )
}
