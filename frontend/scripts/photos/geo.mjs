// 동 경계(GeoJSON Polygon·MultiPolygon, [경도, 위도]) 판정.

// 짝수-홀수 규칙. 구멍(안쪽 고리)도 같은 규칙으로 빠진다.
function inRing([x, y], ring) {
  let isIn = false
  for (let i = 0, j = ring.length - 1; i < ring.length; j = i++) {
    const [xi, yi] = ring[i]
    const [xj, yj] = ring[j]
    if (yi > y !== yj > y && x < ((xj - xi) * (y - yi)) / (yj - yi) + xi) isIn = !isIn
  }
  return isIn
}

const polygons = (g) => (g.type === 'Polygon' ? [g.coordinates] : g.coordinates)

export const inside = (point, geometry) =>
  polygons(geometry).some((rings) => rings.reduce((acc, ring) => (inRing(point, ring) ? !acc : acc), false))

function bbox(geometry) {
  let [x0, y0, x1, y1] = [Infinity, Infinity, -Infinity, -Infinity]
  for (const rings of polygons(geometry))
    for (const [x, y] of rings[0]) {
      x0 = Math.min(x0, x)
      y0 = Math.min(y0, y)
      x1 = Math.max(x1, x)
      y1 = Math.max(y1, y)
    }
  return [x0, y0, x1, y1]
}

const EARTH_M = 6_371_000
const RAD = Math.PI / 180
const metres = (lat1, lng1, lat2, lng2) => {
  const a = Math.sin(((lat2 - lat1) * RAD) / 2) ** 2 + Math.cos(lat1 * RAD) * Math.cos(lat2 * RAD) * Math.sin(((lng2 - lng1) * RAD) / 2) ** 2
  return 2 * EARTH_M * Math.asin(Math.sqrt(a))
}

// Commons 좌표 검색은 원만 받는다(최대 10km). 경계 상자를 덮는 원을 묻고, 결과는 inside로 다시 거른다.
const MAX_RADIUS_M = 10_000
const MARGIN_M = 50
export function circleFor(geometry) {
  const [x0, y0, x1, y1] = bbox(geometry)
  return {
    lat: (y0 + y1) / 2,
    lng: (x0 + x1) / 2,
    radius: Math.min(MAX_RADIUS_M, Math.ceil(metres(y0, x0, y1, x1) / 2) + MARGIN_M),
  }
}
