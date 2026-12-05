import { memo, useEffect, useId, useMemo, useRef, useState, type MouseEvent, type PointerEvent, type RefObject } from 'react'
import type { Area } from '../api/types'
import type { FacilitiesState } from '../hooks/useSafetyFacilities'
import { FACILITY_KINDS } from '../lib/safety'
import FacilityLegend from './FacilityLegend'
import { useDongMap } from '../hooks/useDongMap'
import { useMapCamera } from '../hooks/useMapCamera'
import { useReducedMotion } from '../hooks/useMotion'
import { useSubway } from '../hooks/useSubway'
import { scoreStep, scoreSteps, stepLabel, type ScoreSteps } from '../lib/format'
import { placeLabels, type DongShape, type GuShape, type ProjectedMap } from '../lib/geo'
import { fitToSafeArea, focusBox, focusCodes, isWide, markerFits, overlayInsets, routeFocusBox, type Box, type Insets, type MapFocus } from '../lib/mapFocus'
import type { BuildingPin } from '../lib/buildings'
import { screenToMap } from '../lib/camera'
import type { LabelBox } from '../lib/geo'
import { placeMarkers } from '../lib/markers'
import { spacedBox } from '../lib/pins'
import { BuildingPins, DongPins } from './MapPins'
import { drawRoute, projectSubway } from '../lib/subwayLayer'
import './SeoulMap.css'
import { RouteLayer, StationLabels, Stations, SubwayLines } from './SubwayLayers'

// 목적지 표시(검은 핀 + 이름 알약). 화면 상태로만 받고 어디에도 남기지 않는다.
export interface MapDestination {
  name: string
  lat: number
  lng: number
}

export interface MapProps {
  facilities?: FacilitiesState
  isSample?: boolean
  areas: Area[]
  selectedId: string | null
  hoveredId: string | null
  // 주지 않으면 선택한 동(없으면 서울 전체)을 보여 준다.
  focus?: MapFocus
  destination?: MapDestination | null
  dimmed?: boolean
  onSelect: (admCd10: string) => void
  onHover: (admCd10: string | null) => void
  onClear: () => void
  // 열린 동 상세의 건물 핀(S6b). 누르면 상세 목록의 그 행이 강조된다.
  buildingPins?: BuildingPin[]
  selectedBuildingId?: string | null
  onSelectBuilding?: (buildingId: string) => void
  // 위치 줄·"전체 보기"·새 검색 때 바뀐다. 바뀌면 사용자가 움직인 보기를 버리고 포커스로 다시 맞춘다.
  refocusKey?: number
}

const PIN_COUNT = 9
// 가장 많이 확대했을 때의 지도 폭(지도 좌표, 전체 약 1000). 역 단계(45)보다 조금 더 들어간다.
const MIN_VIEW_W = 30
// 가장 많이 축소했을 때: '서울' 단계 맞춤보다 이만큼 더 넓게.
const MAX_ZOOM_OUT = 1.3
const ZOOM_STEP = 1.5
// 건물 핀은 동·역 단계에서 이만큼(지도 폭, 지도 좌표) 가까이 볼 때만 찍는다(결정 3). 멀리서는 읽을 수 없고 동 핀을 가린다.
const BUILDING_MAX_VIEW_W = 400
const STACK_ZOOM = 2
const DEST_ID = 'destination'
const quantize = (n: number) => Math.exp(Math.round(Math.log(n) / 0.02) * 0.02)

// 카카오 키 없이 쓰는 기본 지도. 427개 동을 SVG로 그리고 추천 동만 점수 색(무채색 단계)을 입힌다.
// 그 위에 지하철 노선(배경)과 선택한 동의 경로(강조)를 얹는다.
export default function SeoulMap(props: MapProps) {
  const state = useDongMap()
  return (
    <div className={props.dimmed ? 'map is-dimmed' : 'map'}>
      {state.status === 'ready' && <MapCanvas {...props} map={state.map} />}
      {state.status === 'failed' && <p className="map-note">지도를 불러오지 못했습니다</p>}
    </div>
  )
}

