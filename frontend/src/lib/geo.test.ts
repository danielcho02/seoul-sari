import { describe, expect, it } from 'vitest'
import geoRaw from '../../public/data/adm_dong_20260701.geojson?raw'
import { projectDongs, type DongCollection } from './geo'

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
