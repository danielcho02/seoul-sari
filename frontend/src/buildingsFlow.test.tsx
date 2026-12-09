import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent, { type UserEvent } from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import geoRaw from '../public/data/adm_dong_20260701.geojson?raw'
import guRaw from '../public/data/gu_20260701.geojson?raw'
import subwayRaw from '../public/data/subway_osm.geojson?raw'
import App from './App'
import { clientError } from './api/envelope'
import { createMockRecommend, createMockRecommendBuildings, mockClient } from './api/mockClient'
import type { AreaClient, AreaMeta, BuildingResult, RecommendBuildings, SafetyFacilitiesResult } from './api/types'
import { SERVER_FIELD_ERROR } from './lib/form'

// S6b 화면 통합: 동 상세를 열면 결과 동 전체를 한 건물 요청에 묶어 보낸다(요구 9, 스로틀 2 rps).
// 카카오 키는 기본으로 비어 있다(SVG 지도). 지오코딩 경로만 가짜 SDK를 켠다.
const kakao = vi.hoisted(() => ({ key: '', load: vi.fn() }))
vi.mock('./lib/kakao', () => ({ kakaoJsKey: () => kakao.key, loadKakao: kakao.load }))

beforeEach(() => {
  window.history.replaceState(null, '')
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string) =>
      url.endsWith('.geojson')
        ? new Response(url.includes('/subway_') ? subwayRaw : url.includes('/gu_') ? guRaw : geoRaw)
        : Response.json({ status: 'ok' }),
    ),
  )
})

afterEach(() => {
  vi.unstubAllGlobals()
  vi.unstubAllEnvs()
  kakao.key = ''
  kakao.load.mockReset()
})

function setup(recommendBuildings: RecommendBuildings = createMockRecommendBuildings(0), getSafetyFacilities = mockClient.getSafetyFacilities) {
  const user = userEvent.setup()
  const recommend = vi.fn(createMockRecommend(0))
  const buildings = vi.fn(recommendBuildings)
  render(<App client={{ ...mockClient, recommend, recommendBuildings: buildings, getSafetyFacilities }} />)
  return { user, recommend, buildings }
}

async function searchP1(user: UserEvent) {
  await user.selectOptions(screen.getByRole('combobox', { name: '목적지' }), '서울대입구역 (2호선)')
  await user.click(screen.getByRole('button', { name: '동네 찾기' }))
  return within(await screen.findByRole('list', { name: '추천 동 순위' })).getAllByRole('button')
}

const buildingRegion = () => screen.getByRole('region', { name: '건물 후보' })
const areaRankingStatus = () => within(screen.getByRole('heading', { name: /^추천 동네/ }).parentElement!).getByRole('status')

