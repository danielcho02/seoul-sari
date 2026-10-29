import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent, { type UserEvent } from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import geoRaw from '../public/data/adm_dong_20260701.geojson?raw'
import guRaw from '../public/data/gu_20260701.geojson?raw'
import subwayRaw from '../public/data/subway_osm.geojson?raw'
import App from './App'
import { createMockRecommend, mockClient, recommendNow, VALIDATION_ERROR_FIXTURE } from './api/mockClient'
import type { AreaClient, AreaRequest, RecommendAreas } from './api/types'
import { projectDongs, type DongCollection } from './lib/geo'
import { focusBox, routeFocusBox } from './lib/mapFocus'

const GEO = JSON.parse(geoRaw) as DongCollection & { attribution: string }
const MAP = projectDongs(GEO)

beforeEach(() => {
  window.history.replaceState(null, '')
  // 경계 파일은 실제 파일로, /health는 정상으로 답한다.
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
})

interface Persona {
  destination: string
  deposit: string
  rent: string
  commute: string
  preset: string
  band?: string
}

const P1: Persona = { destination: '서울대입구역 (2호선)', deposit: '1000', rent: '60', commute: '40', preset: '가격 우선' }
const P2: Persona = { destination: '강남역 (2호선·신분당선)', deposit: '3000', rent: '80', commute: '45', preset: '통근 우선', band: '33~60㎡' }
const P3: Persona = { destination: '광화문역 (5호선)', deposit: '2000', rent: '70', commute: '50', preset: '균형', band: '33㎡ 이하' }

async function fill(user: UserEvent, p: Persona) {
  await user.selectOptions(screen.getByRole('combobox', { name: '목적지' }), p.destination)
  for (const [name, value] of [
    ['최대 보증금 (만원)', p.deposit],
    ['최대 월세 (만원)', p.rent],
    ['최대 통근시간 (분)', p.commute],
  ]) {
    const box = screen.getByRole('textbox', { name })
    await user.clear(box)
    await user.type(box, value)
  }
  await user.click(screen.getByRole('radio', { name: p.preset }))
  if (p.band) {
    await user.click(screen.getByRole('button', { name: '더 보기' }))
    await user.click(screen.getByRole('radio', { name: p.band }))
  }
}

function setup(recommend: RecommendAreas = createMockRecommend(0), client: Partial<AreaClient> = {}) {
  const user = userEvent.setup()
  const { container } = render(<App client={{ ...mockClient, recommend, ...client }} />)
  return { user, container }
}

async function search(user: UserEvent, p: Persona) {
  await fill(user, p)
  await user.click(screen.getByRole('button', { name: '동네 찾기' }))
}

const stage = () => screen.getByRole('main')
const status = () => within(stage()).getByRole('status')
const railItems = async () => within(await screen.findByRole('list', { name: '추천 동 순위' })).getAllByRole('button')
const viewBox = () => screen.getByRole('img', { name: '서울 행정동 지도' }).getAttribute('viewBox')
const boxString = (b: number[]) => b.join(' ')
const railItem = (dong: string) =>
  within(screen.getByRole('list', { name: '추천 동 순위' })).getByRole('button', { name: new RegExp(`위 관악구 ${dong} `) })
const pin = (name: RegExp) => within(screen.getByRole('list', { name: '지도 핀' })).getByRole('button', { name })

