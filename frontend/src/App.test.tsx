import { act, fireEvent, render, screen, within } from '@testing-library/react'
import userEvent, { type UserEvent } from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import geoRaw from '../public/data/adm_dong_20260701.geojson?raw'
import guRaw from '../public/data/gu_20260701.geojson?raw'
import App from './App'
import { createMockRecommend, VALIDATION_ERROR_FIXTURE } from './api/mockClient'
import type { RecommendAreas } from './api/types'
import { projectDongs, type DongCollection } from './lib/geo'
import { focusBox } from './lib/mapFocus'

const GEO = JSON.parse(geoRaw) as DongCollection & { attribution: string }
const MAP = projectDongs(GEO)

beforeEach(() => {
  // 경계 파일은 실제 파일로, /health는 정상으로 답한다.
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string) =>
      url.endsWith('.geojson') ? new Response(url.includes('/gu_') ? guRaw : geoRaw) : Response.json({ status: 'ok' }),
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
  weights: [number, number, number, number]
  band: string
}

const P1: Persona = { destination: '서울대입구역 (2호선)', deposit: '1000', rent: '60', commute: '40', weights: [40, 35, 15, 10], band: '33㎡ 이하' }
const P2: Persona = { destination: '강남역 (2호선·신분당선)', deposit: '3000', rent: '80', commute: '45', weights: [20, 50, 20, 10], band: '33~60㎡' }
const P3: Persona = { destination: '광화문역 (5호선)', deposit: '2000', rent: '70', commute: '50', weights: [25, 25, 25, 25], band: '33㎡ 이하' }
const SLIDERS = ['주거비', '통근', '역 접근성', '생활편의']

function setWeights(w: number[]) {
  SLIDERS.forEach((name, i) => fireEvent.change(screen.getByRole('slider', { name }), { target: { value: String(w[i]) } }))
}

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
  setWeights(p.weights)
  await user.click(screen.getByRole('radio', { name: p.band }))
}

function setup(recommend: RecommendAreas = createMockRecommend(0)) {
  const user = userEvent.setup()
  render(<App recommend={recommend} />)
  return { user }
}

async function submit(user: UserEvent, p: Persona) {
  await fill(user, p)
  await user.click(screen.getByRole('button', { name: '추천 받기' }))
}

const stage = () => screen.getByRole('main')
const status = () => within(stage()).getByRole('status')
const railItems = async () => within(await screen.findByRole('list', { name: '추천 동 순위' })).getAllByRole('button')
const viewBox = () => screen.getByRole('img', { name: '서울 행정동 지도' }).getAttribute('viewBox')
const boxString = (b: number[]) => b.join(' ')

describe('App shell', () => {
  it('shows the wordmark, the disabled building tab, footer notices, sources and API status', () => {
    setup()
    expect(screen.getByRole('heading', { level: 1 })).toHaveTextContent('seoul-sari')
    expect(screen.getByRole('button', { name: /건물 추천/ })).toBeDisabled()
    const footer = screen.getByRole('contentinfo')
    expect(within(footer).getByText('과거 실거래 기반 추정 시세(관리비 별도)')).toBeInTheDocument()
    expect(within(footer).getByText('통근시간은 지하철 기준')).toBeInTheDocument()
    expect(within(footer).getByText(GEO.attribution)).toBeInTheDocument()
    expect(footer).toHaveTextContent('공공누리 제1유형')
    expect(within(footer).getByRole('status')).toHaveTextContent(/API/)
  })

  it('starts on the whole-city map with one short prompt', async () => {
    setup()
    expect(status()).toHaveTextContent('조건을 고르세요')
    expect(await screen.findByRole('img', { name: '서울 행정동 지도' })).toBeInTheDocument()
    expect(viewBox()).toBe(boxString([0, 0, MAP.width, MAP.height]))
  })

  it('lets the skip link land on the focusable stage', () => {
    setup()
    expect(screen.getByRole('link', { name: '결과로 건너뛰기' })).toHaveAttribute('href', '#results')
    expect(stage()).toHaveAttribute('id', 'results')
    expect(stage()).toHaveAttribute('tabindex', '-1')
  })
})

