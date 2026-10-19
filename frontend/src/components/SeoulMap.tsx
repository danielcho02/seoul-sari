import { memo, useEffect, useMemo, useRef, useState, type MouseEvent, type PointerEvent, type RefObject } from 'react'
import type { Area } from '../api/types'
import { useDongMap } from '../hooks/useDongMap'
import { useViewBoxTween } from '../hooks/useMotion'
import { scoreBucket } from '../lib/format'
import { placeLabels, type DongShape, type GuShape, type ProjectedMap } from '../lib/geo'
import { focusBox, focusCodes, type Box, type MapFocus } from '../lib/mapFocus'

export interface MapProps {
  areas: Area[]
  selectedId: string | null
  hoveredId: string | null
  // 주지 않으면 선택한 동(없으면 서울 전체)을 보여 준다.
  focus?: MapFocus
  dimmed?: boolean
  onSelect: (admCd10: string) => void
  onHover: (admCd10: string | null) => void
  onClear: () => void
}

const PIN_COUNT = 9
const LEGEND = [0, 20, 40, 60, 80]

// 카카오 키 없이 쓰는 기본 지도. 427개 동을 SVG로 그리고 추천 동만 점수 색을 입힌다.
export default function SeoulMap(props: MapProps) {
  const state = useDongMap()
  return (
    <div className={props.dimmed ? 'map is-dimmed' : 'map'}>
      {state.status === 'ready' && <MapCanvas {...props} map={state.map} />}
      {state.status === 'failed' && <p className="map-note">지도를 불러오지 못했습니다</p>}
      {/* 점수 색은 결과가 있을 때만 뜻이 있다. */}
      {props.areas.length > 0 && (
        <ul className="legend" aria-label="점수 구간">
          {LEGEND.map((v, i) => (
            <li key={v} className={`s${i}`}>
              {v}
            </li>
          ))}
        </ul>
      )}
    </div>
  )
}

function MapCanvas({ map, areas, selectedId, hoveredId, focus, onSelect, onHover, onClear }: MapProps & { map: ProjectedMap }) {
  const frame = useRef<HTMLDivElement>(null)
  const size = useElementSize(frame)
  const target: MapFocus = focus ?? (selectedId ? { level: 'dong', code: selectedId } : { level: 'seoul' })
  const vb = useViewBoxTween(besidePanel(focusBox(map, target), !!selectedId))
  const scores = useMemo(() => new Map(areas.map((a) => [a.adm_cd10, a.score])), [areas])
  const bright = focusCodes(map, target)
  const highlight = [...new Set([...bright, selectedId, hoveredId])].filter((c): c is string => !!c && map.byCode.has(c))
  const pins = [...areas].sort((a, b) => a.rank - b.rank).slice(0, PIN_COUNT)
  const zoomed = target.level !== 'seoul'

  const codeOf = (e: MouseEvent | PointerEvent) => (e.target as Element).getAttribute('data-code')
  const handleClick = (e: MouseEvent) => {
    const code = codeOf(e)
    if (code && scores.has(code)) onSelect(code)
  }
  const handleOver = (e: PointerEvent) => {
    const code = codeOf(e)
    onHover(code && scores.has(code) ? code : null)
  }

  return (
    <div ref={frame} className="map-frame">
      <svg
        className={bright.length ? 'map-svg is-focused' : 'map-svg'}
        role="img"
        aria-label="서울 행정동 지도"
        viewBox={vb.join(' ')}
        preserveAspectRatio="xMidYMid meet"
      >
        {/* 다각형은 마우스 보조 수단이다. 키보드는 아래 핀 버튼으로 같은 일을 한다. */}
        <g className="dongs" onClick={handleClick} onPointerOver={handleOver} onPointerLeave={() => onHover(null)}>
          <DongLayer shapes={map.shapes} scores={scores} />
        </g>
        <GuLayer gus={map.gus} />
        {vb[2] >= map.width * CITY_ZOOM && <GuLabels gus={map.gus} scale={size.w ? Math.min(size.w / vb[2], size.h / vb[3]) : 1} />}
        <g className="dong-focus-layer" aria-hidden="true">
          {highlight.map((code) => {
            const s = map.byCode.get(code)!
            const score = scores.get(code)
            const tone = score === undefined ? '' : ` s${scoreBucket(score)}`
            return <path key={code} className={`dong-focus${tone}${code === selectedId ? ' is-selected' : ''}`} d={s.d} />
          })}
        </g>
      </svg>

      <ol className="pins" aria-label="지도 핀">
        {pins.map((a) => {
          const shape = map.byCode.get(a.adm_cd10)
          const position = shape && pinPosition(shape, vb, size)
          // 확대해서 화면 밖으로 나간 핀은 빼서 보이지 않는 탭 정지가 생기지 않게 한다.
          if (!shape || !position) return null
          const selected = a.adm_cd10 === selectedId
          return (
            <li key={a.adm_cd10} style={position}>
              <button
                type="button"
                className="pin"
                aria-label={`${a.rank}위 ${a.name}, ${a.rent.median_rent}만원`}
                aria-pressed={selected}
                data-state={selected ? 'selected' : a.adm_cd10 === hoveredId ? 'hover' : undefined}
                onClick={() => onSelect(a.adm_cd10)}
                onPointerEnter={() => onHover(a.adm_cd10)}
                onPointerLeave={() => onHover(null)}
              >
                {a.rank} · {a.rent.median_rent}만
              </button>
            </li>
          )
        })}
      </ol>

      {zoomed && (
        <button type="button" className="map-reset" onClick={onClear}>
          전체 보기
        </button>
      )}
    </div>
  )
}

