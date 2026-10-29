// 행정동 경계 GeoJSON을 SVG 경로로 바꾼다. 카카오 키가 없을 때의 기본 지도와 카드 실루엣이 같이 쓴다.
// 서울 범위에서는 등장방형 투영에 cos(37.55°)만 곱해도 모양이 충분히 맞는다.

type Ring = [number, number][]
export interface DongFeature {
  properties: { adm_cd10: string; name: string }
  geometry: { type: 'Polygon'; coordinates: Ring[] } | { type: 'MultiPolygon'; coordinates: Ring[][] }
}
export interface DongCollection {
  features: DongFeature[]
}

export interface DongShape {
  code: string
  name: string
  d: string
  // 핀을 놓을 점(가장 큰 고리의 무게중심)과 실루엣용 경계 상자 [x, y, w, h].
  label: [number, number]
  box: [number, number, number, number]
}

export interface ProjectedMap {
  width: number
  height: number
  shapes: DongShape[]
  byCode: Map<string, DongShape>
  // 위경도 → 지도 좌표(역 같은 점을 놓을 때).
  project: (lng: number, lat: number) => [number, number]
  // 구 경계. 파일을 못 받으면 빈 배열(동 지도는 그대로 쓴다).
  gus: GuShape[]
}

const WIDTH = 1000
const COS_LAT = Math.cos((37.55 * Math.PI) / 180)
const round = (n: number) => Math.round(n * 10) / 10

function ringArea(ring: Ring): number {
  let a = 0
  for (let i = 0; i < ring.length - 1; i++) a += ring[i][0] * ring[i + 1][1] - ring[i + 1][0] * ring[i][1]
  return a / 2
}

// shortcut: 오목한 동은 무게중심이 경계 밖에 놓일 수 있다. 핀이 어긋나 보이면 polylabel 방식으로 바꾼다.
function centroid(ring: Ring): [number, number] {
  const a = ringArea(ring)
  if (a === 0) return ring[0]
  let cx = 0
  let cy = 0
  for (let i = 0; i < ring.length - 1; i++) {
    const f = ring[i][0] * ring[i + 1][1] - ring[i + 1][0] * ring[i][1]
    cx += (ring[i][0] + ring[i + 1][0]) * f
    cy += (ring[i][1] + ring[i + 1][1]) * f
  }
  return [cx / (6 * a), cy / (6 * a)]
}

export function projectDongs(geo: DongCollection): ProjectedMap {
  const polygons = geo.features.map((f) =>
    f.geometry.type === 'Polygon' ? [f.geometry.coordinates] : f.geometry.coordinates,
  )
  let minX = Infinity
  let maxX = -Infinity
  let minY = Infinity
  let maxY = -Infinity
  for (const parts of polygons)
    for (const rings of parts)
      for (const [lng, lat] of rings[0]) {
        minX = Math.min(minX, lng * COS_LAT)
        maxX = Math.max(maxX, lng * COS_LAT)
        minY = Math.min(minY, lat)
        maxY = Math.max(maxY, lat)
      }
  const k = WIDTH / (maxX - minX)
  const project = ([lng, lat]: [number, number]): [number, number] => [
    round((lng * COS_LAT - minX) * k),
    round((maxY - lat) * k),
  ]

  const shapes = geo.features.map((f, i): DongShape => {
    const projected = polygons[i].map((rings) => rings.map((ring) => ring.map(project)))
    const outer = projected.flatMap((rings) => rings.slice(0, 1))
    const xs = outer.flat().map((p) => p[0])
    const ys = outer.flat().map((p) => p[1])
    const largest = outer.reduce((a, b) => (Math.abs(ringArea(b)) > Math.abs(ringArea(a)) ? b : a))
    const [lx, ly] = centroid(largest)
    const d = projected
      .flat()
      .map((ring) => `M${ring.map(([x, y]) => `${x} ${y}`).join('L')}Z`)
      .join('')
    const x0 = Math.min(...xs)
    const y0 = Math.min(...ys)
    return {
      code: f.properties.adm_cd10,
      name: f.properties.name,
      d,
      label: [round(lx), round(ly)],
      box: [x0, y0, round(Math.max(...xs) - x0), round(Math.max(...ys) - y0)],
    }
  })

  return {
    width: WIDTH,
    height: Math.ceil((maxY - minY) * k),
    shapes,
    byCode: new Map(shapes.map((s) => [s.code, s])),
    project: (lng, lat) => project([lng, lat]),
    gus: [],
  }
}

// 구 경계(행정동 합집합, public/data/gu_20260701.geojson). 동과 같은 투영으로 그린다.
export interface GuCollection {
  features: { properties: { sgg_cd5?: string; name: string }; geometry: DongFeature['geometry'] }[]
}
export interface GuShape {
  code: string
  name: string
  d: string
  label: [number, number]
}

export function projectGu(geo: GuCollection, map: ProjectedMap): GuShape[] {
  return geo.features.flatMap((f): GuShape[] => {
    if (!f.properties.sgg_cd5) return []
    const parts = f.geometry.type === 'Polygon' ? [f.geometry.coordinates] : f.geometry.coordinates
    const rings = parts.flat().map((ring) => ring.map(([lng, lat]) => map.project(lng, lat)))
    const outer = parts.map((p) => p[0].map(([lng, lat]) => map.project(lng, lat)))
    const largest = outer.reduce((a, b) => (Math.abs(ringArea(b)) > Math.abs(ringArea(a)) ? b : a))
    const [lx, ly] = centroid(largest)
    return [
      {
        code: f.properties.sgg_cd5,
        name: f.properties.name,
        d: rings.map((r) => `M${r.map(([x, y]) => `${x} ${y}`).join('L')}Z`).join(''),
        label: [round(lx), round(ly)],
      },
    ]
  })
}

export interface LabelBox {
  id: string
  x: number
  y: number
  w: number
  h: number
}

// 앞에서부터 자리를 차지하고, 이미 놓인 상자와 겹치는 뒤 상자는 뺀다(구 이름·지도 핀 공통).
export function placeLabels(boxes: LabelBox[]): Set<string> {
  const kept: LabelBox[] = []
  for (const b of boxes) {
    const hit = kept.some((k) => b.x < k.x + k.w && k.x < b.x + b.w && b.y < k.y + k.h && k.y < b.y + b.h)
    if (!hit) kept.push(b)
  }
  return new Set(kept.map((k) => k.id))
}

const GEOJSON_URL = `${import.meta.env.BASE_URL}data/adm_dong_20260701.geojson`
const GU_URL = `${import.meta.env.BASE_URL}data/gu_20260701.geojson`
let cached: Promise<ProjectedMap> | null = null

// 경계는 한 번만 받아 투영하고 지도·카드가 같이 쓴다. 실패하면 다음 호출에서 다시 받는다.
export function loadDongMap(): Promise<ProjectedMap> {
  cached ??= fetch(GEOJSON_URL)
    .then((res) => {
      if (!res.ok) throw new Error(`HTTP ${res.status}`)
      return res.json() as Promise<DongCollection>
    })
    .then(async (geo) => {
      if (!Array.isArray(geo.features)) throw new Error('경계 파일 형식이 다릅니다.')
      const map = projectDongs(geo)
      const gu = await fetch(GU_URL)
        .then((res) => (res.ok ? (res.json() as Promise<GuCollection>) : null))
        .catch(() => null)
      return { ...map, gus: Array.isArray(gu?.features) ? projectGu(gu, map) : [] }
    })
    .catch((error: unknown) => {
      cached = null
      throw error
    })
  return cached
}