function MapCanvas({ map, areas, selectedId, hoveredId, focus, destination, onSelect, onHover, onClear, ...b }: MapProps & { map: ProjectedMap }) {
  const frame = useRef<HTMLDivElement>(null)
  const size = useElementSize(frame)
  const sized = size.w > 0 && size.h > 0
  const clipId = useId()
  const helpId = useId()
  const reduced = useReducedMotion()
  const subwayState = useSubway()
  const subway = subwayState.status === 'ready' ? subwayState.subway : null
  const [revealed, setRevealed] = useState<string | null>(null)
  const target: MapFocus = focus ?? (selectedId ? { level: 'dong', code: selectedId } : { level: 'seoul' })

  const layer = useMemo(() => (subway ? projectSubway(subway.geo, map) : null), [subway, map])
  const selected = areas.find((a) => a.adm_cd10 === selectedId)
  const facilities = b.facilities?.status === 'ready' ? b.facilities.data : null
  const origin = selected && map.byCode.get(selected.adm_cd10)?.label
  const { lat, lng } = destination ?? {}
  const route = useMemo(() => {
    if (!subway || !layer || !selected || !origin) return null
    const end = lat !== undefined && lng !== undefined ? map.project(lng, lat) : null
    const drawn = drawRoute(subway, layer, map, selected.commute.legs, origin, end)
    // 그릴 선이 하나도 없으면(목적지를 모르는 걷기 경로 등) 경로 표시를 하지 않는다.
    return drawn.walks.length || drawn.rides.length ? drawn : null
  }, [subway, layer, map, selected, origin, lat, lng])

  // 크기를 알면 지도 위에 뜬 것들이 덮는 가장자리를 빼고 맞춘다(테스트 환경처럼 크기를 모르면 그대로).
  // 선택한 동을 볼 때는 경로 전체(목적지 포함)가 들어오게 넓힌다. 맞춤 여백은 단계마다 다르고(서울 단계는 넓게),
  // 카메라, 이동 한계, 핀 표시가 모두 같은 지도 내부 여백을 쓴다.
  const wide = isWide()
  const margins = overlayInsets(wide)
  const insets = sized ? margins : null
  const box = route && target.level === 'dong' && target.code === selectedId ? routeFocusBox(map, target.code, route.box) : focusBox(map, target)
  const whole: Box = [0, 0, map.width, map.height]
  const overview = sized ? fitToSafeArea(whole, size, margins) : whole
  const { vb, moved, zoomBy, zoomAtPoint } = useMapCamera({
    frame,
    target: sized ? fitToSafeArea(box, size, margins) : box,
    size,
    limits: { bounds: whole, minW: MIN_VIEW_W, maxW: overview[2] * MAX_ZOOM_OUT, insets: insets ?? { top: 0, right: 0, bottom: 0, left: 0 } },
    refocusKey: b.refocusKey ?? 0,
  })
  const zoomed = target.level !== 'seoul' || moved
  const fits = (spot: LabelBox, pad = 0) => !sized || markerFits(
    { ...spot, x: spot.x - pad, y: spot.y - pad, w: spot.w + 2 * pad, h: spot.h + 2 * pad }, size, wide, zoomed,
  )
  // 지도 좌표 1px의 크기(선 굵기·글자 크기를 화면 px로 맞출 때). 크기를 모르면 1.
  // 확대 중 매 프레임 바뀌지 않게 2% 단위로 끊는다(역 392개 memo가 맞도록).
  const unit = size.w && size.h ? quantize(1 / Math.min(size.w / vb[2], size.h / vb[3])) : 1
  const city = vb[2] >= map.width * CITY_ZOOM
  const scores = useMemo(() => new Map(areas.map((a) => [a.adm_cd10, a.score])), [areas])
  const steps = useMemo(() => scoreSteps(areas.map((a) => a.score)), [areas])
  const bright = focusCodes(map, target)
  const highlight = [...new Set([...bright, selectedId, hoveredId])].filter((c): c is string => !!c && map.byCode.has(c))
  // 덮이는 가장자리 밖·화면 밖 핀은 빼고, 겹치는 핀은 순위가 낮은 쪽을 점으로 접는다.
  const pins = [...areas]
    .sort((a, b) => a.rank - b.rank)
    .slice(0, PIN_COUNT)
    .flatMap((a) => {
      const shape = map.byCode.get(a.adm_cd10)
      const at = shape && pinPlacement(shape.label, vb, size, insets)
      if (!at) return []
      const label = `${a.rank} · ${a.rent.median_rent}만`
      const dot = spacedBox({ id: a.adm_cd10, x: at.x ?? 0, y: at.y ?? 0, label })
      return fits(dot, 2) ? [{ area: a, at, label }] : []
    })
  const dest = destination && pinPlacement(map.project(destination.lng, destination.lat), vb, size, insets)
  const pinned = new Set([selectedId, hoveredId, revealed].filter((c): c is string => !!c))
  const closeUp = (target.level === 'dong' || target.level === 'station') && vb[2] <= BUILDING_MAX_VIEW_W
  const buildings = closeUp
    ? (b.buildingPins ?? []).flatMap((pin) => {
        const at = pinPlacement(map.project(pin.lng, pin.lat), vb, size, insets)
        if (!at) return []
        const hit = { id: pin.id, x: (at.x ?? 0) - 22, y: (at.y ?? 0) - 22, w: 44, h: 44 }
        return fits(hit) ? [{ pin, at }] : []
      })
    : []
  // 목적지 점은 늘 보이고 결과 알약이 그 점과 건물 핀을 피한다. 목적지 이름은 다른 표지에 가리면 뺀다. 겹치는 점은 묶는다.
  const destPoint = dest && destination ? { id: DEST_ID, x: dest.x ?? 0, y: dest.y ?? 0, label: destination.name } : null
  // 올려 둔 묶음 점은 알약으로 펼치지 않는다(펼치면 자리가 움직여 누를 수 없다). 고르거나 펼친 핀만 늘 알약.
  const pillFits = (spot: LabelBox) => fits(spot, 9)
  const base = placeMarkers(pins, buildings, destPoint, new Set([selectedId, revealed].filter((c): c is string => !!c)), pillFits)
  const hoveredStack = !!hoveredId && !!base.extra.get(hoveredId) && !!base.pills && !base.pills.has(hoveredId)
  const layout = hoveredStack ? base : placeMarkers(pins, buildings, destPoint, pinned, pillFits)
  // 표지가 덮는 화면 자리를 지도 좌표로(그 밑의 역 이름표를 뺀다).
  const px = sized ? Math.min(size.w / vb[2], size.h / vb[3]) : 1
  const labelCovers: LabelBox[] = layout.covers.map((c) => {
    const [x, y] = screenToMap(vb, size, [c.x, c.y])
    return { id: c.id, x, y, w: c.w / px, h: c.h / px }
  })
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
    <div
      ref={frame}
      className="map-frame"
      // 이름 붙은 영역이라 스크린 리더가 둘러보기 모드에서 범례·핀을 그대로 읽는다. 조작 안내는 설명으로 따로 둔다.
      role="region"
      aria-label="지도"
      aria-describedby={helpId}
      tabIndex={0}
    >
      <p id={helpId} className="sr-only">
        방향키로 이동, +와 −로 확대·축소. 끌거나 두 손가락으로 움직이고, 두 번 눌러 확대합니다.
      </p>
      <svg
        className={bright.length ? 'map-svg is-focused' : 'map-svg'}
        role="img"
        aria-label="서울 행정동 지도"
        viewBox={vb.join(' ')}
        preserveAspectRatio="xMidYMid meet"
      >
        {map.gus.length > 0 && (
          <defs>
            <clipPath id={clipId}>
              {map.gus.map((g) => (
                <path key={g.code} d={g.d} />
              ))}
            </clipPath>
          </defs>
        )}
        {/* 다각형은 마우스 보조 수단이다. 키보드는 아래 핀 버튼으로 같은 일을 한다. */}
        <g className="dongs" onClick={handleClick} onPointerOver={handleOver} onPointerLeave={() => onHover(null)}>
          <DongLayer shapes={map.shapes} scores={scores} steps={steps} />
        </g>
        <g className="dong-focus-layer" aria-hidden="true">
          {highlight.map((code) => {
            const s = map.byCode.get(code)!
            const score = scores.get(code)
            const tone = score === undefined ? '' : ` s${scoreStep(score, steps)}`
            return <path key={code} className={`dong-focus${tone}${code === selectedId ? ' is-selected' : ''}`} d={s.d} />
          })}
        </g>
        <GuLayer gus={map.gus} />
        {layer && <SubwayLines layer={layer} clip={map.gus.length ? clipId : null} muted={!!route} />}
        {/* 경계 바로 밖 역(광명·과천 등)도 노선처럼 잘라낸다. */}
        {layer && (
          <g clipPath={map.gus.length ? `url(#${clipId})` : undefined}>
            <Stations layer={layer} all={!city} unit={unit} />
          </g>
        )}
        {route && <RouteLayer key={selectedId} route={route} unit={unit} drawing={!reduced} />}
        {facilities && (
          <g className="facility-points" aria-hidden="true" pointerEvents="none">
            {FACILITY_KINDS.map((kind) => facilities[kind]?.map((point, index) => {
              const [x, y] = map.project(point.lng, point.lat)
              return kind === 'cctv'
                ? <circle key={kind + index} className="facility-cctv" cx={x} cy={y} r={3 * unit} />
                : <rect key={kind + index} className="facility-bell" x={x - 3 * unit} y={y - 3 * unit} width={6 * unit} height={6 * unit} />
            }))}
          </g>
        )}
        {city && <GuLabels gus={map.gus} scale={1 / unit} />}
        {route && <StationLabels route={route} unit={unit} covers={labelCovers} />}
      </svg>

      {dest && destination && (
        <div className="dest" style={dest.style} aria-hidden="true">
          {layout.destLabel && <span className="dest-pill">{destination.name}</span>}
        </div>
      )}

      <DongPins
        pins={pins}
        layout={layout}
        selectedId={selectedId}
        hoveredId={hoveredId}
        onSelect={onSelect}
        onHover={onHover}
        onReveal={setRevealed}
        onZoomAt={(point) => zoomAtPoint(point, STACK_ZOOM)}
      />
      <BuildingPins placed={buildings} selectedId={b.selectedBuildingId ?? null} onSelect={b.onSelectBuilding} />

      {subwayState.status === 'failed' && <p className="map-note map-note-corner">노선도를 불러오지 못했습니다</p>}

      {zoomed && (
        <button
          type="button"
          className="map-reset"
          // 누르면 이 버튼이 사라질 수 있다(서울 단계). 초점을 지도에 남긴다.
          onClick={() => {
            frame.current?.focus()
            onClear()
          }}
        >
          전체 보기
        </button>
      )}
      {/* 끌기·두 손가락 없이 쓰는 확대·축소(WCAG 2.5.7). 이동은 방향키·더블클릭·위치 줄로도 한다. */}
      <div className="map-zoom" role="group" aria-label="확대·축소">
        <button type="button" className="icon-button" aria-label="지도 확대" onClick={() => zoomBy(ZOOM_STEP)}>
          +
        </button>
        <button type="button" className="icon-button" aria-label="지도 축소" onClick={() => zoomBy(1 / ZOOM_STEP)}>
          −
        </button>
      </div>

      {/* 점수 색은 결과가 있을 때만 뜻이 있다. 경로를 그리면 도보·지하철 표시를 더한다(노선별 색 범례는 두지 않는다). */}
      {areas.length > 0 && (
        <div className="legend" role="group" aria-label="지도 범례">
          <FacilityLegend state={b.facilities} isSample={b.isSample} />
          {route && (
            <ul className="legend-route">
              <li>
                <svg className="key-walk" viewBox="0 0 20 4" aria-hidden="true">
                  <path d="M0 2H20" />
                </svg>
                도보
              </li>
              <li>
                <svg className="key-ride" viewBox="0 0 20 4" aria-hidden="true">
                  <path d="M0 2H20" />
                </svg>
                지하철
              </li>
            </ul>
          )}
          {steps.ranges.some(Boolean) && (
            // 이 검색 결과 안의 3단계와 각 단계의 점수 범위(결정 D5: 같은 색이 검색마다 다른 점수대일 수 있다).
            <p className="legend-score">
              <span>점수</span>
              <span className="ramp">
                {steps.ranges.map(
                  (r, i) =>
                    r && (
                      <span key={i} className="ramp-step">
                        <span className={`s${i}`} aria-hidden="true" />
                        {stepLabel(r)}
                      </span>
                    ),
                )}
              </span>
            </p>
          )}
        </div>
      )}
    </div>
  )
}

