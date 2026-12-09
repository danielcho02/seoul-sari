import { render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { Area } from '../api/types'
import type { KakaoCustomOverlayOptions } from '../lib/kakao'
import { NEUTRAL_FILL, SCORE_FILLS, scoreFill, scoreSteps } from '../lib/format'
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
  const overlays: { options: KakaoCustomOverlayOptions; setMap: ReturnType<typeof vi.fn> }[] = []
  const sdk = {
    maps: {
      LatLng: function LatLng(lat: number, lng: number) {
        return { lat, lng }
      },
      Map: function KakaoMap() {
        return {}
      },
      CustomOverlay: function CustomOverlay(options: KakaoCustomOverlayOptions) {
        const overlay = { options, setMap: vi.fn() }
        overlays.push(overlay)
        return overlay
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
  return { sdk, polygons, overlays }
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

const AREA = { adm_cd10: '1162059500', name: '관악구 청룡동', score: 82.4, rank: 1, rent: { median_rent: 52 } } as Area
const PROPS = { areas: [AREA], selectedId: null, hoveredId: null, onSelect: vi.fn(), onHover: vi.fn(), onClear: vi.fn() }

beforeEach(() => {
  vi.stubEnv('VITE_MAP_PROVIDER', 'kakao')
  kakao.key = 'js-key'
  kakao.load.mockReset()
  vi.stubGlobal('fetch', vi.fn(async () => Response.json(GEOJSON)))
})

afterEach(() => {
  vi.unstubAllGlobals()
  vi.unstubAllEnvs()
})

describe('AreaMap', () => {
  it('removes only the previous facility overlays when switching dongs, closing or unmounting', async () => {
    const { sdk, overlays } = fakeSdk()
    kakao.load.mockResolvedValue(sdk)
    const data = { adm_cd10: AREA.adm_cd10, cctv: [{ lat: 37.5, lng: 127 }], bell: [] }
    const view = render(<AreaMap {...PROPS} selectedId={data.adm_cd10} facilities={{ status: 'ready', data }} />)
    await waitFor(() => expect(overlays).toHaveLength(1))
    expect(overlays[0].options.content).toHaveClass('facility-cctv')
    expect(overlays[0].options.clickable).toBe(false)
    expect(overlays[0].options.position).toEqual({ lat: 37.5, lng: 127 })
    const next = { adm_cd10: '1162058500', cctv: null, bell: [{ lat: 37.51, lng: 127.01 }] }
    view.rerender(<AreaMap {...PROPS} selectedId={next.adm_cd10} facilities={{ status: 'ready', data: next }} />)
    expect(overlays[0].setMap).toHaveBeenCalledWith(null)
    expect(overlays[1].options.content).toHaveClass('facility-bell')
    view.rerender(<AreaMap {...PROPS} />)
    expect(overlays[1].setMap).toHaveBeenCalledWith(null)
    expect(screen.queryByRole('group', { name: '선택한 동 방범시설' })).not.toBeInTheDocument()
    view.rerender(<AreaMap {...PROPS} selectedId={data.adm_cd10} facilities={{ status: 'ready', data }} />)
    view.unmount()
    expect(overlays[2].setMap).toHaveBeenCalledWith(null)
  })

  it('draws our own SVG map and never loads the SDK without a key', async () => {
    kakao.key = ''
    render(<AreaMap {...PROPS} />)

    expect(await screen.findByRole('img', { name: '서울 행정동 지도' })).toBeInTheDocument()
    expect(kakao.load).not.toHaveBeenCalled()
  })

  it.each(['', 'svg', 'invalid'])(
    'keeps the SVG result map with a Kakao key when provider is "%s"',
    async (provider) => {
      vi.stubEnv('VITE_MAP_PROVIDER', provider)
      kakao.key = 'js-key'

      render(<AreaMap {...PROPS} />)

      expect(await screen.findByRole('img', { name: '서울 행정동 지도' })).toBeInTheDocument()
      expect(kakao.load).not.toHaveBeenCalled()
    },
  )

  it('colors result dongs by score and leaves the others neutral', async () => {
    const { sdk, polygons } = fakeSdk()
    kakao.load.mockResolvedValue(sdk)
    render(<AreaMap {...PROPS} />)

    // 폴리곤을 그린 뒤 다음 렌더에서 점수 색을 입힌다.
    await waitFor(() => expect(polygons[0]?.options.fillColor).toBe(scoreFill(82.4, scoreSteps([82.4]))))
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
    const { rerender } = render(<AreaMap {...PROPS} onSelect={onSelect} />)

    await waitFor(() => expect(polygons).toHaveLength(3))
    polygons[0].click!()
    expect(onSelect).toHaveBeenCalledWith('1162059500')
    // 추천 밖 동을 눌러도 선택되지 않는다.
    polygons[1].click!()
    expect(onSelect).toHaveBeenCalledTimes(1)

    rerender(<AreaMap {...PROPS} selectedId="1162059500" onSelect={onSelect} />)
    await waitFor(() => expect(polygons[0].options.strokeWeight).toBe(3))
  })

  it('keeps the list usable when the map fails to load', async () => {
    kakao.load.mockRejectedValue(new Error('down'))
    render(<AreaMap {...PROPS} />)

    expect(await screen.findByText('지도를 불러오지 못했습니다. 아래 목록은 그대로 쓸 수 있습니다.')).toBeInTheDocument()
  })

  it('treats a failed boundary download as a map failure', async () => {
    kakao.load.mockResolvedValue(fakeSdk().sdk)
    vi.stubGlobal('fetch', vi.fn(async () => new Response('nope', { status: 404 })))
    render(<AreaMap {...PROPS} />)

    expect(await screen.findByText('지도를 불러오지 못했습니다. 아래 목록은 그대로 쓸 수 있습니다.')).toBeInTheDocument()
  })

  it('maps the three steps of one search to three darker fills (결정 D5)', () => {
    const steps = scoreSteps([10, 50, 90])
    expect(SCORE_FILLS).toHaveLength(3)
    expect([10, 50, 90].map((s) => scoreFill(s, steps))).toEqual([...SCORE_FILLS])
  })
})
