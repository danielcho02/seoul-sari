import type { LineId } from '../api/types'

// public/data/subway_osm.geojson(OSM)을 노선별 역 그래프로 바꿔 탑승 구간의 역 목록과 선로 좌표를 낸다.
// 선 피처는 2점 구간만 있고 끝점은 역 점이 아니라 정차 위치(역 점에서 1~350m)다. 대개 선로마다 한 번씩 두 번 나온다.

export type LngLat = [number, number]

export interface SubwayLineFeature {
  properties: { kind: 'line'; line: LineId; name: string; color: string }
  geometry: { type: 'MultiLineString'; coordinates: LngLat[][] }
}
export interface SubwayStationFeature {
  properties: { kind: 'station'; name: string; lines: LineId[]; transfer: boolean }
  geometry: { type: 'Point'; coordinates: LngLat }
}
export interface SubwayCollection {
  attribution: string
  features: (SubwayLineFeature | SubwayStationFeature)[]
}

export interface SubwayLine {
  stations: Map<string, LngLat>
  adjacency: Map<string, Set<string>>
  // `${a}→${b}` → a에서 b 쪽으로 돌려 둔 선로 구간들(선로가 둘이면 둘).
  tracks: Map<string, LngLat[][]>
}
export type SubwayGraph = Map<LineId, SubwayLine>

const SNAP_M = 500
const M_PER_DEG = 111_320
const COS_LAT = Math.cos((37.55 * Math.PI) / 180)

// 서울 범위 등장방형 근사 거리(m).
export const metres = ([x1, y1]: LngLat, [x2, y2]: LngLat) => Math.hypot((x2 - x1) * COS_LAT, y2 - y1) * M_PER_DEG

const trackKey = (a: string, b: string) => `${a}→${b}`

function nearestStation(stations: Map<string, LngLat>, p: LngLat): string | null {
  let best: string | null = null
  let bestM = SNAP_M
  for (const [name, at] of stations) {
    const m = metres(p, at)
    if (m <= bestM) [best, bestM] = [name, m]
  }
  return best
}

export function buildSubwayGraph(geo: SubwayCollection): SubwayGraph {
  const stationFs = geo.features.filter((f): f is SubwayStationFeature => f.properties.kind === 'station')
  const graph: SubwayGraph = new Map()
  for (const f of geo.features.filter((f): f is SubwayLineFeature => f.properties.kind === 'line')) {
    const { line } = f.properties
    const stations = new Map(
      stationFs.filter((s) => s.properties.lines.includes(line)).map((s) => [s.properties.name, s.geometry.coordinates]),
    )
    const adjacency = new Map<string, Set<string>>()
    const tracks = new Map<string, LngLat[][]>()
    const link = (a: string, b: string, seg: LngLat[]) => {
      if (!adjacency.has(a)) adjacency.set(a, new Set())
      adjacency.get(a)!.add(b)
      tracks.set(trackKey(a, b), [...(tracks.get(trackKey(a, b)) ?? []), seg])
    }
    for (const seg of f.geometry.coordinates) {
      const a = nearestStation(stations, seg[0])
      const b = nearestStation(stations, seg.at(-1)!)
      // 서울 밖(역 목록 없음)으로 나가는 구간과 한 역 안에서 끝나는 구간은 버린다.
      if (!a || !b || a === b) continue
      link(a, b, seg)
      link(b, a, [...seg].reverse())
    }
    graph.set(line, { stations, adjacency, tracks })
  }
  return graph
}

// 정거장 수가 가장 적은 길(BFS). 양 끝 역을 포함하고 정거장 수는 length - 1.
export function ridePath(graph: SubwayGraph, line: LineId, from: string, to: string): string[] | null {
  const l = graph.get(line)
  if (!l?.stations.has(from) || !l.stations.has(to)) return null
  const prev = new Map<string, string | null>([[from, null]])
  const queue = [from]
  for (let i = 0; i < queue.length && !prev.has(to); i++)
    for (const next of l.adjacency.get(queue[i]) ?? [])
      if (!prev.has(next)) {
        prev.set(next, queue[i])
        queue.push(next)
      }
  if (!prev.has(to)) return null
  const path = [to]
  for (let s = prev.get(to); s; s = prev.get(s)) path.unshift(s)
  return path
}

// 탑승 구간을 선로를 따라 그릴 좌표. 선로가 둘인 구간은 앞 구간 끝(처음엔 출발역)에 가까운 쪽을 고른다.
export function rideCoords(graph: SubwayGraph, line: LineId, from: string, to: string): LngLat[] | null {
  const path = ridePath(graph, line, from, to)
  if (!path) return null
  const l = graph.get(line)!
  const coords: LngLat[] = []
  for (let i = 1; i < path.length; i++) {
    const end = coords.at(-1) ?? l.stations.get(from)!
    const options = l.tracks.get(trackKey(path[i - 1], path[i]))!
    coords.push(...options.reduce((a, b) => (metres(b[0], end) < metres(a[0], end) ? b : a)))
  }
  return coords
}