describe('safety in recommendations', () => {
  it('requests only the open dong and discards late responses after switching or closing', async () => {
    const pending: ((value: SafetyFacilitiesResult) => void)[] = []
    const fetchFacilities = vi.fn<AreaClient['getSafetyFacilities']>(() => new Promise((resolve) => pending.push(resolve)))
    const { user } = setup(undefined, fetchFacilities)
    const [first, second] = await searchP1(user)
    expect(fetchFacilities).not.toHaveBeenCalled()
    await user.click(first)
    const [a, signalA] = fetchFacilities.mock.calls[0]
    await user.click(second)
    const [b, signalB] = fetchFacilities.mock.calls[1]
    expect(a).not.toBe(b)
    expect(signalA?.aborted).toBe(true)
    const legend = screen.getByRole('group', { name: '선택한 동 방범시설' })
    await act(() => pending[0]({ ok: true, data: { adm_cd10: a, cctv: [], bell: [] } }))
    expect(legend).toHaveTextContent('불러오는 중')
    await act(() => pending[1]({ ok: true, data: { adm_cd10: b, cctv: null, bell: [] } }))
    expect(legend).toHaveTextContent(/CCTV 모름.*안전비상벨 0개소/)
    await user.click(screen.getByRole('button', { name: '닫기' }))
    expect(signalB?.aborted).toBe(true)
    expect(legend).not.toBeInTheDocument()
    await user.click(first)
    await user.click(screen.getByRole('button', { name: '닫기' }))
    await act(() => pending[2]({ ok: true, data: { adm_cd10: a, cctv: [], bell: [] } }))
    expect(screen.queryByRole('group', { name: '선택한 동 방범시설' })).not.toBeInTheDocument()
  })

  it('keeps the building detail usable after a facility request fails', async () => {
    const fetchFacilities = vi.fn<AreaClient['getSafetyFacilities']>().mockRejectedValue(new Error('offline'))
    const { user } = setup(undefined, fetchFacilities)
    const [first] = await searchP1(user)
    await user.click(first)
    expect(await screen.findByText('방범시설 위치를 불러오지 못했어요.')).toBeInTheDocument()
    const legend = screen.getByRole('group', { name: '선택한 동 방범시설' })
    expect(legend).not.toHaveTextContent('0개소')
    expect(await within(buildingRegion()).findByRole('list', { name: '건물 후보 목록' })).toBeInTheDocument()
  })

  it('shows one shared notice for unavailable safety data and still opens the area', async () => {
    const { user } = setup()
    const [first] = await searchP1(user)
    expect(screen.getAllByText(/방범시설 자료 없음$/)).toHaveLength(1)
    expect(within(first).queryByText(/^방범시설 /)).toBeNull()
    await user.click(first)
    expect(screen.getAllByText(/방범시설 자료 없음$/)).toHaveLength(1)
    expect(screen.getByRole('region', { name: '관악구 낙성대동 상세' })).toBeInTheDocument()
  })

  it('sends the same normalized safety-only weights in both recommendation requests', async () => {
    const { user, recommend, buildings } = setup()
    await user.selectOptions(screen.getByRole('combobox', { name: '목적지' }), '서울대입구역 (2호선)')
    await user.click(screen.getByRole('button', { name: '직접 조절' }))
    for (const name of ['주거비', '통근', '역 접근성', '생활편의']) {
      fireEvent.change(screen.getByRole('slider', { name }), { target: { value: '0' } })
    }
    fireEvent.change(screen.getByRole('slider', { name: '안심' }), { target: { value: '5' } })
    expect(screen.getByRole('slider', { name: '안심' })).toHaveAttribute('aria-valuetext', '반영 100%')
    await user.click(screen.getByRole('button', { name: '동네 찾기' }))
    const rail = await screen.findByRole('list', { name: '추천 동 순위' })
    expect(areaRankingStatus()).toHaveTextContent('전체 후보의 방범시설 자료가 없어 기본 중요도로 추천 점수를 계산했어요.')
    await user.click(within(rail).getAllByRole('button')[0])
    await within(buildingRegion()).findByRole('list', { name: '건물 후보 목록' })
    const weights = { cost: 0, commute: 0, station: 0, amenity: 0, safety: 100 }
    expect(recommend.mock.calls[0][0].weights).toEqual(weights)
    expect(buildings.mock.calls[0][0].weights).toEqual(weights)
    expect(within(buildingRegion()).getByRole('status')).toHaveTextContent('전체 후보의 방범시설 자료가 없어 기본 중요도로 추천 점수를 계산했어요.')
  })

  it.each<[AreaMeta['safety_ranking'], string]>([
    ['partial', '일부 후보의 추천 점수에만 안심 중요도를 반영했어요.'],
    ['unavailable', '후보의 방범시설 자료가 없어 입력한 나머지 중요도로 추천 점수를 계산했어요.'],
    ['fallback_partial', '일부 후보의 방범시설 자료가 없어 모든 후보의 추천 점수를 기본 중요도로 계산했어요.'],
    ['fallback_unavailable', '전체 후보의 방범시설 자료가 없어 기본 중요도로 추천 점수를 계산했어요.'],
    ['applied', ''],
    [undefined, ''],
  ])('renders the list status for %s on both recommendation responses', async (safety_ranking, note) => {
    const { user, recommend, buildings } = setup()
    const withState = <T extends { meta: AreaMeta | Pick<AreaMeta, 'safety_ranking'> }>(result: T) =>
      safety_ranking === undefined ? result : { ...result, meta: { ...result.meta, safety_ranking } }
    recommend.mockImplementationOnce(async (request) => {
      const result = await createMockRecommend(0)(request)
      return result.ok ? withState(result) : result
    })
    buildings.mockImplementationOnce(async (request) => {
      const result = await createMockRecommendBuildings(0)(request)
      return result.ok ? withState(result) : result
    })

    const rail = await searchP1(user)
    const areaStatus = areaRankingStatus()
    if (safety_ranking === 'partial' || safety_ranking === 'fallback_partial') {
      expect(areaStatus).toHaveTextContent('표시된 동의 방범시설 자료 없음')
    }
    await user.click(rail[0])
    await within(buildingRegion()).findByRole('list', { name: '건물 후보 목록' })
    const buildingStatus = within(buildingRegion()).getByRole('status')
    for (const status of [areaStatus, buildingStatus]) {
      if (note) expect(status).toHaveTextContent(note)
      else expect(status).not.toHaveTextContent(/추천 점수|안심 중요도/)
    }
  })

  it('explains the proxy, radius and data source in the data guide', async () => {
    const { user } = setup()
    await searchP1(user)
    await user.click(within(screen.getByRole('main', { name: /^추천 동네/ })).getByRole('button', { name: '데이터 안내' }))
    const guide = screen.getByRole('dialog', { name: '데이터 안내' })
    expect(guide).toHaveTextContent(/대리지표.*위험이 높다고 판단해.*600m.*이웃 동.*행정안전부.*이용허락범위 제한 없음/)
    await user.keyboard('{Escape}')
    expect(guide).not.toBeInTheDocument()
  })

  it('shows the display data on a dong card and in its detail', async () => {
    const { user, recommend } = setup()
    recommend.mockImplementationOnce(async (request) => {
      const result = await createMockRecommend(0)(request)
      if (result.ok) result.areas[0] = {
        ...result.areas[0],
        breakdown: { ...result.areas[0].breakdown, safety: 96.7 },
        safety: { band: 'high', cctv_count: 0, bell_count: null },
      }
      return result
    })
    const [card, unknown] = await searchP1(user)
    expect(card).toHaveAccessibleDescription(/방범시설 많음.*동 기준.*CCTV 0개소.*안전비상벨 모름/)
    expect(unknown).toHaveAccessibleDescription('방범시설 자료 없음')
    expect(areaRankingStatus()).toHaveTextContent(/대리지표.*범죄 발생 통계/)
    await user.click(card)
    const detail = screen.getByRole('region', { name: /상세$/ })
    expect(detail).toHaveTextContent(/방범시설 많음.*동 기준.*CCTV 0개소.*안전비상벨 모름/)
    expect(detail).not.toHaveTextContent('96.7')
    expect(detail).toHaveTextContent(/대리지표.*범죄 발생 통계/)
    await user.click(within(detail).getByRole('button', { name: '닫기' }))
    await user.click(unknown)
    expect(screen.getByRole('region', { name: /상세$/ })).toHaveTextContent('방범시설 자료 없음')
  })
})

