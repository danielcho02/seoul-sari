import { describe, expect, it } from 'vitest'
import raw from '../../public/data/subway_osm.geojson?raw'
import type { LineId } from '../api/types'
import { buildSubwayGraph, metres, rideCoords, ridePath, type SubwayCollection } from './subway'

const geo = JSON.parse(raw) as SubwayCollection
const graph = buildSubwayGraph(geo)
const stops = (line: LineId, from: string, to: string) => ridePath(graph, line, from, to)!.length - 1

describe('ridePath', () => {
  it('rides one stop between neighbours', () => {
    expect(ridePath(graph, '2', '낙성대', '서울대입구')).toEqual(['낙성대', '서울대입구'])
  })

  it('takes the short side of the 2호선 loop', () => {
    expect(ridePath(graph, '2', '사당', '강남')).toEqual(['사당', '방배', '서초', '교대', '강남'])
  })

  it('goes the other way round the loop when that side is shorter', () => {
    // 아현→을지로입구는 충정로·시청 쪽이 짧다. 반대쪽은 강남을 거쳐 센다(두 구간 모두 그쪽이 짧은 길).
    const short = stops('2', '아현', '을지로입구')
    const long = stops('2', '아현', '강남') + stops('2', '강남', '을지로입구')
    expect(ridePath(graph, '2', '아현', '을지로입구')).toEqual(['아현', '충정로', '시청', '을지로입구'])
    expect(short + long).toBe(43) // 2호선 순환 구간 역 수(지선 8역 제외)
    expect(short).toBeLessThan(long)
  })

  it('follows the 2호선 branches', () => {
    expect(ridePath(graph, '2', '신도림', '까치산')).toEqual(['신도림', '도림천', '양천구청', '신정네거리', '까치산'])
    expect(ridePath(graph, '2', '용답', '건대입구')).toEqual(['용답', '성수', '건대입구'])
  })

  it('works on 신림선 and 신분당선', () => {
    expect(ridePath(graph, '신림', '관악산', '신림')).toEqual(['관악산', '서울대벤처타운', '서원', '신림'])
    expect(ridePath(graph, '신분당', '양재', '신사')).toEqual(['양재', '강남', '신논현', '논현', '신사'])
  })

  it('returns null for an unknown line or station, or a station on another line', () => {
    expect(ridePath(graph, '10' as LineId, '강남', '역삼')).toBeNull()
    expect(ridePath(graph, '2', '없는역', '강남')).toBeNull()
    expect(ridePath(graph, '2', '강남', '광화문')).toBeNull()
    expect(rideCoords(graph, '2', '강남', '광화문')).toBeNull()
  })
})

describe('rideCoords', () => {
  const station = (line: LineId, name: string) => graph.get(line)!.stations.get(name)!

  it.each([
    ['2', '사당', '강남'],
    ['2', '아현', '을지로입구'],
    ['2', '신도림', '까치산'],
    ['신림', '관악산', '신림'],
    ['5', '강일', '광화문'],
  ] as const)('draws %s호선 %s→%s along the track', (line, from, to) => {
    const coords = rideCoords(graph, line, from, to)!
    expect(metres(coords[0], station(line, from))).toBeLessThan(400)
    expect(metres(coords.at(-1)!, station(line, to))).toBeLessThan(400)
    expect(coords.length).toBeGreaterThanOrEqual(2 * stops(line, from, to))
    // 선로가 둘이어도 앞 구간 끝에 가까운 쪽을 이어 그려 지그재그가 없다.
    for (let i = 2; i < coords.length; i += 2) expect(metres(coords[i - 1], coords[i])).toBeLessThan(100)
  })
})
