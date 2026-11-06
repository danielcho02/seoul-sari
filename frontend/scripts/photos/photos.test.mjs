// 사진 수집 도구의 판정 함수(라이선스·동 경계). 파일·네트워크를 쓰지 않는 순수 함수만 시험한다.
import { describe, expect, it } from 'vitest'
import { circleFor, inside } from './geo.mjs'
import { licenceVerdict } from './license.mjs'

describe('licenceVerdict (plan: 허용 CC0·PD·CC BY·CC BY-SA·공공누리 1유형)', () => {
  it.each([
    'CC0',
    'CC0 1.0',
    'Public domain',
    'PD-self',
    'CC BY 2.0',
    'CC BY 4.0',
    'CC BY-SA 3.0',
    'CC BY-SA 4.0',
    'cc-by-sa-2.0',
    'CC BY 3.0 IGO',
    'KOGL Type 1',
    '공공누리 제1유형',
  ])('accepts %s', (shortName) => {
    expect(licenceVerdict({ shortName })).toMatchObject({ ok: true })
  })

  it.each([
    ['CC BY-NC 2.0', 'NC'],
    ['CC BY-NC-SA 4.0', 'NC'],
    ['CC BY-ND 4.0', 'ND'],
    ['CC BY-NC-ND 2.0', 'NC'],
    ['GFDL', 'GFDL'],
    ['GFDL 1.2', 'GFDL'],
    ['KOGL Type 2', '공공누리 2'],
    ['공공누리 제4유형', '공공누리 4'],
    ['Attribution', '알 수 없음'],
    ['', '알 수 없음'],
    [undefined, '알 수 없음'],
  ])('rejects %s (%s)', (shortName, reason) => {
    const v = licenceVerdict({ shortName })
    expect(v.ok).toBe(false)
    expect(v.reason).toContain(reason)
  })

  it('reads the machine licence code when the short name is missing', () => {
    expect(licenceVerdict({ shortName: '', license: 'cc-by-sa-4.0' })).toMatchObject({ ok: true })
    expect(licenceVerdict({ shortName: '', license: 'cc-by-nc-2.0' })).toMatchObject({ ok: false })
  })

  it('rejects when any field says non-commercial or no-derivatives, even if the short name looks free', () => {
    expect(licenceVerdict({ shortName: 'CC BY 2.0', usageTerms: 'Creative Commons Attribution-NonCommercial 2.0' }).ok).toBe(false)
  })
})

// 가로 0~2, 세로 0~2 정사각형에 가운데(0.5~1.5) 구멍이 난 동.
const SQUARE_WITH_HOLE = {
  type: 'Polygon',
  coordinates: [
    [[0, 0], [2, 0], [2, 2], [0, 2], [0, 0]],
    [[0.5, 0.5], [1.5, 0.5], [1.5, 1.5], [0.5, 1.5], [0.5, 0.5]],
  ],
}

describe('inside (동 경계 안 판정)', () => {
  it('counts a point in the ring but not in the hole', () => {
    expect(inside([0.25, 0.25], SQUARE_WITH_HOLE)).toBe(true)
    expect(inside([1, 1], SQUARE_WITH_HOLE)).toBe(false)
    expect(inside([3, 1], SQUARE_WITH_HOLE)).toBe(false)
  })

  it('handles MultiPolygon parts', () => {
    const multi = { type: 'MultiPolygon', coordinates: [[[[0, 0], [1, 0], [1, 1], [0, 1], [0, 0]]], [[[5, 5], [6, 5], [6, 6], [5, 6], [5, 5]]]] }
    expect(inside([5.5, 5.5], multi)).toBe(true)
    expect(inside([3, 3], multi)).toBe(false)
  })
})

describe('circleFor (Commons 좌표 검색 원)', () => {
  it('covers the whole bounding box and stays within the API limit of 10 km', () => {
    const c = circleFor({ type: 'Polygon', coordinates: [[[126.9, 37.5], [126.91, 37.5], [126.91, 37.51], [126.9, 37.51], [126.9, 37.5]]] })
    expect(c.lat).toBeCloseTo(37.505)
    expect(c.lng).toBeCloseTo(126.905)
    // 대각선 약 1.42km의 절반보다 크다.
    expect(c.radius).toBeGreaterThan(700)
    expect(c.radius).toBeLessThanOrEqual(10_000)
  })
})