// 427개 경로는 결과가 바뀔 때만 다시 그린다(hover·확대 때는 그대로).
const DongLayer = memo(function DongLayer({ shapes, scores, steps }: { shapes: DongShape[]; scores: Map<string, number>; steps: ScoreSteps }) {
  return shapes.map((s) => {
    const score = scores.get(s.code)
    return (
      <path
        key={s.code}
        className={score === undefined ? 'dong' : `dong s${scoreStep(score, steps)}`}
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

// 핀은 SVG 밖 HTML 버튼이라 viewBox 변환을 직접 계산한다(meet: 짧은 쪽에 맞추고 가운데 정렬).
// 덮이는 가장자리나 화면 밖이면 null(보이지 않는 탭 정지를 만들지 않는다).
function pinPlacement([lx, ly]: [number, number], [x, y, w, h]: Box, size: { w: number; h: number }, insets: Insets | null) {
  if (!size.w || !size.h || !insets) return { style: { left: `${((lx - x) / w) * 100}%`, top: `${((ly - y) / h) * 100}%` } }
  const scale = Math.min(size.w / w, size.h / h)
  const px = (size.w - w * scale) / 2 + (lx - x) * scale
  const py = (size.h - h * scale) / 2 + (ly - y) * scale
  if (px < insets.left || py < insets.top || px > size.w - insets.right || py > size.h - insets.bottom) return null
  return { x: px, y: py, style: { transform: `translate(${px}px, ${py}px)` } }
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