describe('building candidates in the dong detail', () => {
  it('moves keyboard focus to the candidate heading and restores focus on close', async () => {
    const { user } = setup()
    const [card] = await searchP1(user)
    await user.click(card)
    await within(buildingRegion()).findByRole('list', { name: '건물 후보 목록' })
    const jump = screen.getByRole('button', { name: /^건물 \d+곳 보기/ })
    const heading = within(buildingRegion()).getByRole('heading', { name: '건물 후보' })
    expect(jump).toHaveAttribute('aria-controls', heading.id)
    jump.focus()
    await user.keyboard('{Enter}')
    expect(heading).toHaveFocus()
    await user.keyboard('{Escape}')
    await waitFor(() => expect(card).toHaveFocus())
  })

  it('sends one request for every result dong when a detail opens, and none when switching dongs', async () => {
    const { user, buildings } = setup()
    const rail = await searchP1(user)
    expect(buildings).not.toHaveBeenCalled()
    await user.click(rail[0])
    expect(await within(buildingRegion()).findByRole('list', { name: '건물 후보 목록' })).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: '닫기' }))
    await user.click(within(screen.getByRole('list', { name: '추천 동 순위' })).getAllByRole('button')[1])
    expect(await within(buildingRegion()).findByRole('heading', { level: 3, name: '건물 후보' })).toBeInTheDocument()
    expect(buildings).toHaveBeenCalledTimes(1)
    const codes = buildings.mock.calls[0][0].adm_cd10s
    expect(codes.length).toBeGreaterThan(1)
    expect(codes.length).toBeLessThanOrEqual(10)
    expect(new Set(codes).size).toBe(codes.length)
    expect(buildings.mock.calls[0][0]).not.toHaveProperty('min_build_year')
    expect(buildings.mock.calls[0][0].weights).toEqual({ cost: 40, commute: 35, station: 15, amenity: 10 })
  })

  it('asks for buildings again with min_build_year when only the build year changes, without a new area search', async () => {
    const { user, recommend, buildings } = setup()
    const rail = await searchP1(user)
    await user.click(rail[0])
    await within(buildingRegion()).findByRole('list', { name: '건물 후보 목록' })
    await user.click(screen.getByRole('button', { name: /^조건 바꾸기/ }))
    const sheet = screen.getByRole('dialog', { name: '조건' })
    await user.click(within(sheet).getByRole('button', { name: '더 보기' }))
    await user.type(within(sheet).getByRole('textbox', { name: '최소 건축연도 (년 이후)' }), '2010')
    await waitFor(() => expect(buildings).toHaveBeenCalledTimes(2))
    expect(buildings.mock.calls[1][0].min_build_year).toBe(2010)
    expect(recommend).toHaveBeenCalledTimes(1)
  })

  it('keeps the area search and the open detail when "결과 보기" is pressed after only the build year changed', async () => {
    const { user, recommend, buildings } = setup()
    const rail = await searchP1(user)
    await user.click(rail[0])
    await within(buildingRegion()).findByRole('list', { name: '건물 후보 목록' })
    await user.click(screen.getByRole('button', { name: /^조건 바꾸기/ }))
    const sheet = screen.getByRole('dialog', { name: '조건' })
    await user.click(within(sheet).getByRole('button', { name: '더 보기' }))
    await user.type(within(sheet).getByRole('textbox', { name: '최소 건축연도 (년 이후)' }), '2010')
    await user.click(within(sheet).getByRole('button', { name: '결과 보기' }))
    await waitFor(() => expect(buildings).toHaveBeenCalledTimes(2))
    expect(buildings.mock.calls[1][0].min_build_year).toBe(2010)
    expect(recommend).toHaveBeenCalledTimes(1)
    expect(buildingRegion()).toBeInTheDocument()
  })

  it('does not search the area twice when "결과 보기" is pressed before the sheet debounce fires', async () => {
    const { user, recommend } = setup()
    await searchP1(user)
    await user.click(screen.getByRole('button', { name: /^조건 바꾸기/ }))
    const sheet = screen.getByRole('dialog', { name: '조건' })
    const rent = within(sheet).getByRole('textbox', { name: '최대 월세 (만원)' })
    await user.clear(rent)
    await user.type(rent, '70')
    await user.click(within(sheet).getByRole('button', { name: '결과 보기' }))
    // 시트의 다시 찾기 지연(300 ms)이 지난 뒤에도 늘지 않아야 한다.
    await new Promise((r) => setTimeout(r, 400))
    expect(recommend).toHaveBeenCalledTimes(2)
  })

  it('searches the area again when "결과 보기" is pressed with unchanged conditions after a failed search', async () => {
    const { user, recommend } = setup()
    await searchP1(user)
    recommend.mockImplementationOnce(async () => ({ ok: false, error: clientError('network') }))
    await user.click(screen.getByRole('button', { name: /^조건 바꾸기/ }))
    const rent = within(screen.getByRole('dialog', { name: '조건' })).getByRole('textbox', { name: '최대 월세 (만원)' })
    await user.clear(rent)
    await user.type(rent, '70')
    await user.click(within(screen.getByRole('dialog', { name: '조건' })).getByRole('button', { name: '결과 보기' }))
    expect(await screen.findByText(clientError('network').message)).toBeInTheDocument()
    // 실패한 조건 그대로 다시 누르면 지역을 다시 찾는다(같은 조건이라고 건너뛰지 않는다).
    await user.click(screen.getByRole('button', { name: /^조건 바꾸기/ }))
    await user.click(within(screen.getByRole('dialog', { name: '조건' })).getByRole('button', { name: '결과 보기' }))
    await waitFor(() => expect(recommend).toHaveBeenCalledTimes(3))
  })

  it('puts a building 422 on min_build_year back on the field in the condition sheet', async () => {
    const reject: RecommendBuildings = async () =>
      ({ ok: false, error: { kind: 'validation', code: 'VALIDATION_ERROR', status: 422, message: '입력값을 확인해 주세요.', fields: ['min_build_year'] } }) satisfies BuildingResult
    const { user } = setup(reject)
    const rail = await searchP1(user)
    await user.click(rail[0])
    expect(await within(buildingRegion()).findByRole('alert')).toHaveTextContent('건축연도')
    await user.click(within(buildingRegion()).getByRole('button', { name: '조건 고치기' }))
    const field = within(screen.getByRole('dialog', { name: '조건' })).getByRole('textbox', { name: '최소 건축연도 (년 이후)' })
    expect(field).toHaveAttribute('aria-invalid', 'true')
    expect(field).toHaveAccessibleDescription(new RegExp(SERVER_FIELD_ERROR.minBuildYear))
    expect(field).toHaveFocus()
  })

  it('shows a building error in the panel and retries the same request', async () => {
    let calls = 0
    const flaky: RecommendBuildings = (req, signal) =>
      ++calls === 1
        ? Promise.resolve({ ok: false, error: { kind: 'timeout', code: 'TIMEOUT', status: null, message: '응답이 늦어요. 잠시 후 다시 시도해 주세요.', fields: [] } })
        : createMockRecommendBuildings(0)(req, signal)
    const { user, buildings } = setup(flaky)
    const rail = await searchP1(user)
    await user.click(rail[0])
    expect(await within(buildingRegion()).findByRole('alert')).toHaveTextContent('응답 지연')
    await user.click(within(buildingRegion()).getByRole('button', { name: '건물 후보 다시 시도' }))
    expect(await within(buildingRegion()).findByRole('list', { name: '건물 후보 목록' })).toBeInTheDocument()
    expect(buildings.mock.calls[1][0]).toEqual(buildings.mock.calls[0][0])
    // 누른 버튼이 사라져도 초점은 패널 안(건물 후보 제목)에 남는다: Esc로 상세를 닫을 수 있어야 한다.
    expect(within(buildingRegion()).getByRole('heading', { level: 3, name: '건물 후보' })).toHaveFocus()
  })
})

