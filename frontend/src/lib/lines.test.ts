import { describe, expect, it } from 'vitest'
import raw from '../../public/data/subway_osm.geojson?raw'
import { LINE_IDS } from '../api/types'
import { badgeInk, LINE_STYLES } from './lines'

interface LineFeature {
  properties: { kind: string; line: string; name: string; color: string }
}
const LINES = (JSON.parse(raw) as { features: LineFeature[] }).features
  .map((f) => f.properties)
  .filter((p) => p.kind === 'line')

describe('LINE_STYLES', () => {
  it('has a style for every line id, with the geojson’s official name and color', () => {
    for (const id of LINE_IDS) {
      const feature = LINES.find((p) => p.line === id)
      expect(feature, id).toBeDefined()
      expect(LINE_STYLES[id]).toMatchObject({ name: feature!.name, color: feature!.color })
      expect(LINE_STYLES[id].short.length).toBeGreaterThan(0)
    }
    expect(Object.keys(LINE_STYLES)).toHaveLength(LINE_IDS.length)
  })

  it('uses short badge labels', () => {
    expect(LINE_STYLES['2'].short).toBe('2')
    expect(LINE_STYLES['공항철도'].short).toBe('공항')
    expect(LINE_STYLES['우이신설'].short).toBe('우이')
    expect(LINE_STYLES['수인분당'].short).toBe('수인분당')
  })
})

describe('badgeInk', () => {
  it('picks ink on light fills', () => {
    expect(badgeInk('#FABE00')).toBe('#111827') // 수인분당
    expect(badgeInk('#BDB092')).toBe('#111827') // 9호선
  })

  it('picks white on dark fills', () => {
    expect(badgeInk('#0052A4')).toBe('#ffffff') // 1호선 7.7:1 대 2.3:1
    expect(badgeInk('#E6186C')).toBe('#ffffff') // 8호선
  })

  it('follows WCAG contrast even where white looks expected', () => {
    // 2호선 초록은 흰 글자 3.1:1, 잉크 5.7:1이라 잉크가 맞다.
    expect(badgeInk('#00A84D')).toBe('#111827')
  })
})
