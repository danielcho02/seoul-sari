import { fireEvent, render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import App from './App'
import { createMockRecommend, mockClient } from './api/mockClient'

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

  it('keeps a searched address out of storage, the URL and the console (Kakao path)', async () => {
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
  })

  it('keeps storage, console, URL and raw HTML APIs out of the app source', () => {
    const files = Object.keys(SOURCES)
    expect(files).toContain('./App.tsx')
    expect(files.some((f) => f.includes('.test.'))).toBe(false)
    const banned =
      /\bconsole\.|localStorage|sessionStorage|indexedDB|document\.cookie|location\.(hash|search)|location\.(href|assign|replace)\s*[=(]|sendBeacon|BroadcastChannel|dangerouslySetInnerHTML|innerHTML/
    expect(files.filter((f) => banned.test(SOURCES[f]))).toEqual([])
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