describe('persona results (mock API)', () => {
  it('renders P1 as a ranked rail and nine map pins', async () => {
    const { user } = setup()
    await submit(user, P1)

    const items = await railItems()
    expect(items).toHaveLength(9)
    expect(items[0]).toHaveAccessibleName('1위 관악구 낙성대동 월세 48만원')
    expect(items[0]).toHaveTextContent('낙성대동')
    expect(items[0]).toHaveTextContent('48만')
    expect(status()).toHaveTextContent('후보 9곳 중 9곳')
    expect(screen.getByRole('heading', { name: /추천 동네 9곳/ })).toBeInTheDocument()
    expect(within(screen.getByRole('list', { name: '지도 핀' })).getAllByRole('button')).toHaveLength(9)
  })

  it('opens the detail panel with four big numbers, factor bars and a collapsed 근거', async () => {
    const { user } = setup()
    await submit(user, P1)

    await user.click((await railItems())[1])
    const detail = screen.getByRole('region', { name: '관악구 청룡동 상세' })
    expect(within(detail).getByRole('heading', { name: /청룡동/ })).toHaveFocus()
    expect(detail).toHaveTextContent('월세52만')
    expect(detail).toHaveTextContent('보증금1,000만')
    expect(detail).toHaveTextContent('통근12분')
    expect(detail).toHaveTextContent('역 도보5분')
    expect(within(within(detail).getByRole('list', { name: '항목별 점수' })).getAllByRole('listitem').map((li) => li.textContent)).toEqual([
      '주거비72',
      '통근86',
      '역 접근성92',
      '생활편의88',
    ])
    expect(within(detail).getByText('근거').closest('details')).not.toHaveAttribute('open')
    expect(detail).toHaveTextContent('표본 812건 · 행정동 값 · 2025-08~2026-07')
    expect((await railItems())[1]).toHaveAttribute('aria-pressed', 'true')
  })

  it('marks the gu fallback and the far-from-station note (partial data)', async () => {
    const { user } = setup()
    await submit(user, P1)

    const item = (await railItems()).find((b) => b.textContent?.includes('난곡동'))!
    expect(item).toHaveTextContent('구 단위')
    await user.click(item)
    const detail = screen.getByRole('region', { name: '관악구 난곡동 상세' })
    expect(detail).toHaveTextContent('구 값으로 대체')
    expect(detail).toHaveTextContent('버스 이용 시 달라질 수 있음')
  })

  it('renders P2 with 33–60㎡ rents and P3 limited to 10 of 12', async () => {
    const { user } = setup()
    await submit(user, P2)
    expect((await railItems())[0]).toHaveAccessibleName('1위 서초구 양재1동 월세 78만원')

    await submit(user, P3)
    expect(await railItems()).toHaveLength(10)
    expect((await railItems())[0]).toHaveAccessibleName(/^1위 마포구 공덕동/)
    expect(status()).toHaveTextContent('후보 12곳 중 10곳')
  })
})

describe('interaction', () => {
  it('selects an area from its map pin and opens the detail', async () => {
    const { user } = setup()
    await submit(user, P1)

    await user.click(within(screen.getByRole('list', { name: '지도 핀' })).getByRole('button', { name: /^2위 관악구 청룡동,/ }))
    expect(screen.getByRole('region', { name: '관악구 청룡동 상세' })).toBeInTheDocument()
    expect((await railItems())[1]).toHaveAttribute('aria-pressed', 'true')
    expect(viewBox()).toBe(boxString(focusBox(MAP, { level: 'dong', code: '1162059500' })))
  })

  it('fits the results on the map, and 전체 보기 shows the whole city', async () => {
    const { user } = setup()
    await submit(user, P1)
    expect(await railItems()).toHaveLength(9)
    expect(viewBox()).not.toBe(boxString([0, 0, MAP.width, MAP.height]))

    await user.click(screen.getByRole('button', { name: '전체 보기' }))
    expect(viewBox()).toBe(boxString([0, 0, MAP.width, MAP.height]))
    expect(screen.queryByRole('button', { name: '전체 보기' })).not.toBeInTheDocument()
  })

  it('sorts the rail by score, rent or commute', async () => {
    const { user } = setup()
    await submit(user, P1)
    const sort = screen.getByRole('combobox', { name: '정렬' })
    expect(within(sort).getAllByRole('option').map((o) => o.textContent)).toEqual(['점수순', '월세 낮은순', '통근 짧은순'])

    await user.selectOptions(sort, '월세 낮은순')
    expect((await railItems())[0]).toHaveAccessibleName(/관악구 대학동 월세 40만원/)
    await user.selectOptions(sort, '통근 짧은순')
    expect((await railItems())[0]).toHaveAccessibleName(/관악구 낙성대동/)
  })

  it('re-ranks instantly when an importance slider moves, without calling the API again', async () => {
    const recommend = vi.fn(createMockRecommend(0))
    const { user } = setup(recommend)
    await submit(user, P1)
    await railItems()

    setWeights([100, 0, 0, 0])
    expect((await railItems())[0]).toHaveAccessibleName(/^1위 관악구 대학동/)
    expect(recommend).toHaveBeenCalledTimes(1)
  })

  it('zooms the map level by level from the location line; Escape returns to the whole city', async () => {
    const { user } = setup()
    await submit(user, P1)
    await user.click((await railItems())[0]) // 낙성대동
    const where = screen.getByRole('group', { name: '지도 범위' })
    expect(within(where).getAllByRole('button').map((b) => b.textContent)).toEqual([
      '시서울특별시',
      '구관악구',
      '동낙성대동',
      '역낙성대역',
    ])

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
  })

  it('keeps focus on the newly chosen area when switching panels, and returns there on close', async () => {
    const { user } = setup()
    await submit(user, P1)
    const [a, b] = await railItems()
    await user.click(a)
    await user.click(b)
    expect(screen.getByRole('region', { name: '관악구 청룡동 상세' })).toBeInTheDocument()

    await user.keyboard('{Escape}')
    expect(b).toHaveFocus()
  })

  it('does not zoom the map when a rail item only receives keyboard focus', async () => {
    const { user } = setup()
    await submit(user, P1)
    const before = viewBox()
    const first = (await railItems())[0]
    act(() => first.focus())
    expect(viewBox()).toBe(before)
    await user.hover((await railItems())[0])
    expect(viewBox()).toBe(boxString(focusBox(MAP, { level: 'dong', code: '1162058500' })))
  })

  it('closes the panel when Escape is pressed on the 서울 segment', async () => {
    const { user } = setup()
    await submit(user, P1)
    await user.click((await railItems())[0])
    await user.click(screen.getByRole('button', { name: '서울특별시' }))
    await user.keyboard('{Escape}')
    expect(screen.queryByRole('region', { name: /상세/ })).not.toBeInTheDocument()
  })

  it('closes the detail with Escape outside the location line and returns focus', async () => {
    const { user } = setup()
    await submit(user, P1)
    const first = (await railItems())[0]
    await user.click(first)

    await user.keyboard('{Escape}')
    expect(screen.queryByRole('region', { name: /상세/ })).not.toBeInTheDocument()
    expect(first).toHaveFocus()
  })

  it('opens the mobile filter sheet as a focus-trapped dialog and returns focus on Escape', async () => {
    const { user } = setup()
    const opener = screen.getByRole('button', { name: '필터' })
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()

    await user.click(opener)
    const dialog = screen.getByRole('dialog', { name: '필터' })
    expect(opener).toHaveAttribute('aria-expanded', 'true')
    expect(within(dialog).getByRole('button', { name: '필터 닫기' })).toHaveFocus()
    await user.tab({ shift: true })
    expect(within(dialog).getByRole('button', { name: '추천 받기' })).toHaveFocus()

    await user.keyboard('{Escape}')
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    expect(opener).toHaveFocus()
  })

  it('summarises the conditions in the mobile chip and closes the sheet on submit', async () => {
    const { user } = setup()
    await user.click(screen.getByRole('button', { name: '필터' }))
    await submit(user, P1)
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    expect(screen.getByText('서울대입구역 · 1000/60 · 40분')).toBeInTheDocument()
  })
})

