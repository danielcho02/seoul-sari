import { fireEvent, render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import App from './App'
import { createMockRecommend } from './api/mockClient'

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
  expect(sinks.pushState).not.toHaveBeenCalled()
  expect(sinks.replaceState).not.toHaveBeenCalled()
  expect(sinks.cookie).not.toHaveBeenCalled()
  expect(window.location.href).toBe(sinks.startUrl)
  for (const spy of sinks.console) expect(spy).not.toHaveBeenCalled()
}

afterEach(() => {
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
  kakao.key = ''
})

describe('destination privacy', () => {
  it('never writes storage, history or the console during a full search', async () => {
    vi.stubGlobal('fetch', vi.fn(async (url: string) => Response.json(url.endsWith('.geojson') ? { features: [] } : { status: 'ok' })))
    const sinks = spyOnSinks()
    const user = userEvent.setup()

    render(<App recommend={createMockRecommend(0)} />)
    await user.selectOptions(screen.getByRole('combobox', { name: '목적지' }), '광화문역 (5호선)')
    fireEvent.change(screen.getByRole('slider', { name: '통근' }), { target: { value: '60' } })
    await user.click(screen.getByRole('button', { name: '추천 받기' }))
    const rail = await screen.findByRole('list', { name: '추천 동 순위' })
    await user.click(within(rail).getAllByRole('button')[0])
    await user.click(screen.getByRole('button', { name: '필터' }))
    await user.keyboard('{Escape}')

    expectNothingLeaked(sinks)
  })

  it('keeps a searched address out of storage, the URL and the console (Kakao path)', async () => {
    kakao.key = 'js-key'
    kakao.load.mockResolvedValue(fakeSdk)
    const fetchMock = vi.fn(async (url: string) => Response.json(url.endsWith('.geojson') ? { features: [] } : { status: 'ok' }))
    vi.stubGlobal('fetch', fetchMock)
    const recommend = vi.fn(createMockRecommend(0))
    const sinks = spyOnSinks()
    const user = userEvent.setup()

    render(<App recommend={recommend} />)
    await user.type(await screen.findByRole('searchbox', { name: '목적지 검색' }), '우리 회사{Enter}')
    await user.click(await screen.findByRole('button', { name: /우리 회사 선택/ }))
    await user.click(screen.getByRole('button', { name: '추천 받기' }))
    await screen.findByRole('list', { name: '추천 동 순위' })

    // 좌표는 요청 본문으로만 나가고, 주소·장소 이름은 요청에도 없다.
    expect(recommend.mock.calls[0][0].destination).toEqual({ lat: 37.5665, lng: 126.978 })
    expect(JSON.stringify(recommend.mock.calls[0][0])).not.toMatch(/우리 회사|세종대로/)
    expect(fetchMock.mock.calls.map(([u]) => u).join(' ')).not.toMatch(/37\.56|126\.97|%EC%9A%B0/)
    expectNothingLeaked(sinks)
  })

  it('keeps storage, history, console and raw HTML APIs out of the app source', () => {
    const files = Object.keys(SOURCES)
    expect(files).toContain('./App.tsx')
    expect(files.some((f) => f.includes('.test.'))).toBe(false)
    const banned =
      /\bconsole\.|localStorage|sessionStorage|indexedDB|document\.cookie|pushState|replaceState|location\.(hash|search)|location\.href\s*=|sendBeacon|BroadcastChannel|dangerouslySetInnerHTML|innerHTML/
    const offenders = files.filter((f) => banned.test(SOURCES[f]))
    expect(offenders).toEqual([])
  })
})
