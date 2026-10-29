import { describe, expect, it } from 'vitest'
import raw from '../../public/data/subway_osm.geojson?raw'
import { buildSubwayGraph, ridePath, type SubwayCollection } from '../lib/subway'
import { COMMUTES, DONGS } from './fixtures'
import type { CommuteLeg } from './types'

const graph = buildSubwayGraph(JSON.parse(raw) as SubwayCollection)
const bare = (station: string) => station.replace(/역$/, '')
const total = (legs: readonly CommuteLeg[]) => legs.reduce((s, l) => s + l.minutes, 0)

// COMMUTES 순서와 같은 페르소나 목적지 역.
const DESTINATIONS = ['서울대입구', '강남', '광화문']
const routes = COMMUTES.flatMap((table, i) =>
  Object.entries(table).map(([code, legs]) => {
    const dong = DONGS.find((d) => d.adm_cd10 === code)!
    return [`${dong.name}→${DESTINATIONS[i]}`, dong, DESTINATIONS[i], legs] as const
  }),
)

describe('commute fixtures', () => {
  it('sums each route to its commute minutes', () => {
    expect(COMMUTES.map((t) => Object.fromEntries(Object.entries(t).map(([code, legs]) => [code, total(legs)])))).toEqual([
      { 1162059500: 12, 1162057500: 14, 1162058500: 11, 1162069500: 24, 1162064500: 16, 1162073500: 28, 1159053000: 34, 1162077500: 36, 1162063000: 16, 1159062000: 15 },
      { 1168064000: 6, 1165052000: 8, 1168052100: 10, 1165065100: 9, 1159062000: 19, 1162059500: 24, 1162058500: 22, 1162064500: 28, 1171060000: 27, 1174061000: 38, 1165059000: 24, 1174051500: 57 },
      { 1111053000: 8, 1111058000: 18, 1111057000: 20, 1141056500: 12, 1141055500: 19, 1144056500: 15, 1144055500: 13, 1114061500: 18, 1129060000: 30, 1123071000: 30, 1138051000: 26, 1117055500: 30, 1174051500: 60, 1168064000: 38 },
    ])
  })

  it.each(routes)('%s rides at a plausible pace (about 2 min a stop plus a 1–3 min wait)', (_, _dong, _dest, legs) => {
    for (const leg of legs)
      if (leg.mode === 'ride') {
        expect(leg.minutes, `${leg.from_station}→${leg.to_station}`).toBeGreaterThanOrEqual(2 * leg.stops + 1)
        expect(leg.minutes, `${leg.from_station}→${leg.to_station}`).toBeLessThanOrEqual(2.5 * leg.stops + 3)
      }
  })

  it('lists each nearest station on every line id it serves', () => {
    for (const dong of DONGS)
      for (const line of dong.lines) expect(graph.get(line)?.stations.has(bare(dong.station)), `${dong.station} ${line}`).toBe(true)
  })

  it.each(routes)('%s rides real stations end to end', (_, dong, dest, legs) => {
    if (bare(dong.station) === dest) {
      expect(legs).toEqual([{ mode: 'walk', minutes: total(legs) }])
      return
    }
    expect(legs.map((l) => l.mode).join(' ')).toMatch(/^walk ride( transfer ride)*( walk)?$/)
    expect(legs[0]).toEqual({ mode: 'walk', minutes: dong.walk, to_station: bare(dong.station) })
    let at = bare(dong.station)
    for (const leg of legs.slice(1)) {
      if (leg.mode === 'ride') {
        expect(leg.from_station).toBe(at)
        expect(ridePath(graph, leg.line, leg.from_station, leg.to_station)).toHaveLength(leg.stops + 1)
        at = leg.to_station
      } else if (leg.mode === 'transfer') {
        expect(leg.station).toBe(at)
        expect(leg.minutes).toBeGreaterThanOrEqual(3)
        expect(leg.minutes).toBeLessThanOrEqual(5)
      } else {
        expect(leg).toEqual({ mode: 'walk', minutes: leg.minutes, from_station: at })
        expect(leg.minutes).toBeGreaterThanOrEqual(1)
        expect(leg.minutes).toBeLessThanOrEqual(3)
      }
    }
    expect(at).toBe(dest)
  })
})