// 넓은 예산: 결과 동의 건물 템플릿이 모두 통과해 저장 좌표가 있는 아파트가 나온다.
async function searchWide(user: UserEvent) {
  await user.selectOptions(screen.getByRole('combobox', { name: '목적지' }), '서울대입구역 (2호선)')
  for (const [name, value] of [
    ['최대 보증금 (만원)', '50000'],
    ['최대 월세 (만원)', '500'],
    ['최대 통근시간 (분)', '90'],
  ]) {
    const box = screen.getByRole('textbox', { name })
    await user.clear(box)
    await user.type(box, value)
  }
  await user.click(screen.getByRole('button', { name: '동네 찾기' }))
  return within(await screen.findByRole('list', { name: '추천 동 순위' })).getAllByRole('button')
}

const rowButton = (name: RegExp) => within(screen.getByRole('list', { name: '건물 후보 목록' })).getByRole('button', { name })

describe('building pins (SVG map, no Kakao key)', () => {
  it('pins stored coordinates with accessible names and syncs the selection with the list both ways', async () => {
    const { user } = setup()
    const rail = await searchWide(user)
    await user.click(rail[0])
    const pinList = await screen.findByRole('list', { name: '건물 핀' })
    const pins = within(pinList).getAllByRole('button')
    expect(pins.length).toBeGreaterThan(0)
    for (const pin of pins) expect(pin).toHaveAccessibleName(/^\d+위 /)

    // 핀 → 목록 행
    const name = pins[0].getAttribute('aria-label')!.replace(/^\d+위 /, '')
    await user.click(pins[0])
    expect(pins[0]).toHaveAttribute('aria-pressed', 'true')
    expect(rowButton(new RegExp(name))).toHaveAttribute('aria-pressed', 'true')

    // 목록 행(키보드) → 핀
    const rows = within(screen.getByRole('list', { name: '건물 후보 목록' })).getAllByRole('button')
    const other = rows.find((r) => r.getAttribute('aria-pressed') === 'false')!
    other.focus()
    await user.keyboard('{Enter}')
    expect(other).toHaveAttribute('aria-pressed', 'true')
    expect(pins[0]).toHaveAttribute('aria-pressed', 'false')
  })

  it('forgets the chosen building when another dong opens, also on the way back (리뷰 React MEDIUM 6)', async () => {
    const { user } = setup()
    const rail = await searchWide(user)
    await user.click(rail[0])
    const first = within(await screen.findByRole('list', { name: '건물 후보 목록' })).getAllByRole('button')[0]
    await user.click(first)
    expect(first).toHaveAttribute('aria-pressed', 'true')
    await user.click(screen.getByRole('button', { name: '닫기' }))
    await user.click(within(screen.getByRole('list', { name: '추천 동 순위' })).getAllByRole('button')[1])
    await screen.findByRole('list', { name: '건물 후보 목록' })
    await user.click(screen.getByRole('button', { name: '닫기' }))
    await user.click(within(screen.getByRole('list', { name: '추천 동 순위' })).getAllByRole('button')[0])
    const rows = within(await screen.findByRole('list', { name: '건물 후보 목록' })).getAllByRole('button')
    expect(rows.every((r) => r.getAttribute('aria-pressed') === 'false')).toBe(true)
  })

  it('keeps address-only buildings in the list and says they have no pin', async () => {
    const { user } = setup()
    const rail = await searchWide(user)
    await user.click(rail[0])
    await screen.findByRole('list', { name: '건물 핀' })
    const list = screen.getByRole('list', { name: '건물 후보 목록' })
    expect(within(list).getAllByText('지도 핀 없음').length).toBeGreaterThan(0)
  })
})

