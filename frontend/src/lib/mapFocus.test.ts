import { describe, expect, it } from 'vitest'
import geoRaw from '../../public/data/adm_dong_20260701.geojson?raw'
import { projectDongs, type DongCollection } from './geo'
import { focusBox, focusCodes, focusOf } from './mapFocus'

const map = projectDongs(JSON.parse(geoRaw) as DongCollection)
const ratio = (b: number[]) => b[2] / b[3]
const contains = (outer: number[], inner: number[]) =>
  outer[0] <= inner[0] && outer[1] <= inner[1] && outer[0] + outer[2] >= inner[0] + inner[2] && outer[1] + outer[3] >= inner[1] + inner[3]

describe('focusBox', () => {
  it('shows the whole city for 서울', () => {
    expect(focusBox(map, { level: 'seoul' })).toEqual([0, 0, map.width, map.height])
  })

  it('fits the union of a gu’s dongs (sgg = first 5 digits) with the map aspect ratio', () => {
    const gwanak = map.shapes.filter((s) => s.code.startsWith('11620'))
    expect(gwanak).toHaveLength(21)
    const box = focusBox(map, { level: 'gu', sgg: '11620' })
    for (const s of gwanak) expect(contains(box, s.box)).toBe(true)
    expect(ratio(box)).toBeCloseTo(map.width / map.height, 5)
    expect(box[2]).toBeLessThan(map.width / 2)
  })

  it('zooms closer for a dong than for its gu, and closest for a station', () => {
    const gu = focusBox(map, { level: 'gu', sgg: '11620' })
    const dong = focusBox(map, { level: 'dong', code: '1162058500' })
    const station = focusBox(map, { level: 'station', lat: 37.4769, lng: 126.9637 })
    expect(contains(dong, map.byCode.get('1162058500')!.box)).toBe(true)
    expect(dong[2]).toBeLessThan(gu[2])
    expect(station[2]).toBeLessThan(dong[2])
    const [sx, sy] = map.project(126.9637, 37.4769)
    expect(station[0] + station[2] / 2).toBeCloseTo(sx, 0)
    expect(station[1] + station[3] / 2).toBeCloseTo(sy, 0)
  })

  it('fits all result dongs for the results view, and the whole city when none are known', () => {
    const codes = ['1162058500', '1162059500', '1162077500']
    const box = focusBox(map, { level: 'areas', codes })
    for (const c of codes) expect(contains(box, map.byCode.get(c)!.box)).toBe(true)
    expect(box[2]).toBeLessThan(map.width)
    expect(focusBox(map, { level: 'areas', codes: ['nope'] })).toEqual([0, 0, map.width, map.height])
  })

  it('falls back to the whole city for an unknown dong', () => {
    expect(focusBox(map, { level: 'dong', code: 'nope' })).toEqual([0, 0, map.width, map.height])
  })
})

describe('focusCodes', () => {
  it('lists the dongs that stay bright for each level', () => {
    expect(focusCodes(map, { level: 'seoul' })).toEqual([])
    expect(focusCodes(map, { level: 'gu', sgg: '11620' })).toHaveLength(21)
    expect(focusCodes(map, { level: 'dong', code: '1162058500' })).toEqual(['1162058500'])
  })
})

describe('focusOf', () => {
  it('builds the four levels for an area', () => {
    const area = { adm_cd10: '1162058500', nearest_station: { name: '낙성대역' } }
    expect(focusOf(area, 'seoul')).toEqual({ level: 'seoul' })
    expect(focusOf(area, 'gu')).toEqual({ level: 'gu', sgg: '11620' })
    expect(focusOf(area, 'dong')).toEqual({ level: 'dong', code: '1162058500' })
    expect(focusOf(area, 'station')).toEqual({ level: 'station', lat: 37.4769, lng: 126.9637 })
    expect(focusOf({ ...area, nearest_station: { name: '없는역' } }, 'station')).toEqual({ level: 'dong', code: '1162058500' })
  })
})
