import { useEffect, useRef, useState } from 'react'
import type { DongFeature } from '../lib/geo'
import { NEUTRAL_FILL, SCORE_FILLS, scoreFill, scoreSteps, stepLabel, type ScoreSteps } from '../lib/format'
import { useBuildingOverlays, type DrawnMap } from '../hooks/useBuildingOverlays'
import { kakaoJsKey, loadKakao, type KakaoMap, type KakaoPolygon, type KakaoSdk } from '../lib/kakao'
import SeoulMap, { type MapProps } from './SeoulMap'
import { FACILITY_KINDS } from '../lib/safety'
import FacilityLegend from './FacilityLegend'

type Props = MapProps

const SEOUL_CENTER = { lat: 37.5665, lng: 126.978 }
const GEOJSON_URL = `${import.meta.env.BASE_URL}data/adm_dong_20260701.geojson`

type Ring = [number, number][]

// 결과 지도는 기본으로 우리 SVG 지도를 사용한다.
// 카카오 키는 장소 검색·건물 지오코딩에 독립적으로 사용한다.
// VITE_MAP_PROVIDER=kakao를 명시하고 카카오 키가 있을 때만 카카오 결과 지도를 사용한다.
export default function AreaMap(props: Props) {
  const key = kakaoJsKey()
  const provider = import.meta.env.VITE_MAP_PROVIDER

  if (provider !== 'kakao' || !key) return <SeoulMap {...props} />

  return <KakaoAreaMap {...props} jsKey={key} />
}

function KakaoAreaMap({ areas, selectedId, onSelect, jsKey, buildingPins, selectedBuildingId, onSelectBuilding, facilities, isSample }: Props & { jsKey: string }) {
  const container = useRef<HTMLDivElement>(null)
  const polygons = useRef(new Map<string, KakaoPolygon[]>())
  const [drawn, setDrawn] = useState<DrawnMap | null>(null)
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
    if (status === 'ready') paintDongs(polygons.current, areas, selectedId)
  }, [areas, selectedId, status])

  useBuildingOverlays(drawn, buildingPins, selectedBuildingId ?? null, (id) => current.current.onSelectBuilding?.(id))
  const points = facilities?.status === 'ready' ? facilities.data : null
  useEffect(() => {
    if (!drawn || !points) return
    const { maps } = drawn.sdk
    const overlays = FACILITY_KINDS.flatMap((kind) => (points[kind] ?? []).map(({ lat, lng }) => {
      const mark = document.createElement('span')
      mark.className = `facility-mark facility-${kind}`
      mark.setAttribute('aria-hidden', 'true')
      return new maps.CustomOverlay({ map: drawn.map, position: new maps.LatLng(lat, lng), content: mark, clickable: false })
    }))
    return () => overlays.forEach((overlay) => overlay.setMap(null))
  }, [drawn, points])

  return (
    <section className="map" aria-label="추천 동 지도">
      <div ref={container} className="map-canvas" />
      {status === 'loading' && <p className="map-note">지도를 불러오는 중…</p>}
      {status === 'failed' && <p className="map-note">지도를 불러오지 못했습니다. 아래 목록은 그대로 쓸 수 있습니다.</p>}
      <div className="legend">
        <FacilityLegend state={facilities} isSample={isSample} />
        <ScoreLegend steps={scoreSteps(areas.map((a) => a.score))} />
      </div>
    </section>
  )
}

// 추천 동은 점수 색, 고른 동은 굵은 테두리로 칠한다.
function paintDongs(polygons: Map<string, KakaoPolygon[]>, areas: Props['areas'], selectedId: string | null) {
  const scores = new Map(areas.map((a) => [a.adm_cd10, a.score]))
  const steps = scoreSteps(areas.map((a) => a.score))
  for (const [cd, parts] of polygons) {
    const score = scores.get(cd)
    const selected = cd === selectedId
    for (const p of parts)
      p.setOptions({
        fillColor: score === undefined ? NEUTRAL_FILL : scoreFill(score, steps),
        fillOpacity: score === undefined ? 0.25 : 0.75,
        strokeColor: selected ? '#1d1b16' : '#8a8273',
        strokeWeight: selected ? 3 : 1,
      })
  }
}

function drawDongs(
  sdk: KakaoSdk,
  el: HTMLElement,
  features: DongFeature[],
  out: Map<string, KakaoPolygon[]>,
  onClick: (admCd10: string) => void,
): KakaoMap {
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

// 이 검색 결과 안의 3단계와 각 단계의 점수 범위(SVG 지도 범례와 같은 단계, 결정 D5).
function ScoreLegend({ steps }: { steps: ScoreSteps }) {
  return (
    <ul className="legend-route kakao-scores" aria-label="점수 색 구분">
      {steps.ranges.map(
        (r, i) =>
          r && (
            <li key={SCORE_FILLS[i]}>
              <span className="swatch" style={{ background: SCORE_FILLS[i] }} aria-hidden="true" />
              {stepLabel(r)}점
            </li>
          ),
      )}
      <li>
        <span className="swatch" style={{ background: NEUTRAL_FILL }} aria-hidden="true" />
        추천 밖
      </li>
    </ul>
  )
}
