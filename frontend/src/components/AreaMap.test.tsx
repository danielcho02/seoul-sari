import { render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { Area } from '../api/types'
import { NEUTRAL_FILL, scoreFill } from '../lib/format'
import AreaMap from './AreaMap'

const kakao = vi.hoisted(() => ({ key: 'js-key', load: vi.fn() }))

vi.mock('../lib/kakao', () => ({
  kakaoJsKey: () => kakao.key,
  loadKakao: kakao.load,
}))

interface FakePolygon {
  options: Record<string, unknown>
  setOptions: (o: Record<string, unknown>) => void
  click?: () => void
}

function fakeSdk() {
  const polygons: FakePolygon[] = []
  const sdk = {
    maps: {
      LatLng: function LatLng(lat: number, lng: number) {
        return { lat, lng }
      },
      Map: function KakaoMap() {
        return {}
      },
      Polygon: function Polygon(options: Record<string, unknown>) {
        const p: FakePolygon = {
          options,
          setOptions(o) {
            p.options = { ...p.options, ...o }
          },
        }
        polygons.push(p)
        return p
      },
      event: {
        addListener: (target: FakePolygon, _type: string, fn: () => void) => {
          target.click = fn
        },
      },
    },
  }
  return { sdk, polygons }
}

const square = (x: number) => [
  [
    [x, 37.5],
    [x + 0.01, 37.5],
    [x + 0.01, 37.51],
    [x, 37.5],
  ],
]

const GEOJSON = {
  type: 'FeatureCollection',
  attribution: '행정동 경계: 테스트',
  features: [
    { type: 'Feature', properties: { adm_cd10: '1162059500', name: '관악구 청룡동' }, geometry: { type: 'Polygon', coordinates: square(126.9) } },
    { type: 'Feature', properties: { adm_cd10: '1111053000', name: '종로구 사직동' }, geometry: { type: 'MultiPolygon', coordinates: [square(126.95), square(126.97)] } },
  ],
}

const AREA = { adm_cd10: '1162059500', name: '관악구 청룡동', score: 82.4 } as Area

beforeEach(() => {
  kakao.key = 'js-key'
  kakao.load.mockReset()
  vi.stubGlobal('fetch', vi.fn(async () => Response.json(GEOJSON)))
})

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('AreaMap', () => {
  it('shows an accessible fallback and never loads the SDK without a key', () => {
    kakao.key = ''
    render(<AreaMap areas={[AREA]} selectedId={null} onSelect={vi.fn()} />)

    expect(screen.getByText(/카카오 지도 키가 없어 지도를 표시하지 않습니다/)).toBeInTheDocument()
    expect(kakao.load).not.toHaveBeenCalled()
    expect(fetch).not.toHaveBeenCalled()
  })

  it('colors result dongs by score and leaves the others neutral', async () => {
    const { sdk, polygons } = fakeSdk()
    kakao.load.mockResolvedValue(sdk)
    render(<AreaMap areas={[AREA]} selectedId={null} onSelect={vi.fn()} />)

    // 폴리곤을 그린 뒤 다음 렌더에서 점수 색을 입힌다.
    await waitFor(() => expect(polygons[0]?.options.fillColor).toBe(scoreFill(82.4)))
    expect(polygons).toHaveLength(3)
    expect(fetch).toHaveBeenCalledWith('/data/adm_dong_20260701.geojson', expect.anything())
    expect(polygons[1].options.fillColor).toBe(NEUTRAL_FILL)
    expect(polygons[2].options.fillColor).toBe(NEUTRAL_FILL)
    expect(screen.getByRole('region', { name: '추천 동 지도' })).toBeInTheDocument()
  })

  it('selects a dong when its polygon is clicked and outlines the selection', async () => {
    const { sdk, polygons } = fakeSdk()
    kakao.load.mockResolvedValue(sdk)
    const onSelect = vi.fn()
    const { rerender } = render(<AreaMap areas={[AREA]} selectedId={null} onSelect={onSelect} />)

    await waitFor(() => expect(polygons).toHaveLength(3))
    polygons[0].click!()
    expect(onSelect).toHaveBeenCalledWith('1162059500')
    // 추천 밖 동을 눌러도 선택되지 않는다.
    polygons[1].click!()
    expect(onSelect).toHaveBeenCalledTimes(1)

    rerender(<AreaMap areas={[AREA]} selectedId="1162059500" onSelect={onSelect} />)
    await waitFor(() => expect(polygons[0].options.strokeWeight).toBe(3))
  })

  it('keeps the list usable when the map fails to load', async () => {
    kakao.load.mockRejectedValue(new Error('down'))
    render(<AreaMap areas={[AREA]} selectedId={null} onSelect={vi.fn()} />)

    expect(await screen.findByText('지도를 불러오지 못했습니다. 아래 목록은 그대로 쓸 수 있습니다.')).toBeInTheDocument()
  })

  it('treats a failed boundary download as a map failure', async () => {
    kakao.load.mockResolvedValue(fakeSdk().sdk)
    vi.stubGlobal('fetch', vi.fn(async () => new Response('nope', { status: 404 })))
    render(<AreaMap areas={[AREA]} selectedId={null} onSelect={vi.fn()} />)

    expect(await screen.findByText('지도를 불러오지 못했습니다. 아래 목록은 그대로 쓸 수 있습니다.')).toBeInTheDocument()
  })

  it('maps scores to darker fills as they rise', () => {
    expect(scoreFill(10)).not.toBe(scoreFill(90))
    expect(scoreFill(0)).toBe(scoreFill(19.9))
    expect(scoreFill(100)).toBe(scoreFill(80))
  })
})
