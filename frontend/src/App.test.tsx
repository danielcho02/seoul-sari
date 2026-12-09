import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent, { type UserEvent } from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import geoRaw from '../public/data/adm_dong_20260701.geojson?raw'
import guRaw from '../public/data/gu_20260701.geojson?raw'
import subwayRaw from '../public/data/subway_osm.geojson?raw'
import App from './App'
import { fromEnvelope } from './api/envelope'
import { createHttpClient } from './api/httpClient'
import { createMockRecommend, createMockRecommendBuildings, mockClient, recommendNow, VALIDATION_ERROR_FIXTURE } from './api/mockClient'
import type { AreaClient, AreaRequest, AreaResponse, RecommendAreas } from './api/types'
import { SERVER_FIELD_ERROR } from './lib/form'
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
    expect(screen.queryByRole('button', { name: /건물 추천/ })).toBeNull()
  })

  it('keeps legal copy in one footer line, one link to the photo credits page and opens the data guide', async () => {
    const { user } = setup(undefined, { isSample: false })
    expect(screen.queryByRole('note', { name: '예시 데이터' })).not.toBeInTheDocument()
    const footer = screen.getByRole('contentinfo')
    expect(within(footer).getByText('과거 실거래 기반 추정 시세(관리비 별도)')).toBeInTheDocument()
    expect(within(footer).getByText('통근시간은 지하철 기준')).toBeInTheDocument()
    // 사진 450장 가까이의 출처는 별도 페이지(credits.html)에 둔다. 바닥글에는 링크 하나만.
    // 새 탭으로 열린다는 것은 화면 읽기 프로그램에만 알린다(보이는 글은 "사진 출처" 하나).
    const creditsLink = within(footer).getByRole('link', { name: '사진 출처 (새 탭에서 열림)' })
    expect(creditsLink).toHaveTextContent(/^사진 출처 \(새 탭에서 열림\)$/)
    expect(creditsLink.querySelector('.sr-only')).toHaveTextContent('(새 탭에서 열림)')
    expect(creditsLink).toHaveAttribute('href', '/credits.html')
    // 새 탭으로 연다. 같은 탭이면 검색 결과(메모리에만 있음)를 잃는다.
    expect(creditsLink).toHaveAttribute('target', '_blank')
    expect(creditsLink).toHaveAttribute('rel', 'noopener noreferrer')
    expect(footer.querySelector('details')).toBeNull()
    expect(within(footer).queryByRole('list')).not.toBeInTheDocument()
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
    expect(guide).toHaveTextContent('아파트 좌표 출처')
    expect(within(guide).getByRole('link', { name: '도로명주소 건물DB (새 탭에서 열림)' })).toBeInTheDocument()
    expect(guide).not.toHaveTextContent('GIS건물통합정보')
    expect(guide).toHaveTextContent('안심 · 방범시설')
    expect(guide).toHaveTextContent(/대리지표.*시설 5곳.*독립 자료와의 좌표 대조가 아직 끝나지 않았습니다/)
    // 이미 16:10인 원본은 자르지 않는다(R1-15).
    expect(guide).toHaveTextContent('필요하면 16:10으로 자르고 WebP로 바꿨습니다')
    // 상세 사진은 그 동의 사진이다(구 사진으로 대신하지 않는다). 목록 대신 출처 페이지 링크.
    expect(guide).not.toHaveTextContent('구를 대표하는')
    expect(within(guide).getByRole('link', { name: '사진 출처 (새 탭에서 열림)' })).toHaveAttribute('href', '/credits.html')
    expect(within(guide).getByRole('link', { name: '사진 출처 (새 탭에서 열림)' })).toHaveAttribute('target', '_blank')
    expect(within(guide).queryByRole('list')).not.toBeInTheDocument()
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
    expect(guide).not.toHaveTextContent('아파트 좌표 출처')
    expect(guide).not.toHaveTextContent('국토교통부')
    expect(guide).not.toHaveTextContent('전월세전환율')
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
  it('renders P1 with a formatted condition summary, ranked list and nine pins', async () => {
    const { user } = setup()
    await search(user, { ...P1, deposit: '1,000' })

    const items = await railItems()
    expect(items).toHaveLength(9)
    expect(items[0]).toHaveAccessibleName('1위 관악구 낙성대동 월세 48만원, 통근 11분, 역 도보 7분')
    expect(screen.getByRole('button', { name: '조건 바꾸기: 서울대입구역 · 보증금 1,000만 · 월세 60만 · 40분' })).toBeInTheDocument()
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

  it('shows the recommendation template while explanations load and replaces only the generated area', async () => {
    let finish!: (texts: Map<string, string>) => void
    const explainAreas = vi.fn<NonNullable<AreaClient['explainAreas']>>(
      () => new Promise((resolve) => { finish = resolve }),
    )
    const { user } = setup(undefined, { isSample: false, explainAreas })
    await search(user, P1)
    const cards = await railItems()
    await user.click(cards[0])
    const [areas] = explainAreas.mock.calls[0]
    await user.click(screen.getByText('근거', { selector: 'summary' }))
    expect(screen.getByText(areas[0].reason.text)).toBeVisible()
    await act(async () => finish(new Map([[areas[0].adm_cd10, '새 추천 이유 문장입니다.']])))
    expect(screen.getByText('새 추천 이유 문장입니다.')).toBeVisible()
    expect(screen.getByText(/Claude가 작성한 설명/)).toBeVisible()
    expect(screen.queryByText(areas[0].reason.text)).not.toBeInTheDocument()
    await user.click(cards[1])
    expect(screen.getByText(areas[1].reason.text)).toBeInTheDocument()
    expect(screen.queryByText(/Claude가 작성한 설명/)).not.toBeInTheDocument()
    expect(explainAreas).toHaveBeenCalledTimes(1)
  })

  it('opens the detail: own dong photo, four numbers, factors, data quality, collapsed 근거 and building slot', async () => {
    const { user } = setup()
    await search(user, P1)
    await railItems()
    await user.click(railItem('청룡동'))

    const detail = screen.getByRole('region', { name: '관악구 청룡동 상세' })
    expect(within(detail).getByRole('heading', { name: /청룡동/ })).toHaveFocus()
    // 사용자 결정(2026-11-06): 사진 밑 문구는 두지 않는다. 저작자·라이선스는 사진 출처 페이지에 있다.
    expect(detail.querySelector('figcaption')).toBeNull()
    // 청룡동 사진은 2차(2026-11-09)에 생겼다. 구 사진이 아니라 그 동 사진을 보인다. 사진 없는 동의 실루엣은 dongPhoto.test.tsx가 본다.
    expect(detail.querySelector('.detail-media img')?.getAttribute('src')).toMatch(/\/media\/dong\/1162059500\.webp$/)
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
    // S6b: 자리표시(준비 중) 대신 건물 후보 목록이 온다.
    const buildings = within(detail).getByRole('region', { name: '건물 후보' })
    expect(buildings).not.toHaveTextContent('준비 중')
    expect(await within(buildings).findByRole('list', { name: '건물 후보 목록' })).toBeInTheDocument()
  })

  it('shows no text under the detail photo; credits live on the 사진 출처 page (사용자 결정)', async () => {
    const { user } = setup()
    await search(user, P3)
    await user.click((await railItems())[0])
    const detail = screen.getByRole('region', { name: /상세$/ })
    // 사진 밑은 비우고, 저작자·라이선스·원본·손질 내역은 출처 페이지(credits.html)에 둔다.
    expect(detail.querySelector('figcaption')).toBeNull()
    expect(detail).not.toHaveTextContent(/CC BY|원본/)
    expect(within(screen.getByRole('contentinfo')).getByRole('link', { name: '사진 출처 (새 탭에서 열림)' })).toHaveAttribute('href', '/credits.html')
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

  it('shows the map when a level on the location line is chosen from the list, and keeps the list scroll (browser QA F2)', async () => {
    // 브라우저 QA(375×812): 목록 화면에서 위치 줄을 누르면 보이지 않는 지도만 움직였다(결정 D2: 지도 탭으로 바꾼다).
    const scrollTo = vi.fn()
    vi.stubGlobal('scrollTo', scrollTo)
    const { user } = setup()
    await search(user, P1)
    Object.defineProperty(window, 'scrollY', { value: 640, configurable: true })
    await user.click((await railItems())[0])
    const level = within(screen.getByRole('group', { name: '지도 범위' })).getByRole('button', { name: '관악구' })
    await user.click(level)
    expect(stage()).toHaveClass('view-map')
    expect(level).toHaveFocus()
    await user.click(within(screen.getByRole('group', { name: '보기' })).getByRole('button', { name: '목록' }))
    expect(stage()).toHaveClass('view-list')
    await waitFor(() => expect(scrollTo).toHaveBeenCalledWith(0, 640))
    Object.defineProperty(window, 'scrollY', { value: 0, configurable: true })
  })

  it('keeps the list when Escape on the location line returns to the whole city (santa round 3)', async () => {
    const { user } = setup()
    await search(user, P1)
    await user.click((await railItems())[0])
    within(screen.getByRole('group', { name: '지도 범위' })).getByRole('button', { name: '관악구' }).focus()
    await user.keyboard('{Escape}')
    expect(within(screen.getByRole('group', { name: '지도 범위' })).getByRole('button', { name: /서울특별시/ })).toHaveAttribute('aria-pressed', 'true')
    expect(stage()).toHaveClass('view-list')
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
    expect(screen.getByRole('button', { name: /보증금 1,000만 · 월세 60만/, hidden: true })).toBeInTheDocument()
    await user.type(rent, '45')
    await waitFor(() => expect(recommend).toHaveBeenCalledTimes(2))
    expect(recommend.mock.calls[1][0].budget.max_rent).toBe(45)
    expect(await railItems()).toHaveLength(3)

    await user.click(within(sheet).getByRole('button', { name: '결과 보기' }))
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: /^조건 바꾸기: 서울대입구역 · 보증금 1,000만 · 월세 45만/ })).toBeInTheDocument()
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

  it.each([
    { as_of: '2026-09', rate_pct: 4.63, stale: false },
    { as_of: '2026-09', rate_pct: 4.63, stale: true },
      { as_of: '2026-08', rate_pct: 5.5, stale: true },
    { as_of: null, rate_pct: null, stale: true },
  ])('describes the live conversion rate from API metadata (%j)', async (rate) => {
    const recommend: RecommendAreas = async (req) => {
      const res = recommendNow(req)
      if (!res.success) return fromEnvelope(422, res)
      return fromEnvelope(200, {
        ...res,
        meta: { ...res.meta, sources: { ...res.meta.sources, conversion_rate: rate } },
      })
    }
    const { user } = setup(recommend, { isSample: false })
    await search(user, P1)
    await railItems()
    await user.click(within(stage()).getByRole('button', { name: '데이터 안내' }))
    const guide = screen.getByRole('dialog', { name: '데이터 안내' })

    if (rate.as_of === null) {
      expect(guide).toHaveTextContent('전월세전환율 자료가 없습니다.')
      expect(guide).not.toHaveTextContent('A_2024_00160')
    } else {
        expect(guide).toHaveTextContent(`현재 응답: ${rate.as_of} 기준 ${rate.rate_pct}%`)
        expect(guide).toHaveTextContent('적용 기준은')
      expect(guide).toHaveTextContent('연립·다세대(A_2024_00160)')
      expect(guide).toHaveTextContent('모든 주거유형의 공통 대리값')
      expect(guide).toHaveTextContent('33㎡ 이하에는 원천 통계의 30㎡ 이하 요율')
      expect(guide.textContent?.includes('이전 기준월 값 사용')).toBe(rate.stale)
    }
  })

  it('says when the destination has no station nearby and every route is on foot', async () => {
    const far: RecommendAreas = async (req) => {
      const res = recommendNow(req)
      return fromEnvelope(200, res.success ? { ...res, meta: { ...res.meta, commute: { ...res.meta.commute, dest_far_from_station: true } } } : res)
    }
    const { user } = setup(far)
    await search(user, P1)
    await waitFor(() => expect(status()).toHaveTextContent('목적지 1km 안에 역이 없어 걸어서 계산'))
  })

  it('shows unknown scores and amenity counts as a dash', async () => {
    const scoreNote = '교통 점수 자료가 없어 총점에서 중간값(50)으로 계산했습니다.'
    const unknown: RecommendAreas = async (req) => {
      const res = recommendNow(req)
      if (!res.success) return fromEnvelope(422, res)
      const [first, ...rest] = res.data.areas
      const area = {
        ...first, breakdown: { ...first.breakdown, station: null }, amenity: { ...first.amenity, cafe: null },
        reason: { ...first.reason, text: `${first.reason.text} ${scoreNote}` },
      }
      return fromEnvelope(200, { ...res, data: { areas: [area, ...rest] } })
    }
    const fetch = vi.fn(async (_url: string, init: RequestInit) => {
      const request: { items: { id: string }[] } = JSON.parse(init.body as string)
      const items = request.items.map(({ id }) => ({ id, source: 'llm', text: '생성된 근거입니다.' }))
      return Response.json({ success: true, data: { items }, error: null, meta: null })
    })
    const { explainAreas } = createHttpClient({ explanationsEnabled: true, fetch })
    const { user } = setup(unknown, { isSample: false, explainAreas })
    await search(user, P1)
    await user.click((await railItems())[0])
    const detail = screen.getByRole('region', { name: /상세$/ })
    expect(within(within(detail).getByRole('list', { name: '항목별 점수' })).getAllByRole('listitem')[2]).toHaveTextContent('역 접근성—')
    expect(detail).toHaveTextContent('카페 —')
    await user.click(within(detail).getByText('근거', { selector: 'summary' }))
    expect(fetch).toHaveBeenCalledTimes(1)
    expect(within(detail).getByText(/교통 점수 자료가 없어/)).toBeVisible()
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
    const failing = vi.fn<RecommendAreas>(async () => fromEnvelope(422, VALIDATION_ERROR_FIXTURE))
    const { user } = setup(failing)
    await search(user, P1)
    const alert = await within(stage()).findByRole('alert')
    expect(alert).toHaveTextContent(VALIDATION_ERROR_FIXTURE.error.message)
    expect(alert).toHaveTextContent('목적지')
    await user.click(within(stage()).getByRole('button', { name: '다시 시도' }))
    expect(failing).toHaveBeenCalledTimes(2)
    expect(failing.mock.calls[1][0]).toEqual(failing.mock.calls[0][0])
  })

  it('shows a network failure without crashing', async () => {
    const { user } = setup(async () => {
      throw new TypeError('Failed to fetch')
    })
    await search(user, P1)
    const alert = await within(stage()).findByRole('alert')
    expect(alert).toHaveTextContent('연결하지 못했어요')
    // 예외 메시지(브라우저마다 다르고 URL이 섞일 수 있다)는 화면에 옮기지 않는다.
    expect(alert).not.toHaveTextContent('Failed to fetch')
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

  it('returns to an invalid draft build year before applying an existing relaxation chip', async () => {
    const recommend = vi.fn(createMockRecommend(0))
    const recommendBuildings = vi.fn(createMockRecommendBuildings(0))
    const { user } = setup(recommend, { recommendBuildings })
    await search(user, { ...P1, rent: '42' })
    const chip = await within(await screen.findByRole('group', { name: '조건 넓히기' }))
      .findByRole('button', { name: /^월세 \+10만 → 7곳/ })
    await user.click(screen.getByRole('button', { name: /^조건 바꾸기: / }))
    const sheet = within(screen.getByRole('dialog', { name: '조건' }))
    await user.click(sheet.getByRole('button', { name: '더 보기' }))
    await user.type(sheet.getByRole('textbox', { name: /최소 건축연도/ }), '1899')
    await user.click(sheet.getByRole('button', { name: '닫기' }))
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
    await user.click(chip)

    const reopened = within(screen.getByRole('dialog', { name: '조건' }))
    const year = reopened.getByRole('textbox', { name: /최소 건축연도/ })
    expect(year).toHaveValue('1899')
    expect(year).toHaveFocus()
    expect(year).toHaveAccessibleDescription(/1900~/)
    expect(recommend).toHaveBeenCalledTimes(1)
    expect(recommendBuildings).not.toHaveBeenCalled()

    await user.clear(year)
    await user.type(year, '2010')
    await user.click(reopened.getByRole('button', { name: '결과 보기' }))
    await user.click(chip)
    const rail = await railItems()
    expect(rail).toHaveLength(7)
    await user.click(rail[0])
    await waitFor(() => expect(recommendBuildings).toHaveBeenCalledTimes(1))
    expect(recommendBuildings.mock.calls[0][0]).toMatchObject({ min_build_year: 2010, budget: { max_rent: 52 } })
    expect(recommend).toHaveBeenCalledTimes(2)
  })

  it('keeps a build year changed after the search when a relaxation chip is applied', async () => {
    const { user } = setup()
    await search(user, { ...P1, rent: '42' })
    await waitFor(() => expect(within(screen.getByRole('group', { name: '조건 넓히기' })).getAllByRole('button')[0]).toHaveTextContent('→ 7곳'))
    // 건축연도만 바꾸면 지역을 다시 찾지 않는다. 칩은 그 전에 센 것이다.
    await user.click(screen.getByRole('button', { name: /^조건 바꾸기: / }))
    let sheet = screen.getByRole('dialog', { name: '조건' })
    await user.click(within(sheet).getByRole('button', { name: '더 보기' }))
    await user.type(within(sheet).getByRole('textbox', { name: '최소 건축연도 (년 이후)' }), '2010')
    await user.click(within(sheet).getByRole('button', { name: '결과 보기' }))
    await user.click(within(screen.getByRole('group', { name: '조건 넓히기' })).getByRole('button', { name: /^월세 \+10만 → 7곳/ }))
    expect(await railItems()).toHaveLength(7)
    await user.click(screen.getByRole('button', { name: /^조건 바꾸기: / }))
    sheet = screen.getByRole('dialog', { name: '조건' })
    const more = within(sheet).queryByRole('button', { name: '더 보기' })
    if (more?.getAttribute('aria-expanded') !== 'true' && more) await user.click(more)
    expect(within(sheet).getByRole('textbox', { name: '최소 건축연도 (년 이후)' })).toHaveValue('2010')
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
    // 지도 자체가 한 번 Tab에 걸린다(방향키로 이동, +/−로 확대). 그다음이 핀이다.
    await user.tab()
    expect(screen.getByRole('region', { name: '지도' })).toHaveFocus()
    await user.tab()
    const first = pin(/^1위 관악구 낙성대동,/)
    expect(first).toHaveFocus()
    await user.keyboard('{Enter}')
    expect(within(screen.getByRole('region', { name: '관악구 낙성대동 상세' })).getByRole('heading', { name: /낙성대동/ })).toHaveFocus()
    await user.keyboard('{Escape}')
    await waitFor(() => expect(first).toHaveFocus())
  })
})

// S5b: 실제 API 클라이언트(createHttpClient)로 화면 전체를 돌린다. API 응답은 fetch 스텁이 계약 모양으로 돌려준다.
describe('live API client', () => {
  const AREAS = '/v1/recommendations/areas'
  const TEST_TIMEOUT_MS = 50
  type ApiFetch = (url: string, init: RequestInit) => Promise<Response>

  // 페르소나 응답은 목업 계산(계약 검사를 통과한 본문)을 그대로 JSON으로 돌려준다.
  const answer: ApiFetch = async (_url, init) => {
    const body = recommendNow(JSON.parse(init.body as string) as AreaRequest)
    return Response.json(body, { status: body.success ? 200 : 422 })
  }
  const errorBody = (code: string, message: string, fields: string[] = []): AreaResponse =>
    ({ success: false, data: null, error: { code, message, fields }, meta: null }) as AreaResponse
  const hanging: ApiFetch = (_url, init) =>
    new Promise((_, reject) => init.signal?.addEventListener('abort', () => reject(init.signal!.reason)))

  function live(...impls: ApiFetch[]) {
    // 차례대로 하나씩 쓰고, 다 쓰면 정상 응답을 돌려준다.
    const apiFetch = vi.fn<ApiFetch>((url, init) => (impls.shift() ?? answer)(url, init))
    const user = userEvent.setup()
    // 시간 초과를 보는 경우(hanging)만 짧게 둔다. 나머지는 실제 제한 시간이라 느린 CI에서도 정상 응답이 시간 초과로 바뀌지 않는다.
    const timeoutMs = impls.includes(hanging) ? TEST_TIMEOUT_MS : undefined
    render(<App client={createHttpClient({ fetch: apiFetch, timeoutMs })} />)
    const bodies = () => apiFetch.mock.calls.filter(([url]) => url === AREAS).map(([, init]) => JSON.parse(init.body as string) as AreaRequest)
    return { user, apiFetch, bodies }
  }

  // 부록 B 페르소나의 요청 본문(계약 AreaRequest).
  const common = { mode: 'subway', housing_types: ['apartment', 'officetel', 'rowhouse', 'detached'], limit: 10 }
  it.each([
    ['P1', P1, { destination: { lat: 37.4812, lng: 126.9527 }, budget: { max_deposit: 1000, max_rent: 60 }, max_commute_min: 40, weights: { cost: 40, commute: 35, station: 15, amenity: 10 }, area_band: 'le33' }],
    ['P2', P2, { destination: { lat: 37.4979, lng: 127.0276 }, budget: { max_deposit: 3000, max_rent: 80 }, max_commute_min: 45, weights: { cost: 20, commute: 50, station: 20, amenity: 10 }, area_band: '33to60' }],
    ['P3', P3, { destination: { lat: 37.571, lng: 126.9768 }, budget: { max_deposit: 2000, max_rent: 70 }, max_commute_min: 50, weights: { cost: 25, commute: 25, station: 25, amenity: 25 }, area_band: 'le33' }],
  ])('sends the %s request body the contract expects and renders the answer as real data', async (_, persona, expected) => {
    const { user, apiFetch, bodies } = live()
    await search(user, persona)
    expect(await railItems()).not.toHaveLength(0)
    expect(bodies()[0]).toEqual({ ...expected, ...common })
    const [, init] = apiFetch.mock.calls.find(([url]) => url === AREAS)!
    expect(init.method).toBe('POST')
    // 실제 데이터면 예시 배너를 숨기고 실거래 문구를 보인다.
    expect(screen.queryByRole('note', { name: '예시 데이터' })).not.toBeInTheDocument()
    expect(screen.getByText('과거 실거래 기반 추정 시세(관리비 별도)')).toBeInTheDocument()
  })

  it.each<[string, ApiFetch, RegExp]>([
    ['500', async () => Response.json(errorBody('INTERNAL_ERROR', '잠시 후 다시 시도해 주세요.'), { status: 500 }), /서버 오류.*잠시 후 다시 시도해 주세요/],
    ['503', async () => Response.json(errorBody('DB_UNAVAILABLE', '잠시 후 다시 시도해 주세요.'), { status: 503, headers: { 'Retry-After': '30' } }), /서버 오류/],
    ['422', async () => Response.json(errorBody('VALIDATION_ERROR', '입력값을 확인해 주세요.', ['budget.max_rent']), { status: 422 }), /입력값을 확인해 주세요.*월세/],
    ['timeout', hanging, /응답이 늦/],
    ['network', async () => { throw new TypeError('Failed to fetch') }, /연결하지 못했어요/],
    ['non-envelope 502', async () => new Response('<html>Bad Gateway</html>', { status: 502 }), /서버 오류/],
  ])('shows an error screen for %s, keeps the app usable and recovers on retry', async (_, failure, text) => {
    const { user, bodies } = live(failure)
    await search(user, P1)
    const alert = await within(stage()).findByRole('alert')
    expect(alert).toHaveTextContent(text)
    expect(stage()).toHaveClass('is-error')
    expect(stage().querySelector('.rail-skeleton')).toBeNull()

    // 앱이 멈추지 않았다: 조건 시트가 열리고 닫힌다.
    await user.click(screen.getByRole('button', { name: /^조건 바꾸기: / }))
    await user.keyboard('{Escape}')
    await waitFor(() => expect(screen.queryByRole('dialog', { name: '조건' })).not.toBeInTheDocument())

    await within(stage()).findByRole('alert')
    await user.click(within(stage()).getByRole('button', { name: '다시 시도' }))
    // 다시 시도 버튼이 사라져도 초점이 페이지 맨 위로 떨어지지 않는다.
    expect(screen.getByRole('heading', { name: /^추천 동네/ })).toHaveFocus()
    expect(await railItems()).not.toHaveLength(0)
    expect(within(stage()).queryByRole('alert')).not.toBeInTheDocument()
    expect(bodies()[1]).toEqual(bodies()[0])
  })

  it('announces loading politely, moves focus to the results, then to the error message', async () => {
    const { user } = live(hanging)
    await fill(user, P1)
    vi.useFakeTimers()
    try {
      fireEvent.click(screen.getByRole('button', { name: '동네 찾기' }))
      expect(status()).toHaveTextContent('계산 중…')
      expect(status()).toHaveAttribute('aria-live', 'polite')
      // 입력 화면의 제출 버튼이 사라지므로 결과 제목으로 초점을 옮긴다.
      expect(screen.getByRole('heading', { name: /^추천 동네/ })).toHaveFocus()

      await act(async () => {
        await vi.advanceTimersByTimeAsync(TEST_TIMEOUT_MS)
      })
      const alert = within(stage()).getByRole('alert')
      // 경고는 문장만 담고, 초점이 그 문장으로 가서 제목 읽기가 경고를 끊지 않는다.
      expect(alert).toHaveTextContent(/^응답 지연 /)
      expect(within(alert).queryByRole('button')).not.toBeInTheDocument()
      expect(alert).toHaveFocus()
      expect(status()).toBeEmptyDOMElement()
    } finally {
      vi.useRealTimers()
    }
  })

  it('puts a 422 field error on the field it names, in the condition sheet and back on the input screen', async () => {
    const { user } = live(async () =>
      Response.json(errorBody('VALIDATION_ERROR', '입력값을 확인해 주세요.', ['budget.max_rent', 'limit']), { status: 422 }),
    )
    await search(user, P1)
    const alert = await within(stage()).findByRole('alert')
    expect(alert).toHaveTextContent('월세, 결과 수')

    await user.click(within(stage()).getByRole('button', { name: '조건 고치기' }))
    const sheet = screen.getByRole('dialog', { name: '조건' })
    const rent = within(sheet).getByRole('textbox', { name: '최대 월세 (만원)' })
    expect(rent).toHaveAttribute('aria-invalid', 'true')
    expect(rent).toHaveAccessibleDescription(SERVER_FIELD_ERROR.maxRent)
    expect(within(sheet).getByRole('textbox', { name: '최대 보증금 (만원)' })).not.toHaveAttribute('aria-invalid')
    // 시트가 열리면 문제가 된 칸에 초점을 준다.
    expect(rent).toHaveFocus()
    await user.keyboard('{Escape}')

    await user.click(screen.getByRole('button', { name: '조건 입력으로' }))
    const inputRent = await screen.findByRole('textbox', { name: '최대 월세 (만원)' })
    expect(inputRent).toHaveAttribute('aria-invalid', 'true')
    // 고치면 그 칸의 오류가 사라진다.
    await user.type(inputRent, '0')
    expect(inputRent).not.toHaveAttribute('aria-invalid')
  })

  it('focuses the weight slider for a 422 on the weights', async () => {
    const { user } = live(async () => Response.json(errorBody('VALIDATION_ERROR', '입력값을 확인해 주세요.', ['weights']), { status: 422 }))
    await search(user, P1)
    await within(stage()).findByRole('alert')
    await user.click(within(stage()).getByRole('button', { name: '조건 고치기' }))
    const slider = within(screen.getByRole('dialog', { name: '조건' })).getByRole('slider', { name: '주거비' })
    expect(slider).toHaveAttribute('aria-invalid', 'true')
    expect(slider).toHaveAccessibleDescription(SERVER_FIELD_ERROR.weights)
    expect(slider).toHaveFocus()
  })

  it('offers 조건 고치기 only when the 422 names a field the form can change, and names the rest in words', async () => {
    const { user } = live(async () => Response.json(errorBody('VALIDATION_ERROR', '입력값을 확인해 주세요.', ['limit', 'body']), { status: 422 }))
    await search(user, P1)
    const alert = await within(stage()).findByRole('alert')
    expect(alert).toHaveTextContent('결과 수, 요청 본문')
    expect(within(stage()).queryByRole('button', { name: '조건 고치기' })).not.toBeInTheDocument()
    expect(within(stage()).getByRole('button', { name: '다시 시도' })).toBeInTheDocument()
  })

  it('returns focus to the results heading when the sheet closes after its opener went away', async () => {
    const { user } = live(async () => Response.json(errorBody('VALIDATION_ERROR', '입력값을 확인해 주세요.', ['budget.max_rent']), { status: 422 }))
    await search(user, P1)
    await within(stage()).findByRole('alert')
    await user.click(within(stage()).getByRole('button', { name: '조건 고치기' }))
    const rent = within(screen.getByRole('dialog', { name: '조건' })).getByRole('textbox', { name: '최대 월세 (만원)' })
    await user.clear(rent)
    await user.type(rent, '65')
    // 고친 조건으로 다시 찾으면 오류 줄(시트를 연 버튼)이 사라진다.
    expect(await railItems()).not.toHaveLength(0)
    await user.keyboard('{Escape}')
    await waitFor(() => expect(screen.queryByRole('dialog', { name: '조건' })).not.toBeInTheDocument())
    expect(screen.getByRole('heading', { name: /^추천 동네/ })).toHaveFocus()
  })

  it('clears a server field error once a corrected request succeeds', async () => {
    const { user } = live(async () => Response.json(errorBody('VALIDATION_ERROR', '입력값을 확인해 주세요.', ['budget']), { status: 422 }))
    await search(user, P1)
    await within(stage()).findByRole('alert')
    await user.click(within(stage()).getByRole('button', { name: '조건 고치기' }))
    const sheet = screen.getByRole('dialog', { name: '조건' })
    const deposit = within(sheet).getByRole('textbox', { name: '최대 보증금 (만원)' })
    const rent = within(sheet).getByRole('textbox', { name: '최대 월세 (만원)' })
    expect(deposit).toHaveAttribute('aria-invalid', 'true')
    // 월세만 고쳐도 다시 찾은 요청이 성공하면 보증금 칸의 서버 오류도 사라진다.
    await user.clear(rent)
    await user.type(rent, '70')
    expect(await railItems()).not.toHaveLength(0)
    expect(deposit).not.toHaveAttribute('aria-invalid')
    expect(sheet).not.toHaveTextContent('서버가')
  })

  it('does not bring back a fixed field error when the input screen remounts', async () => {
    const { user } = live(async () => Response.json(errorBody('VALIDATION_ERROR', '입력값을 확인해 주세요.', ['budget.max_rent']), { status: 422 }))
    await search(user, P1)
    await within(stage()).findByRole('alert')
    await user.click(screen.getByRole('button', { name: '조건 입력으로' }))
    const rent = await screen.findByRole('textbox', { name: '최대 월세 (만원)' })
    await user.clear(rent)
    await user.type(rent, '65')
    expect(rent).not.toHaveAttribute('aria-invalid')
    // 입력 화면이 다시 그려져도(앞으로 → 뒤로) 고친 칸에 옛 오류가 돌아오지 않는다.
    act(() => {
      window.history.pushState({ seoulSari: 'results' }, '')
      window.dispatchEvent(new PopStateEvent('popstate', { state: { seoulSari: 'results' } }))
    })
    act(() => {
      window.history.back()
      window.dispatchEvent(new PopStateEvent('popstate', { state: { seoulSari: 'input' } }))
    })
    expect(await screen.findByRole('textbox', { name: '최대 월세 (만원)' })).not.toHaveAttribute('aria-invalid')
  })

  it('keeps the field error on the open sheet when an edit there comes back 422', async () => {
    const { user } = live(answer, async () =>
      Response.json(errorBody('VALIDATION_ERROR', '입력값을 확인해 주세요.', ['max_commute_min']), { status: 422 }),
    )
    await search(user, P1)
    await railItems()
    await user.click(screen.getByRole('button', { name: /^조건 바꾸기: / }))
    const sheet = screen.getByRole('dialog', { name: '조건' })
    const commute = within(sheet).getByRole('textbox', { name: '최대 통근시간 (분)' })
    await user.clear(commute)
    await user.type(commute, '45')
    await waitFor(() => expect(commute).toHaveAttribute('aria-invalid', 'true'))
    expect(commute).toHaveAccessibleDescription(SERVER_FIELD_ERROR.maxCommute)
  })

  it('names the empty-result reason from the API', async () => {
    const { user } = live()
    await search(user, { ...P1, commute: '10' })
    await waitFor(() => expect(status()).toHaveTextContent('통근시간 안 동네가 없어요'))
  })
})
