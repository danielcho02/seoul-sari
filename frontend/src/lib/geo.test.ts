import { describe, expect, it } from 'vitest'
import geoRaw from '../../public/data/adm_dong_20260701.geojson?raw'
import guRaw from '../../public/data/gu_20260701.geojson?raw'
import { placeLabels, projectDongs, projectGu, type DongCollection, type GuCollection } from './geo'

const geo = JSON.parse(geoRaw) as DongCollection

describe('projectDongs', () => {
  const map = projectDongs(geo)

  it('projects all 427 dongs into one SVG path each', () => {
    expect(map.shapes).toHaveLength(427)
    for (const s of map.shapes) expect(s.d).toMatch(/^M[\d.]+ [\d.]+L/)
    expect(new Set(map.shapes.map((s) => s.code)).size).toBe(427)
  })

  it('keeps width/height in the cos(37.55°) ratio of Seoul and places labels inside the frame', () => {
    expect(map.width).toBe(1000)
    // 서울은 동서 약 37km, 남북 약 30km라 가로가 더 길다.
    expect(map.height).toBeGreaterThan(700)
    expect(map.height).toBeLessThan(900)
    for (const s of map.shapes) {
      expect(s.label[0]).toBeGreaterThanOrEqual(0)
      expect(s.label[0]).toBeLessThanOrEqual(map.width)
      expect(s.label[1]).toBeGreaterThanOrEqual(0)
      expect(s.label[1]).toBeLessThanOrEqual(map.height)
    }
  })

  it('gives each dong a bounding box for its silhouette', () => {
    const cheongnyong = map.byCode.get('1162059500')!
    const [x, y, w, h] = cheongnyong.box
    expect(w).toBeGreaterThan(0)
    expect(h).toBeGreaterThan(0)
    expect(cheongnyong.label[0]).toBeGreaterThan(x)
    expect(cheongnyong.label[0]).toBeLessThan(x + w)
    expect(cheongnyong.label[1]).toBeGreaterThan(y)
    expect(cheongnyong.label[1]).toBeLessThan(y + h)
  })

  it('draws every part of a MultiPolygon', () => {
    const multi: DongCollection = {
      features: [
        {
          properties: { adm_cd10: '1', name: 'a' },
          geometry: {
            type: 'MultiPolygon',
            coordinates: [
              [[[127, 37.5], [127.01, 37.5], [127.01, 37.51], [127, 37.5]]],
              [[[127.02, 37.5], [127.03, 37.5], [127.03, 37.52], [127.02, 37.5]]],
            ],
          },
        },
      ],
    }
    expect(projectDongs(multi).shapes[0].d.match(/M/g)).toHaveLength(2)
  })
})

describe('projectGu', () => {
  const dongs = projectDongs(geo)
  const gus = projectGu(JSON.parse(guRaw) as GuCollection, dongs)

  it('draws 25 gu outlines in the same projection as the dongs', () => {
    expect(gus).toHaveLength(25)
    const gwanak = gus.find((g) => g.code === '11620')!
    expect(gwanak.name).toBe('관악구')
    expect(gwanak.d).toMatch(/^M/)
    // 구 이름 자리는 그 구에 속한 동들의 범위 안에 있다.
    const xs = dongs.shapes.filter((s) => s.code.startsWith('11620')).flatMap((s) => [s.box[0], s.box[0] + s.box[2]])
    expect(gwanak.label[0]).toBeGreaterThan(Math.min(...xs))
    expect(gwanak.label[0]).toBeLessThan(Math.max(...xs))
  })

  it('ignores features without a gu code', () => {
    const bad = { features: [{ properties: { name: 'x' }, geometry: geo.features[0].geometry }] } as unknown as GuCollection
    expect(projectGu(bad, dongs)).toEqual([])
  })
})

describe('placeLabels', () => {
  it('keeps earlier boxes and drops later ones that overlap a kept box', () => {
    const kept = placeLabels([
      { id: 'a', x: 0, y: 0, w: 10, h: 4 },
      { id: 'b', x: 5, y: 1, w: 10, h: 4 },
      { id: 'c', x: 30, y: 0, w: 10, h: 4 },
    ])
    expect([...kept]).toEqual(['a', 'c'])
  })
})