const PLACE = { id: '1', place_name: '우리 학교', road_address_name: '', address_name: '서울 관악구 봉천동', x: '126.9527', y: '37.4812' }

// 카카오 지도 + Geocoder 가짜. 오버레이 내용(버튼)은 실제 DOM 요소다.
function fakeKakao(geocode: (address: string) => { x: string; y: string } | null, place = PLACE) {
  const overlays: { content: HTMLElement; position: { lat: number; lng: number }; map: unknown; clickable?: boolean }[] = []
  const setBounds = vi.fn()
  const addressSearch = vi.fn((address: string, cb: (r: unknown[], s: string) => void) => {
    const hit = geocode(address)
    queueMicrotask(() => (hit ? cb([hit], 'OK') : cb([], 'ZERO_RESULT')))
  })
  const sdk = {
    maps: {
      LatLng: function LatLng(lat: number, lng: number) {
        return { lat, lng, getLat: () => lat, getLng: () => lng }
      },
      Map: function KakaoMap() {
        return { setBounds, setCenter() {}, panTo() {} }
      },
      Polygon: function Polygon() {
        return { setOptions() {} }
      },
      LatLngBounds: function LatLngBounds() {
        const points: unknown[] = []
        return { points, extend: (p: unknown) => points.push(p) }
      },
      CustomOverlay: function CustomOverlay(o: { content: HTMLElement; position: { lat: number; lng: number }; map: unknown }) {
        const overlay = { ...o, setMap: (m: unknown) => (overlay.map = m) }
        overlays.push(overlay)
        return overlay
      },
      event: { addListener() {} },
      services: {
        Places: function Places() {
          return { keywordSearch: (_q: string, cb: (d: unknown[], s: string) => void) => cb([place], 'OK') }
        },
        Geocoder: function Geocoder() {
          return { addressSearch }
        },
        Status: { OK: 'OK', ZERO_RESULT: 'ZERO_RESULT', ERROR: 'ERROR' },
      },
    },
  }
  return { sdk, overlays, addressSearch, setBounds }
}

