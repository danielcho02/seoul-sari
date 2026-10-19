import type { CommuteLeg, LineId } from '../api/types'
import type { ProjectedMap } from './geo'
import type { Box } from './mapFocus'
import { buildSubwayGraph, rideCoords, type SubwayCollection, type SubwayLineFeature } from './subway'

// 지하철 노선·역(OSM 개략도)을 행정동 지도와 같은 투영으로 그린다. 경로는 노선 그래프를 따라간다.

type Point = [number, number]

export interface Subway {
  geo: SubwayCollection
  graph: ReturnType<typeof buildSubwayGraph>
}

const SUBWAY_URL = `${import.meta.env.BASE_URL}data/subway_osm.geojson`
let cached: Promise<Subway> | null = null

// 한 번만 받아 그래프까지 만든다. 실패하면 노선 없이 지도를 쓰고, 다음 호출에서 다시 받는다.
export function loadSubway(): Promise<Subway> {
  cached ??= fetch(SUBWAY_URL)
    .then((res) => {
      if (!res.ok) throw new Error(`HTTP ${res.status}`)
      return res.json() as Promise<SubwayCollection>
    })
    .then((geo) => {
      if (!Array.isArray(geo.features) || !geo.features.some((f) => f.properties?.kind === 'line'))
        throw new Error('노선 파일 형식이 다릅니다.')
      return { geo, graph: buildSubwayGraph(geo) }
    })
    .catch((error: unknown) => {
      cached = null
      throw error
    })
  return cached
}

export interface SubwayLayer {
  lines: { id: LineId; color: string; d: string }[]
  stations: { key: string; name: string; transfer: boolean; at: Point }[]
  // 노선과 역 이름으로 역 점을 찾는다(이름이 같은 다른 노선의 역이 있다).
  stationAt: (line: LineId, name: string) => Point | undefined
  colorOf: (line: LineId) => string
}

const pathD = (points: Point[]) => `M${points.map(([x, y]) => `${x} ${y}`).join('L')}`
const isLine = (f: SubwayCollection['features'][number]): f is SubwayLineFeature => f.properties.kind === 'line'

export function projectSubway(geo: SubwayCollection, map: ProjectedMap): SubwayLayer {
  const lines: SubwayLayer['lines'] = []
  const stations: SubwayLayer['stations'] = []
  const byLine = new Map<string, Point>()
  for (const f of geo.features) {
    if (isLine(f)) {
      // 두 점짜리 구간들을 한 경로로 그린다(겹친 선로도 한 번만 칠해진다).
      const d = f.geometry.coordinates.map((seg) => pathD(seg.map(([lng, lat]) => map.project(lng, lat)))).join('')
      lines.push({ id: f.properties.line, color: f.properties.color, d })
    } else {
      const p = f.properties
      const [lng, lat] = f.geometry.coordinates
      const at = map.project(lng, lat)
      // 이름·노선이 같은 역 점이 두 개인 곳이 있어(삼양 우이신설선) 순서를 붙인다.
      stations.push({ key: `${p.name}|${p.lines.join(',')}|${stations.length}`, name: p.name, transfer: p.transfer, at })
      for (const line of p.lines) byLine.set(`${line}|${p.name}`, at)
    }
  }
  const colors = new Map(lines.map((l) => [l.id, l.color]))
  return {
    lines,
    stations,
    // 모르는 노선이면 이름만으로 찾는다(그래프 밖 노선은 두 역을 곧게 잇는다).
    stationAt: (line, name) => byLine.get(`${line}|${name}`) ?? stations.find((s) => s.name === name)?.at,
    colorOf: (line) => colors.get(line) ?? '#6b7280',
  }
}

export interface RouteDrawing {
  walks: string[]
  rides: { line: LineId; color: string; d: string; badgeAt: Point }[]
  transfers: Point[]
  // 승차·환승·하차 역(경로 순서, 이름 중복 없음).
  labels: { name: string; at: Point }[]
  origin: Point
  box: Box
}

// 길이로 잰 가운데 점(노선 배지 자리).
function midpoint(points: Point[]): Point {
  const lengths = points.slice(1).map((p, i) => Math.hypot(p[0] - points[i][0], p[1] - points[i][1]))
  let rest = lengths.reduce((s, l) => s + l, 0) / 2
  for (let i = 0; i < lengths.length; i++) {
    if (rest <= lengths[i] && lengths[i] > 0) {
      const t = rest / lengths[i]
      return [points[i][0] + (points[i + 1][0] - points[i][0]) * t, points[i][1] + (points[i + 1][1] - points[i][1]) * t]
    }
    rest -= lengths[i]
  }
  return points[0]
}

// 경로 구간(legs)을 그릴 선으로 바꾼다. 출발점은 동의 대표점, 끝은 목적지(모르면 마지막 역까지).
// 노선 그래프에서 찾지 못한 탑승 구간은 두 역을 곧게 잇는다.
export function drawRoute(
  subway: Subway,
  layer: SubwayLayer,
  map: ProjectedMap,
  legs: CommuteLeg[],
  origin: Point,
  destination: Point | null,
): RouteDrawing {
  const rides: { line: LineId; color: string; points: Point[] }[] = []
  const transfers: Point[] = []
  const labels: RouteDrawing['labels'] = []
  const label = (name: string, at: Point) => {
    if (!labels.some((l) => l.name === name)) labels.push({ name, at })
  }

  let lastLine: LineId | null = null
  for (const leg of legs) {
    if (leg.mode === 'ride') {
      const from = layer.stationAt(leg.line, leg.from_station)
      const to = layer.stationAt(leg.line, leg.to_station)
      const coords = rideCoords(subway.graph, leg.line, leg.from_station, leg.to_station)
      const points = coords ? coords.map(([lng, lat]) => map.project(lng, lat)) : from && to ? [from, to] : []
      lastLine = leg.line
      if (points.length < 2) continue
      rides.push({ line: leg.line, color: layer.colorOf(leg.line), points })
      label(leg.from_station, from ?? points[0])
      label(leg.to_station, to ?? points[points.length - 1])
    } else if (leg.mode === 'transfer') {
      const at = lastLine ? layer.stationAt(lastLine, leg.station) : undefined
      if (at) transfers.push(at)
    }
  }

  const first = rides[0]?.points[0]
  const last = rides.at(-1)?.points.at(-1)
  const walks = legs.flatMap((leg) => {
    if (leg.mode !== 'walk') return []
    const start = leg.from_station ? last : origin
    const end = leg.to_station ? first : destination
    return start && end ? [pathD([start, end])] : []
  })

  const all = [origin, ...(destination ? [destination] : []), ...rides.flatMap((r) => r.points), ...transfers]
  const xs = all.map((p) => p[0])
  const ys = all.map((p) => p[1])
  const x0 = Math.min(...xs)
  const y0 = Math.min(...ys)
  return {
    walks,
    rides: rides.map((r) => ({ line: r.line, color: r.color, d: pathD(r.points), badgeAt: midpoint(r.points) })),
    transfers,
    labels,
    origin,
    box: [x0, y0, Math.max(...xs) - x0, Math.max(...ys) - y0],
  }
}
