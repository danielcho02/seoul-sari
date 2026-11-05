import { useEffect, useRef, useState } from 'react'
import type { DongFeature } from '../lib/geo'
import { NEUTRAL_FILL, SCORE_FILLS, scoreFill } from '../lib/format'
import type { BuildingPin } from '../lib/buildings'
import { kakaoJsKey, loadKakao, type KakaoCustomOverlay, type KakaoPolygon, type KakaoSdk } from '../lib/kakao'
import SeoulMap, { type MapProps } from './SeoulMap'

type Props = MapProps

const SEOUL_CENTER = { lat: 37.5665, lng: 126.978 }
const GEOJSON_URL = `${import.meta.env.BASE_URL}data/adm_dong_20260701.geojson`

type Ring = [number, number][]

// 기본은 우리 SVG 지도. KAKAO_JS_KEY가 있을 때만 카카오 지도를 쓴다(같은 props, hover·단계 확대는 SVG 지도만).
export default function AreaMap(props: Props) {
  const key = kakaoJsKey()
  if (!key) return <SeoulMap {...props} />
  return <KakaoAreaMap {...props} jsKey={key} />
}

function KakaoAreaMap({ areas, selectedId, onSelect, jsKey, buildingPins, selectedBuildingId, onSelectBuilding }: Props & { jsKey: string }) {
  const container = useRef<HTMLDivElement>(null)
  const polygons = useRef(new Map<string, KakaoPolygon[]>())
  const [drawn, setDrawn] = useState<{ sdk: KakaoSdk; map: unknown } | null>(null)
  const current = useRef({ areas, onSelect, onSelectBuilding })
  const [status, setStatus] = useState<'loading' | 'ready' | 'failed'>('loading')

  useEffect(() => {
    current.current = { areas, onSelect, onSelectBuilding }
  })

  useEffect(() => {
    const controller = new AbortController()
    const boundaries = fetch(GEOJSON_URL, { signal: controller.signal }).then((res) => {
      if (!res.ok) throw new Error(`HTTP ${res.status}`)
      return res.json() as Promise<{ features: DongFeature[] }>
    })
    Promise.all([loadKakao(jsKey), boundaries])
      .then(([sdk, geo]) => {
        if (controller.signal.aborted || !container.current) return
        const map = drawDongs(sdk, container.current, geo.features, polygons.current, (cd) => {
          if (current.current.areas.some((a) => a.adm_cd10 === cd)) current.current.onSelect(cd)
        })
        setDrawn({ sdk, map })
        setStatus('ready')
      })
      .catch(() => {
        if (!controller.signal.aborted) setStatus('failed')
      })
    return () => controller.abort()
  }, [jsKey])

  useEffect(() => {
    if (status !== 'ready') return
    const scores = new Map(areas.map((a) => [a.adm_cd10, a.score]))
    for (const [cd, parts] of polygons.current) {
      const score = scores.get(cd)
      const selected = cd === selectedId
      for (const p of parts)
        p.setOptions({
          fillColor: score === undefined ? NEUTRAL_FILL : scoreFill(score),
          fillOpacity: score === undefined ? 0.25 : 0.75,
          strokeColor: selected ? '#1d1b16' : '#8a8273',
          strokeWeight: selected ? 3 : 1,
        })
    }
  }, [areas, selectedId, status])

  useBuildingOverlays(drawn, buildingPins, selectedBuildingId ?? null, (id) => current.current.onSelectBuilding?.(id))

  return (
    <section className="map" aria-label="추천 동 지도">
      <div ref={container} className="map-canvas" />
      {status === 'loading' && <p className="map-note">지도를 불러오는 중…</p>}
      {status === 'failed' && <p className="map-note">지도를 불러오지 못했습니다. 아래 목록은 그대로 쓸 수 있습니다.</p>}
      <ScoreLegend />
    </section>
  )
}

function drawDongs(
  sdk: KakaoSdk,
  el: HTMLElement,
  features: DongFeature[],
  out: Map<string, KakaoPolygon[]>,
  onClick: (admCd10: string) => void,
): unknown {
  const { maps } = sdk
  const map = new maps.Map(el, { center: new maps.LatLng(SEOUL_CENTER.lat, SEOUL_CENTER.lng), level: 9 })
  const toPath = (rings: Ring[]) => rings.map((ring) => ring.map(([lng, lat]) => new maps.LatLng(lat, lng)))
  for (const f of features) {
    const cd = f.properties.adm_cd10
    const shapes = f.geometry.type === 'Polygon' ? [f.geometry.coordinates] : f.geometry.coordinates
    const parts = shapes.map((rings) => {
      const polygon = new maps.Polygon({
        map,
        path: toPath(rings),
        strokeWeight: 1,
        strokeColor: '#8a8273',
        strokeOpacity: 0.8,
        fillColor: NEUTRAL_FILL,
        fillOpacity: 0.25,
      })
      maps.event.addListener(polygon, 'click', () => onClick(cd))
      return polygon
    })
    out.set(cd, parts)
  }
  return map
}

// 건물 핀을 카카오 HTML 오버레이로 찍는다. 내용은 DOM API로 만든 버튼(이름 = "n위 건물명")이고 HTML 문자열은 넣지 않는다.
// 핀 목록이 바뀌면 이전 오버레이를 지운다. 고른 건물은 버튼의 누름 상태로 알린다.
function useBuildingOverlays(drawn: { sdk: KakaoSdk; map: unknown } | null, pins: BuildingPin[] | undefined, selectedId: string | null, onPick: (id: string) => void) {
  const buttons = useRef(new Map<string, HTMLButtonElement>())
  const pick = useRef(onPick)
  useEffect(() => {
    pick.current = onPick
  })
  const pinsKey = JSON.stringify(pins ?? [])
  useEffect(() => {
    if (!drawn) return
    const { maps } = drawn.sdk
    const overlays: KakaoCustomOverlay[] = []
    const made = new Map<string, HTMLButtonElement>()
    for (const pin of JSON.parse(pinsKey) as BuildingPin[]) {
      const button = document.createElement('button')
      button.type = 'button'
      button.className = 'building-pin'
      button.textContent = String(pin.rank)
      button.setAttribute('aria-label', pin.label)
      button.addEventListener('click', () => pick.current(pin.id))
      overlays.push(new maps.CustomOverlay({ map: drawn.map, position: new maps.LatLng(pin.lat, pin.lng), content: button, yAnchor: 1 }))
      made.set(pin.id, button)
    }
    buttons.current = made
    return () => {
      for (const overlay of overlays) overlay.setMap(null)
      buttons.current = new Map()
    }
  }, [drawn, pinsKey])
  useEffect(() => {
    for (const [id, button] of buttons.current) button.setAttribute('aria-pressed', String(id === selectedId))
  }, [drawn, pinsKey, selectedId])
}

function ScoreLegend() {
  return (
    <ul className="legend" aria-label="점수 색 구분">
      {SCORE_FILLS.map((color, i) => (
        <li key={color}>
          <span className="swatch" style={{ background: color }} aria-hidden="true" />
          {i * 20}~{i === 4 ? 100 : i * 20 + 19}점
        </li>
      ))}
      <li>
        <span className="swatch" style={{ background: NEUTRAL_FILL }} aria-hidden="true" />
        추천 밖
      </li>
    </ul>
  )
}