// 427개 경로는 결과가 바뀔 때만 다시 그린다(hover·확대 때는 그대로).
const DongLayer = memo(function DongLayer({ shapes, scores }: { shapes: DongShape[]; scores: Map<string, number> }) {
  return shapes.map((s) => {
    const score = scores.get(s.code)
    return (
      <path
        key={s.code}
        className={score === undefined ? 'dong' : `dong s${scoreBucket(score)}`}
        d={s.d}
        data-code={s.code}
        data-score={score}
      />
    )
  })
})

// 구 경계선은 동 경계보다 진한 1px 선. 확대해도 늘 그린다.
const GuLayer = memo(function GuLayer({ gus }: { gus: GuShape[] }) {
  return (
    <g className="gu-layer" aria-hidden="true">
      {gus.map((g) => (
        <path key={g.code} className="gu" d={g.d} />
      ))}
    </g>
  )
})

// 서울 전체가 보일 때만 구 이름을 단다. 화면 글자 크기(12px)를 지도 단위로 바꿔 겹치는 이름은 뺀다.
const CITY_ZOOM = 0.9
const LABEL_PX = 12
function GuLabels({ gus, scale }: { gus: GuShape[]; scale: number }) {
  const size = LABEL_PX / scale
  const kept = placeLabels(
    gus.map((g) => {
      const w = g.name.length * size
      return { id: g.code, x: g.label[0] - w / 2, y: g.label[1] - size / 2, w, h: size }
    }),
  )
  return (
    <g className="gu-labels" aria-hidden="true" style={{ fontSize: size }}>
      {gus
        .filter((g) => kept.has(g.code))
        .map((g) => (
          <text key={g.code} className="gu-label" x={g.label[0]} y={g.label[1]} textAnchor="middle" dominantBaseline="central">
            {g.name}
          </text>
        ))}
    </g>
  )
}

// 데스크톱에서는 상세 패널이 지도 오른쪽 약 1/3을 덮으므로 초점을 왼쪽으로 민다(모바일은 아래 시트라 그대로).
const PANEL_SHARE = 0.34
function besidePanel([x, y, w, h]: Box, panelOpen: boolean): Box {
  const wide = typeof window.matchMedia === 'function' && window.matchMedia('(min-width: 1024px)').matches
  return panelOpen && wide ? [x + (w * PANEL_SHARE) / 2, y, w, h] : [x, y, w, h]
}

// 핀은 SVG 밖 HTML 버튼이라 viewBox 변환을 직접 계산한다(meet: 짧은 쪽에 맞추고 가운데 정렬).
function pinPosition(shape: DongShape, [x, y, w, h]: Box, size: { w: number; h: number }) {
  const [lx, ly] = shape.label
  if (!size.w || !size.h) return { left: `${((lx - x) / w) * 100}%`, top: `${((ly - y) / h) * 100}%` }
  const scale = Math.min(size.w / w, size.h / h)
  const px = (size.w - w * scale) / 2 + (lx - x) * scale
  const py = (size.h - h * scale) / 2 + (ly - y) * scale
  if (px < 0 || py < 0 || px > size.w || py > size.h) return null
  return { transform: `translate(${px}px, ${py}px)` }
}

function useElementSize(ref: RefObject<HTMLElement | null>) {
  const [size, setSize] = useState({ w: 0, h: 0 })
  useEffect(() => {
    const el = ref.current
    if (!el) return
    // 첫 그림부터 핀 자리가 맞도록 바로 한 번 잰다.
    const rect = el.getBoundingClientRect()
    setSize({ w: rect.width, h: rect.height })
    if (typeof ResizeObserver === 'undefined') return
    const ro = new ResizeObserver(([entry]) => setSize({ w: entry.contentRect.width, h: entry.contentRect.height }))
    ro.observe(el)
    return () => ro.disconnect()
  }, [ref])
  return size
}
