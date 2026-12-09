import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import App from './App'
import { createMockRecommend, createMockRecommendBuildings, mockClient } from './api/mockClient'

// 데이터 규칙 1: 목적지 좌표·주소는 요청 본문에만 쓰고 저장·기록하지 않는다.
const SOURCES = import.meta.glob<string>(['./**/*.{ts,tsx}', '!./**/*.test.*', '!./test-setup.ts'], {
  query: '?raw',
  import: 'default',
  eager: true,
})

const kakao = vi.hoisted(() => ({ key: '', load: vi.fn() }))

vi.mock('./lib/kakao', () => ({
  kakaoJsKey: () => kakao.key,
  loadKakao: kakao.load,
}))

const PLACE = {
  id: '1',
  place_name: '우리 회사',
  road_address_name: '서울 중구 세종대로 110',
  address_name: '서울 중구 태평로1가 31',
  x: '126.9780',
  y: '37.5665',
}

// 지도와 장소 검색을 모두 쓰는 가짜 SDK. 지도 그리기는 호출만 받는다.
const fakeSdk = {
  maps: {
    LatLng: function LatLng() {
      return {}
    },
    Map: function KakaoMap() {
      return {}
    },
    Polygon: function Polygon() {
      return { setOptions() {} }
    },
    event: { addListener() {} },
    services: {
      Places: function Places() {
        return { keywordSearch: (_q: string, cb: (d: unknown[], s: string) => void) => cb([PLACE], 'OK') }
      },
      Status: { OK: 'OK', ZERO_RESULT: 'ZERO_RESULT', ERROR: 'ERROR' },
    },
  },
}

const STEP_STATE = /^\{"seoulSari":"(input|results|detail)"\}$/
const DESTINATION_TRACE = /37\.5|126\.9|서울대|광화문|우리 회사|세종대로/

function spyOnSinks() {
  return {
    setItem: vi.spyOn(Storage.prototype, 'setItem'),
    pushState: vi.spyOn(window.history, 'pushState'),
    replaceState: vi.spyOn(window.history, 'replaceState'),
    cookie: vi.spyOn(Document.prototype, 'cookie', 'set'),
    console: (['log', 'info', 'warn', 'error', 'debug'] as const).map((m) => vi.spyOn(console, m)),
    startUrl: window.location.href,
  }
}

function expectNothingLeaked(sinks: ReturnType<typeof spyOnSinks>) {
  expect(sinks.setItem).not.toHaveBeenCalled()
  expect(localStorage).toHaveLength(0)
  expect(sessionStorage).toHaveLength(0)
  expect(sinks.cookie).not.toHaveBeenCalled()
  // 뒤로 가기용 history 호출은 단계 이름 하나만 담고 URL 인자를 넘기지 않는다.
  for (const call of [...sinks.pushState.mock.calls, ...sinks.replaceState.mock.calls]) {
    expect(JSON.stringify(call[0])).toMatch(STEP_STATE)
    expect(call[2]).toBeUndefined()
  }
  expect(JSON.stringify(window.history.state)).not.toMatch(DESTINATION_TRACE)
  expect(window.location.href).toBe(sinks.startUrl)
  expect(decodeURIComponent(window.location.href)).not.toMatch(DESTINATION_TRACE)
  for (const spy of sinks.console) expect(spy).not.toHaveBeenCalled()
}

afterEach(() => {
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
  vi.unstubAllEnvs()
  kakao.key = ''
})