describe('building pins (Kakao map + browser geocoder)', () => {
  async function searchByPlace(user: UserEvent) {
    await user.type(await screen.findByRole('searchbox', { name: '목적지 검색' }), '우리 학교{Enter}')
    await user.click(await screen.findByRole('button', { name: /우리 학교 선택/ }))
    for (const [name, value] of [
      ['최대 보증금 (만원)', '50000'],
      ['최대 월세 (만원)', '500'],
      ['최대 통근시간 (분)', '90'],
    ]) {
      const box = screen.getByRole('textbox', { name })
      await user.clear(box)
      await user.type(box, value)
    }
    await user.click(screen.getByRole('button', { name: '동네 찾기' }))
    return within(await screen.findByRole('list', { name: '추천 동 순위' })).getAllByRole('button')
  }

  it('rejects a selected Kakao place outside Seoul before sending a recommendation', async () => {
    kakao.key = 'js-key'
    const place = { ...PLACE, place_name: '수원역', address_name: '경기 수원시', y: '37.266', x: '127.000' }
    kakao.load.mockResolvedValue(fakeKakao(() => null, place).sdk)
    const { user, recommend, buildings } = setup()
    const input = await screen.findByRole('searchbox', { name: '목적지 검색' })
    await user.type(input, '수원역{Enter}')
    await user.click(await screen.findByRole('button', { name: /수원역 선택/ }))
    await user.click(screen.getByRole('button', { name: '동네 찾기' }))
    expect(input).toHaveFocus()
    expect(input).toHaveAccessibleDescription(/서울 안의 목적지를 고르세요/)
    expect(recommend).not.toHaveBeenCalled()
    expect(buildings).not.toHaveBeenCalled()
  })

  it('geocodes address-only buildings, pins them as named buttons and drops the ones that fail', async () => {
    vi.stubEnv('VITE_MAP_PROVIDER', 'kakao')
    kakao.key = 'js-key'
    let n = 0
    const { sdk, overlays, addressSearch, setBounds } = fakeKakao(() => (++n === 1 ? null : { x: '126.951', y: '37.481' }))
    kakao.load.mockResolvedValue(sdk)
    const { user, buildings } = setup(undefined, async (admCd10) => ({
      ok: true, data: { adm_cd10: admCd10, cctv: [{ lat: 37.5, lng: 127 }], bell: [] },
    }))
    const rail = await searchByPlace(user)
    await user.click(rail[0])
    await within(buildingRegion()).findByRole('list', { name: '건물 후보 목록' })
    const dong = (await buildings.mock.results[0].value) as BuildingResult
    if (!dong.ok) throw new Error('목업이 실패했다')
    const shown = dong.dongs.find((d) => d.buildings.length && screen.queryByRole('heading', { level: 4, name: new RegExp(d.buildings[0].name) }))!
    const unlocated = shown.buildings.filter((b) => !b.location)
    await waitFor(() => expect(addressSearch).toHaveBeenCalledTimes(unlocated.length))
    expect(unlocated.length).toBeGreaterThan(1)
    expect(addressSearch.mock.calls.map(([a]) => a)).toEqual(unlocated.map((b) => b.address))
    // 저장 좌표 + 지오코딩 성공(첫 주소만 실패)
    await waitFor(() => expect(overlays.filter((o) => o.map && o.content.matches('button'))).toHaveLength(shown.buildings.length - 1))
    const buildingOverlays = overlays.filter((o) => o.content.matches('button'))
    const contents = buildingOverlays.filter((o) => o.map).map((o) => o.content)
    expect(overlays.some((o) => o.map && o.content.matches('.facility-cctv'))).toBe(true)
    for (const c of contents) expect(c.getAttribute('aria-label')).toMatch(/^\d+위 /)
    // 지오코딩 핀이 하나씩 와도 이미 찍은 핀은 다시 만들지 않는다(키보드 초점이 날아가지 않게, 리뷰 React MEDIUM 1).
    expect(buildingOverlays).toHaveLength(shown.buildings.length - 1)
    // 핀이 지도를 누르는 동작으로 새지 않고(clickable), 지도는 그 동의 핀을 모두 담는다(MEDIUM 2·3).
    expect(buildingOverlays.every((o) => o.clickable === true)).toBe(true)
    await waitFor(() => expect(setBounds).toHaveBeenCalled())
    expect(within(screen.getByRole('list', { name: '건물 후보 목록' })).getAllByText('지도 핀 없음')).toHaveLength(1)

    // 오버레이 핀 → 목록 행
    const target = contents[contents.length - 1]
    target.click()
    const name = target.getAttribute('aria-label')!.replace(/^\d+위 /, '')
    await waitFor(() => expect(rowButton(new RegExp(name))).toHaveAttribute('aria-pressed', 'true'))
    expect(target.getAttribute('aria-pressed')).toBe('true')
  })

  it('uses Kakao place search and geocoding with the SVG result map', async () => {
    vi.stubEnv('VITE_MAP_PROVIDER', 'svg')
    kakao.key = 'js-key'

    let calls = 0
    const { sdk, overlays, addressSearch } = fakeKakao(() =>
      ++calls === 1 ? { x: '126.951', y: '37.481' } : null,
    )
    kakao.load.mockResolvedValue(sdk)

    const { user, buildings } = setup()
    const rail = await searchByPlace(user)

    expect(
      await screen.findByRole('img', { name: '서울 행정동 지도' }),
    ).toBeInTheDocument()

    await user.click(rail[0])
    await within(buildingRegion()).findByRole('list', {
      name: '건물 후보 목록',
    })

    const result = (await buildings.mock.results[0].value) as BuildingResult
    if (!result.ok) throw new Error('목업이 실패했다')

    const shown = result.dongs.find(
      (d) =>
        d.buildings.length &&
        screen.queryByRole('heading', {
          level: 4,
          name: new RegExp(d.buildings[0].name),
        }),
    )!

    const unlocated = shown.buildings.filter((b) => !b.location)
    expect(unlocated.length).toBeGreaterThan(1)

    await waitFor(() =>
      expect(addressSearch).toHaveBeenCalledTimes(unlocated.length),
    )

    const pins = await screen.findByRole('list', { name: '건물 핀' })
    const pin = await within(pins).findByRole('button', {
      name: `${unlocated[0].rank}위 ${unlocated[0].name}`,
    })

    expect(pin).toBeInTheDocument()
    expect(overlays).toHaveLength(0)

    await user.click(pin)
    expect(rowButton(new RegExp(unlocated[0].name))).toHaveAttribute(
      'aria-pressed',
      'true',
    )
  })
})