describe('shell and input screen', () => {
  it('starts on the condition input with no map and the steps visible', () => {
    setup()
    // 로고 A(그림)는 보조기기에 숨기고, 이름은 화면 낭독기용 글자로 한 번만 읽힌다.
    const h1 = screen.getByRole('heading', { level: 1 })
    expect(h1).toHaveAccessibleName('서울살이 seoul-sari')
    expect(h1.querySelector('svg.logo')).toHaveAttribute('aria-hidden', 'true')
    expect(Array.from(h1.childNodes).filter((n) => n.nodeType === Node.TEXT_NODE && n.textContent?.trim())).toHaveLength(0)
    expect(screen.getByRole('heading', { name: '어디서 살까' })).toBeInTheDocument()
    expect(screen.getByRole('list', { name: '진행 단계' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: '동네 찾기' })).toBeInTheDocument()
    expect(screen.queryByRole('img', { name: '서울 행정동 지도' })).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: /건물 추천/ })).toBeDisabled()
  })

  it('keeps legal copy in one footer line, photo credits in a disclosure and opens the data guide', async () => {
    const { user } = setup(undefined, { isSample: false })
    expect(screen.queryByRole('note', { name: '예시 데이터' })).not.toBeInTheDocument()
    const footer = screen.getByRole('contentinfo')
    expect(within(footer).getByText('과거 실거래 기반 추정 시세(관리비 별도)')).toBeInTheDocument()
    expect(within(footer).getByText('통근시간은 지하철 기준')).toBeInTheDocument()
    expect(within(footer).getByText('사진 출처').closest('details')).not.toHaveAttribute('open')
    expect(within(footer).getByRole('list', { name: '사진 출처' })).toHaveTextContent('관악구: H. Y. Shin 000 · CC0 · 원본')
    expect(within(footer).getByRole('status')).toHaveTextContent(/API/)

    const opener = within(footer).getByRole('button', { name: '데이터 안내' })
    await user.click(opener)
    const guide = screen.getByRole('dialog', { name: '데이터 안내' })
    expect(guide).toHaveTextContent(GEO.attribution)
    // 지하철 노선·역은 OSM(ODbL) 개략도: 파일의 attribution 그대로와 저작권 안내 링크.
    expect(guide).toHaveTextContent((JSON.parse(subwayRaw) as { attribution: string }).attribution)
    expect(within(guide).getByRole('link', { name: 'OSM 저작권' })).toHaveAttribute('href', 'https://www.openstreetmap.org/copyright')
    expect(guide).toHaveTextContent('공공누리 제1유형')
    expect(guide).toHaveTextContent('서울 열린데이터광장 전월세가 정보')
    expect(guide).toHaveTextContent('치안')
    expect(guide).toHaveTextContent('16:10으로 자르고 WebP로 바꿨습니다')
    // 번들에 넣어 배포하는 글꼴(OFL-1.1)의 저작권·라이선스 고지.
    expect(guide).toHaveTextContent('Pretendard — Copyright (c) 2021 Kil Hyung-jin, with Reserved Font Name Pretendard.')
    expect(within(guide).getByRole('link', { name: 'SIL Open Font License 1.1' })).toHaveAttribute('href', 'https://openfontlicense.org')
    await user.keyboard('{Escape}')
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    expect(opener).toHaveFocus()
  })

  it('labels sample data everywhere and drops the real-transaction copy and rent sources', async () => {
    const { user } = setup()
    const note = screen.getByRole('note', { name: '예시 데이터' })
    expect(note).toHaveTextContent('예시 데이터 — 실제 시세 아님')
    const footer = screen.getByRole('contentinfo')
    expect(footer).not.toHaveTextContent('과거 실거래')
    expect(within(footer).getByText('통근시간은 지하철 기준')).toBeInTheDocument()

    await search(user, P1)
    await railItems()
    // 결과 화면에서도 같은 배너가 남는다.
    expect(screen.getByRole('note', { name: '예시 데이터' })).toBeInTheDocument()
    await user.click(within(stage()).getByRole('button', { name: '데이터 안내' }))
    const guide = screen.getByRole('dialog', { name: '데이터 안내' })
    expect(guide).not.toHaveTextContent('실거래')
    expect(guide).not.toHaveTextContent('열린데이터광장')
    expect(guide).not.toHaveTextContent('국토교통부')
    expect(guide).toHaveTextContent('예시 데이터')
    // 지도·글꼴·사진 저작권 고지는 그대로 둔다.
    expect(guide).toHaveTextContent(GEO.attribution)
    expect(within(guide).getByRole('link', { name: 'SIL Open Font License 1.1' })).toBeInTheDocument()
  })

  it('lets the skip link land on the focusable main area', () => {
    setup()
    expect(screen.getByRole('link', { name: '본문으로 건너뛰기' })).toHaveAttribute('href', '#main')
    expect(screen.getByRole('main')).toHaveAttribute('id', 'main')
    expect(screen.getByRole('main')).toHaveAttribute('tabindex', '-1')
  })

  it('returns to the input after a reload on the results and says so once', () => {
    window.history.replaceState({ seoulSari: 'results' }, '')
    setup()
    expect(screen.getByRole('heading', { name: '어디서 살까' })).toBeInTheDocument()
    expect(within(screen.getByRole('main')).getByRole('status')).toHaveTextContent('새로고침하면 처음부터 다시 입력해요')
    expect(window.history.state).toEqual({ seoulSari: 'input' })
  })
})