describe('destination privacy', () => {
  it('never writes storage, cookies, the URL or the console during a full search', async () => {
    vi.stubGlobal('fetch', vi.fn(async (url: string) => Response.json(url.endsWith('.geojson') ? { features: [] } : { status: 'ok' })))
    const sinks = spyOnSinks()
    const user = userEvent.setup()

    render(<App client={{ ...mockClient, recommend: createMockRecommend(0) }} />)
    await user.selectOptions(screen.getByRole('combobox', { name: '목적지' }), '광화문역 (5호선)')
    await user.click(screen.getByRole('button', { name: '직접 조절' }))
    fireEvent.change(screen.getByRole('slider', { name: '통근' }), { target: { value: '60' } })
    await user.click(screen.getByRole('button', { name: '동네 찾기' }))
    const rail = await screen.findByRole('list', { name: '추천 동 순위' })
    await user.click(within(rail).getAllByRole('button')[0])
    await user.click(screen.getByRole('button', { name: /^조건 바꾸기/ }))
    await user.keyboard('{Escape}')

    expect(sinks.pushState).toHaveBeenCalled()
    expectNothingLeaked(sinks)
  })

  it.each(['svg', 'kakao'])(
    'keeps a searched address out of storage, the URL and the console (%s map)',
    async (provider) => {
      vi.stubEnv('VITE_MAP_PROVIDER', provider)
      kakao.key = 'js-key'
      kakao.load.mockResolvedValue(fakeSdk)
      const fetchMock = vi.fn(async (url: string) => Response.json(url.endsWith('.geojson') ? { features: [] } : { status: 'ok' }))
      vi.stubGlobal('fetch', fetchMock)
      const recommend = vi.fn(createMockRecommend(0))
      const sinks = spyOnSinks()
      const user = userEvent.setup()

      render(<App client={{ ...mockClient, recommend }} />)
      await user.type(await screen.findByRole('searchbox', { name: '목적지 검색' }), '우리 회사{Enter}')
      await user.click(await screen.findByRole('button', { name: /우리 회사 선택/ }))
      await user.click(screen.getByRole('button', { name: '동네 찾기' }))
      await screen.findByRole('list', { name: '추천 동 순위' })

      // 좌표는 요청 본문으로만 나가고, 주소·장소 이름은 요청에도 없다. 화면 요약 줄에만 보인다.
      expect(recommend.mock.calls[0][0].destination).toEqual({ lat: 37.5665, lng: 126.978 })
      expect(JSON.stringify(recommend.mock.calls[0][0])).not.toMatch(/우리 회사|세종대로/)
      expect(fetchMock.mock.calls.map(([u]) => u).join(' ')).not.toMatch(/37\.56|126\.97|%EC%9A%B0/)
      expect(screen.getByRole('button', { name: /^조건 바꾸기: 우리 회사/ })).toBeInTheDocument()
      expectNothingLeaked(sinks)
    },
  )

  it('keeps geocoder results in memory for pins only: never in storage, the URL, logs or any request (data rule 1)', async () => {
    vi.stubEnv('VITE_MAP_PROVIDER', 'kakao')
    // 지오코더가 돌려주는 좌표·주소는 화면에서 볼 수 없는 고유한 값으로 둔다. 어디에 새어도 이 값으로 잡힌다.
    const GEO = { x: '126.9876543', y: '37.4321987', address_name: '지오코더 전용 주소 99-9' }
    const GEO_TRACE = /126\.9876543|37\.4321987|지오코더 전용/
    const addressSearch = vi.fn((_a: string, cb: (r: unknown[], s: string) => void) => queueMicrotask(() => cb([GEO], 'OK')))
    const overlays: { content: HTMLElement; position: unknown }[] = []
    const sdk = {
      maps: {
        ...fakeSdk.maps,
        LatLng: function LatLng(lat: number, lng: number) {
          return { lat, lng, getLat: () => lat, getLng: () => lng }
        },
        Map: function KakaoMap() {
          return { setBounds() {}, setCenter() {}, panTo() {} }
        },
        LatLngBounds: function LatLngBounds() {
          return { extend() {} }
        },
        CustomOverlay: function CustomOverlay(o: { content: HTMLElement; position: unknown }) {
          overlays.push(o)
          return { setMap() {} }
        },
        services: {
          ...fakeSdk.maps.services,
          Geocoder: function Geocoder() {
            return { addressSearch }
          },
        },
      },
    }
    kakao.key = 'js-key'
    kakao.load.mockResolvedValue(sdk)
    const fetchMock = vi.fn(async (url: string) => Response.json(url.endsWith('.geojson') ? { features: [] } : { status: 'ok' }))
    vi.stubGlobal('fetch', fetchMock)
    const recommendBuildings = vi.fn(createMockRecommendBuildings(0))
    const recommend = vi.fn(createMockRecommend(0))
    const sinks = spyOnSinks()
    const user = userEvent.setup()

    render(<App client={{ ...mockClient, recommend, recommendBuildings }} />)
    await user.type(await screen.findByRole('searchbox', { name: '목적지 검색' }), '우리 회사{Enter}')
    await user.click(await screen.findByRole('button', { name: /우리 회사 선택/ }))
    for (const [name, value] of [
      ['최대 보증금 (만원)', '50000'],
      ['최대 월세 (만원)', '500'],
      ['최대 통근시간 (분)', '90'],
    ]) {
      await user.clear(screen.getByRole('textbox', { name }))
      await user.type(screen.getByRole('textbox', { name }), value)
    }
    await user.click(screen.getByRole('button', { name: '동네 찾기' }))
    const rail = await screen.findByRole('list', { name: '추천 동 순위' })
    await user.click(within(rail).getAllByRole('button')[0])
    await waitFor(() => expect(addressSearch).toHaveBeenCalled())
    await waitFor(() => expect(overlays.some((o) => JSON.stringify(o.position).includes('37.4321987'))).toBe(true))
    // 지오코딩한 핀을 누르고, 핀이 있는 채로 건축연도를 바꿔 건물 요청을 한 번 더 보내고, 상세를 닫아 저장·기록할 기회를 모두 준다.
    overlays.find((o) => JSON.stringify(o.position).includes('37.4321987'))!.content.click()
    await user.click(screen.getByRole('button', { name: /^조건 바꾸기/ }))
    await user.click(within(screen.getByRole('dialog', { name: '조건' })).getByRole('button', { name: '더 보기' }))
    await user.type(within(screen.getByRole('dialog', { name: '조건' })).getByRole('textbox', { name: '최소 건축연도 (년 이후)' }), '2010')
    await waitFor(() => expect(recommendBuildings).toHaveBeenCalledTimes(2))
    await user.keyboard('{Escape}')
    await user.click(screen.getByRole('button', { name: '닫기' }))

    expectNothingLeaked(sinks)
    expect(JSON.stringify(window.history.state)).not.toMatch(GEO_TRACE)
    expect(decodeURIComponent(window.location.href)).not.toMatch(GEO_TRACE)
    // 건물 요청 본문·모든 fetch(URL·본문)에 지오코더 결과가 없다. 지오코더에는 우리 데이터의 지번 주소만 들어갔다.
    expect(JSON.stringify(recommendBuildings.mock.calls.map(([req]) => req))).not.toMatch(GEO_TRACE)
    // 목적지 장소 이름·주소도 건물 요청에 없다(좌표만 나간다).
    expect(JSON.stringify(recommendBuildings.mock.calls.map(([req]) => req))).not.toMatch(/우리 회사|세종대로/)
    expect(JSON.stringify(fetchMock.mock.calls)).not.toMatch(GEO_TRACE)
    // 지역 추천 요청에도 지오코더 결과가 없다.
    expect(JSON.stringify(recommend.mock.calls.map(([req]) => req))).not.toMatch(GEO_TRACE)
    expect(addressSearch.mock.calls.every(([a]) => /^서울특별시 /.test(a))).toBe(true)
  })

  it('keeps storage, console, URL and raw HTML APIs out of the app source', () => {
    const files = Object.keys(SOURCES)
    expect(files).toContain('./App.tsx')
    expect(files.some((f) => f.includes('.test.'))).toBe(false)
    const banned =
      /\bconsole\.|localStorage|sessionStorage|indexedDB|document\.cookie|location\.(hash|search)|location\.(href|assign|replace)\s*[=(+]|sendBeacon|BroadcastChannel|dangerouslySetInnerHTML|innerHTML|XMLHttpRequest|WebSocket|EventSource|postMessage|window\.open|window\.name|navigator\.clipboard|new Image\b/
    expect(files.filter((f) => banned.test(SOURCES[f]))).toEqual([])
  })

  it('calls fetch only from the API client and the static map/health loaders', () => {
    // API 요청은 httpClient(globalThis.fetch)만, 나머지 fetch는 같은 출처의 정적 파일·/health다.
    const allowed = ['./components/AreaMap.tsx', './components/HealthStatus.tsx', './lib/geo.ts', './lib/subwayLayer.ts']
    expect(Object.keys(SOURCES).filter((f) => /\bfetch\(/.test(SOURCES[f])).sort()).toEqual(allowed)
  })

  it('only App.tsx touches history, always with a fixed step key and no URL argument', () => {
    const calls = (src: string) => src.match(/(push|replace)State\(/g)?.length ?? 0
    expect(Object.keys(SOURCES).filter((f) => f !== './App.tsx' && calls(SOURCES[f]) > 0)).toEqual([])
    const app = SOURCES['./App.tsx']
    const safe = app.match(/(pushState|replaceState)\(\{ \[HISTORY_KEY\]: [a-z']+ \}, ''\)/g) ?? []
    expect(calls(app)).toBeGreaterThan(0)
    expect(safe).toHaveLength(calls(app))
  })
})