describe('request states', () => {
  it('shows a skeleton rail and a dimmed map while loading and blocks double submit', async () => {
    const pending = vi.fn<RecommendAreas>(() => new Promise(() => {}))
    const { user } = setup(pending)
    await submit(user, P1)

    expect(status()).toHaveTextContent('계산 중…')
    expect(stage()).toHaveClass('is-loading')
    expect(stage().querySelector('.rail-skeleton')).not.toBeNull()
    expect(screen.getByRole('button', { name: '추천 받기' })).toBeDisabled()
    expect(pending).toHaveBeenCalledTimes(1)
  })

  it('shows the envelope error in one line and retries the same request', async () => {
    const failing = vi.fn<RecommendAreas>(async () => VALIDATION_ERROR_FIXTURE)
    const { user } = setup(failing)
    await submit(user, P1)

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
    await submit(user, P1)
    expect(await within(stage()).findByRole('alert')).toHaveTextContent('Failed to fetch')
  })

  it.each([
    ['NO_AREA_IN_BUDGET', { ...P1, rent: '10' }, '예산에 맞는 동네가 없습니다', '월세 +10만', { max_rent: 20, max_commute_min: 40 }],
    ['NO_AREA_IN_COMMUTE', { ...P1, commute: '10' }, '통근시간 안 동네가 없습니다', '통근 +10분', { max_rent: 60, max_commute_min: 20 }],
    [
      'NO_AREA_IN_BOTH',
      { ...P1, deposit: '0', rent: '10', commute: '10' },
      '예산·통근을 함께 맞는 동네가 없습니다',
      '월세 +10만 · 통근 +10분',
      { max_rent: 20, max_commute_min: 20 },
    ],
  ])('explains an empty result (%s) and relaxes it in one click', async (_, persona, line, action, relaxed) => {
    const recommend = vi.fn(createMockRecommend(0))
    const { user } = setup(recommend)
    await submit(user, persona)

    expect(await within(stage()).findByText(line)).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: action }))
    const req = recommend.mock.calls[1][0]
    expect({ max_rent: req.budget.max_rent, max_commute_min: req.max_commute_min }).toEqual(relaxed)
    expect(screen.getByRole('textbox', { name: '최대 월세 (만원)' })).toHaveValue(String(relaxed.max_rent))
  })
})

describe('keyboard flow', () => {
  it('goes from the form to the results, a map pin, the detail and back', async () => {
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
    const pin = screen.getByRole('button', { name: '1위 관악구 낙성대동, 48만원' })
    expect(pin).toHaveFocus()
    await user.keyboard('{Enter}')
    expect(within(screen.getByRole('region', { name: '관악구 낙성대동 상세' })).getByRole('heading', { name: /낙성대동/ })).toHaveFocus()
    await user.keyboard('{Escape}')
    expect(pin).toHaveFocus()
  })
})