describe('results (personas on the mock API)', () => {
  it('renders P1 with a condition summary, ranked list and nine pins', async () => {
    const { user } = setup()
    await search(user, P1)

    const items = await railItems()
    expect(items).toHaveLength(9)
    expect(items[0]).toHaveAccessibleName('1위 관악구 낙성대동 월세 48만원, 통근 11분, 역 도보 7분')
    expect(screen.getByRole('button', { name: '조건 바꾸기: 서울대입구역 · 1000/60 · 40분 · 가격 우선' })).toBeInTheDocument()
    expect(status()).toHaveTextContent('후보 9곳 중 9곳')
    expect(screen.getByRole('heading', { name: /추천 동네 9곳/ })).toBeInTheDocument()
    expect(within(screen.getByRole('list', { name: '지도 핀' })).getAllByRole('button')).toHaveLength(9)
  })

  it('renders P2 through the 통근 우선 preset and 33–60㎡, then P3 after going back', async () => {
    const { user } = setup()
    await search(user, P2)
    expect((await railItems())[0]).toHaveAccessibleName('1위 서초구 양재1동 월세 78만원, 통근 9분, 역 도보 6분')

    await user.click(screen.getByRole('button', { name: '조건 입력으로' }))
    // 값은 메모리에 남아 있다.
    expect(await screen.findByRole('textbox', { name: '최대 월세 (만원)' })).toHaveValue('80')
    expect(screen.getByRole('combobox', { name: '목적지' })).toHaveDisplayValue('강남역 (2호선·신분당선)')
    await search(user, P3)
    expect(await railItems()).toHaveLength(10)
    // 광화문역 바로 옆 사직동이 걸어서 8분으로 1위다.
    expect((await railItems())[0]).toHaveAccessibleName(/^1위 종로구 사직동/)
    expect(status()).toHaveTextContent('후보 12곳 중 10곳')
  })

  it('opens the detail: gu photo with credit, four numbers, factors, data quality, collapsed 근거 and building slot', async () => {
    const { user } = setup()
    await search(user, P1)
    await railItems()
    await user.click(railItem('청룡동'))

    const detail = screen.getByRole('region', { name: '관악구 청룡동 상세' })
    expect(within(detail).getByRole('heading', { name: /청룡동/ })).toHaveFocus()
    expect(detail).toHaveTextContent('관악구 대표 사진 · H. Y. Shin 000 · CC0 · 원본')
    expect(detail).toHaveTextContent('월세52만')
    expect(detail).toHaveTextContent('보증금1,000만')
    expect(detail).toHaveTextContent('통근12분')
    expect(detail).toHaveTextContent('역 도보5분')
    // 목적지 역이 곧 가까운 역이라 걸어서만 간다.
    expect(within(detail).getByRole('list', { name: '경로' })).toHaveTextContent('걸어서 12분')
    expect(within(within(detail).getByRole('list', { name: '항목별 점수' })).getAllByRole('listitem').map((li) => li.textContent)).toEqual([
      '주거비72',
      '통근86',
      '역 접근성92',
      '생활편의88',
    ])
    expect(detail).toHaveTextContent('표본 812건 · 동 단위 값 · 2025-08~2026-07')
    expect(within(detail).getByText('근거').closest('details')).not.toHaveAttribute('open')
    expect(within(detail).getByRole('region', { name: '건물 후보' })).toHaveTextContent('준비 중')
  })

  it('shows the subway route of the chosen dong as a strip and on the map, ending at the destination pin', async () => {
    const { user, container } = setup()
    await search(user, P1)
    await user.click((await railItems())[0]) // 낙성대동
    const detail = screen.getByRole('region', { name: '관악구 낙성대동 상세' })
    const strip = within(detail).getByRole('list', { name: '경로' })
    expect(strip).toHaveTextContent('2호선')
    expect(strip).toHaveTextContent('낙성대 → 서울대입구')
    expect(detail).toHaveTextContent(/11분 · 환승 0/)
    await waitFor(() => expect(container.querySelector('g.route path.route-ride')).not.toBeNull())
    expect(container.querySelector('.dest')).toHaveTextContent('서울대입구역')
  })

  it('marks the gu fallback and the far-from-station note (partial data)', async () => {
    const { user } = setup()
    await search(user, P1)
    const item = (await railItems()).find((b) => b.textContent?.includes('난곡동'))!
    expect(item).toHaveTextContent('구 단위')
    await user.click(item)
    const detail = screen.getByRole('region', { name: '관악구 난곡동 상세' })
    expect(detail).toHaveTextContent('구 단위 값(대체)')
    expect(detail).toHaveTextContent('버스 이용 시 달라질 수 있음')
  })

  it('switches between list and map on mobile with a segmented control', async () => {
    const { user } = setup()
    await search(user, P1)
    const toggle = screen.getByRole('group', { name: '보기' })
    expect(within(toggle).getByRole('button', { name: '목록' })).toHaveAttribute('aria-pressed', 'true')
    expect(stage()).toHaveClass('view-list')
    await user.click(within(toggle).getByRole('button', { name: '지도' }))
    expect(stage()).toHaveClass('view-map')
  })
})

describe('results interaction', () => {
  it('selects an area from its map pin and zooms to it', async () => {
    const { user } = setup()
    await search(user, P1)
    await railItems()
    await user.click(pin(/^\d위 관악구 청룡동,/))
    expect(screen.getByRole('region', { name: '관악구 청룡동 상세' })).toBeInTheDocument()
    expect(railItem('청룡동')).toHaveAttribute('aria-pressed', 'true')
    // 청룡동은 서울대입구역까지 걸어서 간다: 동과 목적지(도보 경로)가 함께 들어오게 맞춘다.
    const [ox, oy] = MAP.byCode.get('1162059500')!.label
    const [dx, dy] = MAP.project(126.9527, 37.4812)
    const route: [number, number, number, number] = [Math.min(ox, dx), Math.min(oy, dy), Math.max(ox, dx) - Math.min(ox, dx), Math.max(oy, dy) - Math.min(oy, dy)]
    await waitFor(() => expect(viewBox()).toBe(boxString(routeFocusBox(MAP, '1162059500', route))))
  })

  it('fits the results on the map, and 전체 보기 shows the whole city', async () => {
    const { user } = setup()
    await search(user, P1)
    await railItems()
    expect(viewBox()).not.toBe(boxString([0, 0, MAP.width, MAP.height]))
    await user.click(screen.getByRole('button', { name: '전체 보기' }))
    expect(viewBox()).toBe(boxString([0, 0, MAP.width, MAP.height]))
  })

  it('sorts the list by score, rent or commute', async () => {
    const { user } = setup()
    await search(user, P1)
    await railItems()
    const sort = screen.getByRole('combobox', { name: '정렬' })
    expect(within(sort).getAllByRole('option').map((o) => o.textContent)).toEqual(['점수순', '월세 낮은순', '통근 짧은순'])
    await user.selectOptions(sort, '월세 낮은순')
    expect((await railItems())[0]).toHaveAccessibleName(/관악구 대학동 월세 40만원/)
    await user.selectOptions(sort, '통근 짧은순')
    expect((await railItems())[0]).toHaveAccessibleName(/관악구 낙성대동/)
  })

  it('re-runs the search when a condition changes in the summary sheet', async () => {
    const recommend = vi.fn(createMockRecommend(0))
    const { user } = setup(recommend)
    await search(user, P1)
    await railItems()

    const opener = screen.getByRole('button', { name: /^조건 바꾸기/ })
    await user.click(opener)
    const sheet = screen.getByRole('dialog', { name: '조건' })
    const rent = within(sheet).getByRole('textbox', { name: '최대 월세 (만원)' })
    await user.clear(rent)
    await user.type(rent, '45')
    await waitFor(() => expect(recommend).toHaveBeenCalledTimes(2))
    expect(recommend.mock.calls[1][0].budget.max_rent).toBe(45)
    expect(await railItems()).toHaveLength(3)

    await user.click(within(sheet).getByRole('button', { name: '결과 보기' }))
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: /^조건 바꾸기: 서울대입구역 · 1000\/45/ })).toBeInTheDocument()
  })

  it('asks the API again when the importance changes, so the cut to the top N follows the new weights', async () => {
    const recommend = vi.fn(createMockRecommend(0))
    const { user } = setup(recommend)
    await search(user, P1)
    await railItems()

    await user.click(screen.getByRole('button', { name: /^조건 바꾸기/ }))
    const sheet = screen.getByRole('dialog', { name: '조건' })
    await user.click(within(sheet).getByRole('button', { name: '직접 조절' }))
    for (const [name, value] of [
      ['주거비', 100],
      ['통근', 0],
      ['역 접근성', 0],
      ['생활편의', 0],
    ] as const)
      fireEvent.change(within(sheet).getByRole('slider', { name }), { target: { value: String(value) } })
    await waitFor(() => expect(recommend).toHaveBeenCalledTimes(2))
    expect(recommend.mock.calls[1][0].weights).toEqual({ cost: 100, commute: 0, station: 0, amenity: 0 })
    await waitFor(async () => expect((await railItems())[0]).toHaveAccessibleName(/^1위 관악구 대학동/))
  })

  it('keeps keyboard focus on the importance slider inside the sheet when the refetch lands', async () => {
    const recommend = vi.fn(createMockRecommend(0))
    const { user } = setup(recommend)
    await search(user, P1)
    await railItems()

    await user.click(screen.getByRole('button', { name: /^조건 바꾸기/ }))
    const sheet = screen.getByRole('dialog', { name: '조건' })
    await user.click(within(sheet).getByRole('button', { name: '직접 조절' }))
    const slider = within(sheet).getByRole('slider', { name: '통근' })
    slider.focus()
    fireEvent.change(slider, { target: { value: '60' } })
    await waitFor(() => expect(recommend).toHaveBeenCalledTimes(2))
    await waitFor(() => expect(status()).toHaveTextContent(/후보 \d+곳/))
    await new Promise((r) => setTimeout(r, 50))
    expect(slider).toHaveFocus()
    expect(screen.getByRole('dialog', { name: '조건' })).toBeInTheDocument()
  })

  it('says how many dongs were left out because their commute cannot be measured', async () => {
    const { user } = setup()
    await search(user, P1)
    // 목업 P1은 통근을 못 재는 동 1곳(강일동)을 뺀다.
    await waitFor(() => expect(status()).toHaveTextContent('통근을 잴 수 없는 동 1곳 제외'))
  })

  it('marks the detail panel as sample data too, next to the invented sample count', async () => {
    const { user } = setup()
    await search(user, P1)
    await user.click((await railItems())[0])
    const detail = screen.getByRole('region', { name: /상세$/ })
    expect(within(detail).getByText('예시 데이터')).toBeInTheDocument()
  })

  it('does not mark the detail panel when the data is real', async () => {
    const { user } = setup(undefined, { isSample: false })
    await search(user, P1)
    await user.click((await railItems())[0])
    expect(within(screen.getByRole('region', { name: /상세$/ })).queryByText('예시 데이터')).not.toBeInTheDocument()
  })

  it('says when the destination has no station nearby and every route is on foot', async () => {
    const far: RecommendAreas = async (req) => {
      const res = recommendNow(req)
      return res.success ? { ...res, meta: { ...res.meta, commute: { ...res.meta.commute, dest_far_from_station: true } } } : res
    }
    const { user } = setup(far)
    await search(user, P1)
    await waitFor(() => expect(status()).toHaveTextContent('목적지 1km 안에 역이 없어 걸어서 계산'))
  })

  it('shows unknown scores and amenity counts as a dash', async () => {
    const unknown: RecommendAreas = async (req) => {
      const res = recommendNow(req)
      if (!res.success) return res
      const [first, ...rest] = res.data.areas
      const area = { ...first, breakdown: { ...first.breakdown, station: null }, amenity: { ...first.amenity, cafe: null } }
      return { ...res, data: { areas: [area, ...rest] } }
    }
    const { user } = setup(unknown)
    await search(user, P1)
    await user.click((await railItems())[0])
    const detail = screen.getByRole('region', { name: /상세$/ })
    expect(within(within(detail).getByRole('list', { name: '항목별 점수' })).getAllByRole('listitem')[2]).toHaveTextContent('역 접근성—')
    expect(detail).toHaveTextContent('카페 —')
  })

  it('zooms level by level from the location line; Escape returns to the whole city', async () => {
    const { user } = setup()
    await search(user, P1)
    await user.click((await railItems())[0]) // 낙성대동
    const where = screen.getByRole('group', { name: '지도 범위' })
    expect(within(where).getAllByRole('button').map((b) => b.textContent)).toEqual(['시서울특별시', '구관악구', '동낙성대동', '역낙성대역'])

    const gu = within(where).getByRole('button', { name: '관악구' })
    act(() => gu.focus())
    expect(viewBox()).toBe(boxString(focusBox(MAP, { level: 'gu', sgg: '11620' })))
    await user.click(gu)
    expect(gu).toHaveAttribute('aria-pressed', 'true')
    await user.click(within(where).getByRole('button', { name: '낙성대역' }))
    expect(viewBox()).toBe(boxString(focusBox(MAP, { level: 'station', lat: 37.4769, lng: 126.9637 })))

    await user.keyboard('{Escape}')
    expect(viewBox()).toBe(boxString([0, 0, MAP.width, MAP.height]))
    expect(screen.getByRole('region', { name: '관악구 낙성대동 상세' })).toBeInTheDocument()
    await user.click(within(where).getByRole('button', { name: '서울특별시' }))
    await user.keyboard('{Escape}')
    await waitFor(() => expect(screen.queryByRole('region', { name: /상세/ })).not.toBeInTheDocument())
  })

  it('keeps focus on the newly chosen area when switching panels, and returns there on close', async () => {
    const { user } = setup()
    await search(user, P1)
    const [a] = await railItems()
    const b = railItem('청룡동')
    await user.click(a)
    await user.click(b)
    expect(screen.getByRole('region', { name: '관악구 청룡동 상세' })).toBeInTheDocument()
    await user.keyboard('{Escape}')
    await waitFor(() => expect(b).toHaveFocus())
  })

  it('does not zoom the map when a list item only receives keyboard focus', async () => {
    const { user } = setup()
    await search(user, P1)
    const before = viewBox()
    const first = (await railItems())[0]
    act(() => first.focus())
    expect(viewBox()).toBe(before)
    await user.hover(first)
    expect(viewBox()).toBe(boxString(focusBox(MAP, { level: 'dong', code: '1162058500' })))
  })

  it('uses browser back for detail → results → input without putting the destination in the URL or history', async () => {
    const startUrl = window.location.href
    const { user } = setup()
    await search(user, P1)
    await user.click((await railItems())[0])
    expect(window.history.state).toEqual({ seoulSari: 'detail' })

    act(() => window.history.back())
    await waitFor(() => expect(screen.queryByRole('region', { name: /상세/ })).not.toBeInTheDocument())
    expect(window.history.state).toEqual({ seoulSari: 'results' })
    act(() => window.history.back())
    expect(await screen.findByRole('heading', { name: '어디서 살까' })).toBeInTheDocument()
    expect(window.location.href).toBe(startUrl)
    expect(window.location.href).not.toMatch(/37\.|126\.|%EC|서울대/)
  })
})

describe('request states', () => {
  it('shows a skeleton list and a dimmed map while loading and blocks double submit', async () => {
    const pending = vi.fn<RecommendAreas>(() => new Promise(() => {}))
    const { user } = setup(pending)
    await search(user, P1)
    expect(status()).toHaveTextContent('계산 중…')
    expect(stage()).toHaveClass('is-loading')
    expect(stage().querySelector('.rail-skeleton')).not.toBeNull()
    expect(pending).toHaveBeenCalledTimes(1)
  })

  it('shows the envelope error in one line and retries the same request', async () => {
    const failing = vi.fn<RecommendAreas>(async () => VALIDATION_ERROR_FIXTURE)
    const { user } = setup(failing)
    await search(user, P1)
    const alert = await within(stage()).findByRole('alert')
    expect(alert).toHaveTextContent(VALIDATION_ERROR_FIXTURE.error.message)
    expect(alert).toHaveTextContent('목적지')
    await user.click(within(alert).getByRole('button', { name: '다시 시도' }))
    expect(failing).toHaveBeenCalledTimes(2)
    expect(failing.mock.calls[1][0]).toEqual(failing.mock.calls[0][0])
  })

  it('shows a network failure without crashing', async () => {
    const { user } = setup(async () => {
      throw new TypeError('Failed to fetch')
    })
    await search(user, P1)
    expect(await within(stage()).findByRole('alert')).toHaveTextContent('Failed to fetch')
  })

  it('names the binding constraint and offers one-tap relaxations with candidate counts', async () => {
    const recommend = vi.fn(createMockRecommend(0))
    const { user } = setup(recommend)
    await search(user, { ...P1, commute: '10' })

    await waitFor(() => expect(status()).toHaveTextContent('통근시간 안 동네가 없어요'))
    const relax = screen.getByRole('group', { name: '조건 넓히기' })
    await waitFor(() =>
      expect(within(relax).getAllByRole('button').map((b) => b.textContent)).toEqual(['월세 +10만 · 통근 +10분 → 6곳', '통근 +10분 → 5곳']),
    )
    await user.click(within(relax).getByRole('button', { name: '통근 +10분 → 5곳' }))
    expect(await railItems()).toHaveLength(5)
    expect(recommend.mock.calls.at(-1)![0].max_commute_min).toBe(20)
    expect(screen.getByRole('button', { name: /^조건 바꾸기: .* · 20분/ })).toBeInTheDocument()
  })

  it('offers 조건 바꾸기 when no relaxation would help', async () => {
    const { user } = setup()
    await search(user, { ...P1, deposit: '0', rent: '10', commute: '10' })
    await waitFor(() => expect(status()).toHaveTextContent('예산과 통근을 함께 맞는 동네가 없어요'))
    await user.click(await within(screen.getByRole('group', { name: '조건 넓히기' })).findByRole('button', { name: '조건 바꾸기' }))
    expect(screen.getByRole('dialog', { name: '조건' })).toBeInTheDocument()
  })

  it('counts relaxations through the same client that returned the results', async () => {
    const countCandidates = vi.fn(async () => 42)
    const { user } = setup(undefined, { countCandidates })
    await search(user, { ...P1, commute: '10' })
    const relax = await screen.findByRole('group', { name: '조건 넓히기' })
    expect(countCandidates).toHaveBeenCalled()
    await waitFor(() => expect(within(relax).getAllByRole('button')[0]).toHaveTextContent('→ 42곳'))
  })

  it('hides the relaxation chips whose count failed, and never shows a made-up count', async () => {
    const countCandidates = vi.fn(async () => {
      throw new Error('503')
    })
    const { user } = setup(undefined, { countCandidates })
    await search(user, { ...P1, commute: '10' })
    await waitFor(() => expect(countCandidates).toHaveBeenCalled())
    const relax = await screen.findByRole('group', { name: '조건 넓히기' })
    await waitFor(() => expect(within(relax).getByRole('button', { name: '조건 바꾸기' })).toBeInTheDocument())
    expect(relax).not.toHaveTextContent('→')
  })

  // 후보 수를 손으로 풀어 주는 countCandidates. 부를 때마다 요청·신호·풀기 함수를 남긴다.
  function deferredCount() {
    const calls: { request: AreaRequest; signal?: AbortSignal; resolve: (n: number) => void }[] = []
    const countCandidates = vi.fn(
      (request: AreaRequest, signal?: AbortSignal) => new Promise<number>((resolve) => calls.push({ request, signal, resolve })),
    )
    return { calls, countCandidates }
  }

  it('counts the chips once per landed result, not on every edit in the sheet', async () => {
    const recommend = vi.fn(createMockRecommend(0))
    const countCandidates = vi.fn<AreaClient['countCandidates']>(async () => 7)
    const { user } = setup(recommend, { countCandidates })
    await search(user, { ...P1, commute: '10' })
    await waitFor(() => expect(countCandidates).toHaveBeenCalled())
    const perResult = countCandidates.mock.calls.length

    await user.click(screen.getByRole('button', { name: /^조건 바꾸기: / }))
    const sheet = screen.getByRole('dialog', { name: '조건' })
    const rent = within(sheet).getByRole('textbox', { name: '최대 월세 (만원)' })
    await user.clear(rent)
    await user.type(rent, '61')
    // 타자 사이(디바운스 전)에는 세지 않는다. 새 결과가 오면 그 결과로 한 번 센다.
    await waitFor(() => expect(recommend).toHaveBeenCalledTimes(2))
    await waitFor(() => expect(countCandidates).toHaveBeenCalledTimes(perResult * 2))
    await new Promise((r) => setTimeout(r, 50))
    expect(countCandidates).toHaveBeenCalledTimes(perResult * 2)
    // 센 조건은 결과를 낸 요청(월세 61)에서 넓힌 것이다.
    expect(countCandidates.mock.calls.at(-1)![0].budget.max_rent).toBeGreaterThanOrEqual(61)
  })

  it('drops chips counted for an older result and aborts their counts', async () => {
    const recommend = vi.fn(createMockRecommend(0))
    const { calls, countCandidates } = deferredCount()
    const { user } = setup(recommend, { countCandidates })
    await search(user, { ...P1, commute: '10' })
    await waitFor(() => expect(calls.length).toBeGreaterThan(0))
    const first = [...calls]

    // 첫 묶음을 풀기 전에 조건을 바꿔 새 결과를 받는다.
    await user.click(screen.getByRole('button', { name: /^조건 바꾸기: / }))
    const sheet = screen.getByRole('dialog', { name: '조건' })
    const rent = within(sheet).getByRole('textbox', { name: '최대 월세 (만원)' })
    await user.clear(rent)
    await user.type(rent, '61')
    await waitFor(() => expect(recommend).toHaveBeenCalledTimes(2))
    await waitFor(() => expect(calls.length).toBeGreaterThan(first.length))
    for (const c of first) expect(c.signal?.aborted).toBe(true)

    await act(async () => first.forEach((c) => c.resolve(99)))
    await new Promise((r) => setTimeout(r, 50))
    expect(screen.queryByText(/99곳/)).not.toBeInTheDocument()

    await act(async () => calls.slice(first.length).forEach((c) => c.resolve(5)))
    await waitFor(() => expect(within(screen.getByRole('group', { name: '조건 넓히기' })).getAllByRole('button')[0]).toHaveTextContent('→ 5곳'))
    expect(screen.queryByText(/99곳/)).not.toBeInTheDocument()
  })

  it('does not drop keyboard focus to the page when the chips arrive in the empty state', async () => {
    const { calls, countCandidates } = deferredCount()
    const { user } = setup(undefined, { countCandidates })
    await search(user, { ...P1, commute: '10' })
    await waitFor(() => expect(calls.length).toBeGreaterThan(0))
    const relax = screen.getByRole('group', { name: '조건 넓히기' })
    // 세는 동안에는 사라질 버튼이 없어야 한다. 초점은 결과 제목에 두고, 칩이 와도 그대로인지 본다.
    expect(within(relax).queryByRole('button')).not.toBeInTheDocument()
    const heading = screen.getByRole('heading', { level: 2 })
    heading.focus()
    await act(async () => calls.forEach((c) => c.resolve(7)))
    await waitFor(() => expect(within(relax).getAllByRole('button')[0]).toHaveTextContent('→ 7곳'))
    expect(document.activeElement).toBe(heading)
  })

  it('shows 조건 바꾸기 only after the counts settle with no chip', async () => {
    const { calls, countCandidates } = deferredCount()
    const { user } = setup(undefined, { countCandidates })
    await search(user, { ...P1, commute: '10' })
    await waitFor(() => expect(calls.length).toBeGreaterThan(0))
    const relax = screen.getByRole('group', { name: '조건 넓히기' })
    expect(within(relax).queryByRole('button', { name: '조건 바꾸기' })).not.toBeInTheDocument()
    await act(async () => calls.forEach((c) => c.resolve(0)))
    expect(await within(relax).findByRole('button', { name: '조건 바꾸기' })).toBeInTheDocument()
  })

  it('treats a failure inside the relaxation step as no chips and offers 조건 바꾸기', async () => {
    const countCandidates = vi.fn<AreaClient['countCandidates']>(() => {
      throw new Error('동기 오류')
    })
    const { user } = setup(undefined, { countCandidates })
    await search(user, { ...P1, commute: '10' })
    const relax = await screen.findByRole('group', { name: '조건 넓히기' })
    expect(await within(relax).findByRole('button', { name: '조건 바꾸기' })).toBeInTheDocument()
    expect(relax).not.toHaveTextContent('→')
  })

  it('shows the same suggestions under a short list (1–2 areas)', async () => {
    const { user } = setup()
    await search(user, { ...P1, rent: '42' })
    expect(await railItems()).toHaveLength(2)
    await waitFor(() =>
      expect(within(screen.getByRole('group', { name: '조건 넓히기' })).getAllByRole('button')[0]).toHaveTextContent('월세 +10만 → 7곳'),
    )
  })
})

describe('keyboard flow', () => {
  it('goes from the input to the results, a map pin, the detail and back', async () => {
    const { user } = setup()
    const destination = screen.getByRole('combobox', { name: '목적지' })
    destination.focus()
    await user.selectOptions(destination, P1.destination)
    await user.tab()
    expect(screen.getByRole('textbox', { name: '최대 보증금 (만원)' })).toHaveFocus()
    await user.keyboard('{Enter}')

    await railItems()
    expect(screen.getByRole('heading', { name: /추천 동네/ })).toHaveFocus()
    await user.tab()
    expect(screen.getByRole('combobox', { name: '정렬' })).toHaveFocus()
    await user.tab()
    const first = pin(/^1위 관악구 낙성대동,/)
    expect(first).toHaveFocus()
    await user.keyboard('{Enter}')
    expect(within(screen.getByRole('region', { name: '관악구 낙성대동 상세' })).getByRole('heading', { name: /낙성대동/ })).toHaveFocus()
    await user.keyboard('{Escape}')
    await waitFor(() => expect(first).toHaveFocus())
  })
})
