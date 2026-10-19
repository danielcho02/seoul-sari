import { fireEvent, render, screen, within } from '@testing-library/react'
import userEvent, { type UserEvent } from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import geoRaw from '../public/data/adm_dong_20260701.geojson?raw'
import App from './App'
import { createMockRecommend, VALIDATION_ERROR_FIXTURE } from './api/mockClient'
import type { RecommendAreas } from './api/types'

const GEO_ATTRIBUTION = (JSON.parse(geoRaw) as { attribution: string }).attribution

beforeEach(() => {
  // 푸터의 /health 확인은 이 테스트의 관심사가 아니다.
  vi.stubGlobal('fetch', vi.fn(async () => Response.json({ status: 'ok' })))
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
  ;['주거비', '통근', '역 접근성', '생활편의'].forEach((name, i) => {
    fireEvent.change(screen.getByRole('slider', { name }), { target: { value: String(p.weights[i]) } })
  })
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

const results = () => screen.getByRole('region', { name: /추천 결과/ })

describe('App shell', () => {
  it('shows the brand, the fixed notices, data sources and the API status', () => {
    setup()
    expect(screen.getByRole('heading', { level: 1 })).toHaveTextContent('seoul-sari')
    expect(screen.getByText('과거 실거래 기반 추정 시세(관리비 별도)')).toBeInTheDocument()
    expect(screen.getByText('통근시간은 지하철 기준')).toBeInTheDocument()
    const footer = screen.getByRole('contentinfo')
    expect(within(footer).getByText(GEO_ATTRIBUTION)).toBeInTheDocument()
    expect(footer).toHaveTextContent('공공누리 제1유형')
    expect(within(footer).getByRole('status')).toHaveTextContent(/API/)
  })

  it('lets the skip link land on a focusable results section', () => {
    setup()
    expect(screen.getByRole('link', { name: '결과로 건너뛰기' })).toHaveAttribute('href', '#results')
    expect(results()).toHaveAttribute('id', 'results')
    expect(results()).toHaveAttribute('tabindex', '-1')
  })

  it('starts with guidance and the map fallback instead of results', () => {
    setup()
    expect(within(results()).getByText('조건을 입력하고 추천 받기를 누르면 여기에 동네가 나옵니다.')).toBeInTheDocument()
    expect(screen.getByText(/카카오 지도 키가 없어 지도를 표시하지 않습니다/)).toBeInTheDocument()
  })
})

describe('persona results (mock API)', () => {
  it('renders P1 with medians, sample size, commute, station, breakdown and reason', async () => {
    const { user } = setup()
    await submit(user, P1)

    const list = await within(results()).findByRole('list', { name: '추천 동 순위' })
    const cards = within(list).getAllByRole('article')
    expect(cards).toHaveLength(9)
    const first = cards[0]
    expect(within(first).getByRole('heading', { name: /관악구 낙성대동/ })).toBeInTheDocument()
    expect(first).toHaveTextContent('1위')
    expect(first).toHaveTextContent('82.6점')
    expect(first).toHaveTextContent('월세 중앙값48만원')
    expect(first).toHaveTextContent('보증금 중앙값700만원')
    expect(first).toHaveTextContent('표본 421건 · 행정동 값')
    expect(first).toHaveTextContent('11분')
    expect(first).toHaveTextContent('환승 0회')
    expect(first).toHaveTextContent('낙성대역 2호선 · 도보 7분')
    const bars = within(first).getByRole('list', { name: '항목별 점수' })
    expect(within(bars).getAllByRole('listitem').map((li) => li.textContent)).toEqual([
      '주거비82',
      '통근88',
      '역 접근성84',
      '생활편의64',
    ])
    expect(first).toHaveTextContent('관악구 낙성대동의 월세 중앙값은 48만원')
    expect(within(results()).getByRole('status')).toHaveTextContent('후보 9곳 중 9곳을 추천합니다.')
  })

  it('flags the gu fallback and the far-from-station note in P1', async () => {
    const { user } = setup()
    await submit(user, P1)

    const card = (await screen.findByRole('heading', { name: /관악구 난곡동/ })).closest('article')!
    expect(card).toHaveTextContent('표본 24건 · 구 값으로 대체')
    expect(card).toHaveTextContent('버스 이용 시 달라질 수 있음')
  })

  it('renders P2 with 33–60㎡ rents', async () => {
    const { user } = setup()
    await submit(user, P2)

    const cards = await within(results()).findAllByRole('article')
    expect(cards).toHaveLength(8)
    expect(within(cards[0]).getByRole('heading', { name: /서초구 양재1동/ })).toBeInTheDocument()
    expect(cards[0]).toHaveTextContent('월세 중앙값78만원')
    expect(cards[0]).toHaveTextContent('81.8점')
  })

  it('renders P3 limited to 10 of 12 candidates', async () => {
    const { user } = setup()
    await submit(user, P3)

    const cards = await within(results()).findAllByRole('article')
    expect(cards).toHaveLength(10)
    expect(within(cards[0]).getByRole('heading', { name: /마포구 공덕동/ })).toBeInTheDocument()
    expect(within(results()).getByRole('status')).toHaveTextContent('후보 12곳 중 10곳을 추천합니다.')
  })

  it('opens the detail panel for a chosen dong and moves focus to it', async () => {
    const { user } = setup()
    await submit(user, P1)

    await user.click(await screen.findByRole('button', { name: '관악구 청룡동 상세 보기' }))
    const detail = screen.getByRole('region', { name: '관악구 청룡동 상세' })
    expect(within(detail).getByRole('heading', { name: '관악구 청룡동 상세' })).toHaveFocus()
    expect(detail).toHaveTextContent('예산 안 거래 비율46%')
    expect(detail).toHaveTextContent('편의점31곳')
    expect(detail).toHaveTextContent('2025-08~2026-07')
    expect(screen.getByRole('button', { name: '관악구 청룡동 상세 보기' })).toHaveAttribute('aria-pressed', 'true')
  })
})

describe('request states', () => {
  it('shows loading while the request is pending and blocks double submit', async () => {
    const pending = vi.fn<RecommendAreas>(() => new Promise(() => {}))
    const { user } = setup(pending)
    await submit(user, P1)

    expect(within(results()).getByRole('status')).toHaveTextContent('추천을 계산하는 중…')
    expect(screen.getByRole('button', { name: '추천 받기' })).toBeDisabled()
    expect(pending).toHaveBeenCalledTimes(1)
  })

  it('shows the envelope error with field names and retries the same request', async () => {
    const failing = vi.fn<RecommendAreas>(async () => VALIDATION_ERROR_FIXTURE)
    const { user } = setup(failing)
    await submit(user, P1)

    const alert = await within(results()).findByRole('alert')
    expect(alert).toHaveTextContent(VALIDATION_ERROR_FIXTURE.error.message)
    expect(alert).toHaveTextContent('확인할 항목: 목적지')
    await user.click(within(alert).getByRole('button', { name: '다시 시도' }))
    expect(failing).toHaveBeenCalledTimes(2)
    expect(failing.mock.calls[1][0]).toEqual(failing.mock.calls[0][0])
  })

  it('shows a network failure without crashing', async () => {
    const { user } = setup(async () => {
      throw new TypeError('Failed to fetch')
    })
    await submit(user, P1)

    const alert = await within(results()).findByRole('alert')
    expect(alert).toHaveTextContent('추천을 불러오지 못했습니다.')
    expect(alert).toHaveTextContent('Failed to fetch')
  })

  it.each([
    ['NO_AREA_IN_BUDGET', { ...P1, rent: '10' }, '예산 안에 드는 동이 없습니다. 최대 월세나 보증금을 올려 보세요.'],
    ['NO_AREA_IN_COMMUTE', { ...P1, commute: '10' }, '통근시간 안에 드는 동이 없습니다. 최대 통근시간을 늘려 보세요.'],
    [
      'NO_AREA_IN_BOTH',
      { ...P1, deposit: '0', rent: '10', commute: '10' },
      '예산과 통근시간을 함께 만족하는 동이 없습니다. 두 조건 중 하나를 넓혀 보세요.',
    ],
  ])('explains an empty result (%s)', async (_, persona, message) => {
    const { user } = setup()
    await submit(user, persona)

    expect(await within(results()).findByText(message)).toBeInTheDocument()
    expect(within(results()).queryByRole('article')).not.toBeInTheDocument()
  })
})

describe('keyboard flow', () => {
  it('reaches results and the detail panel with the keyboard only', async () => {
    const { user } = setup()

    await user.tab()
    expect(screen.getByRole('link', { name: '결과로 건너뛰기' })).toHaveFocus()
    await user.tab()
    const destination = screen.getByRole('combobox', { name: '목적지' })
    expect(destination).toHaveFocus()
    await user.selectOptions(destination, P1.destination)
    await user.tab()
    expect(screen.getByRole('textbox', { name: '최대 보증금 (만원)' })).toHaveFocus()
    await user.keyboard('{Enter}')

    const heading = await screen.findByRole('heading', { name: /추천 결과/ })
    await within(results()).findAllByRole('article')
    expect(heading).toHaveFocus()

    await user.tab()
    const firstDetail = screen.getByRole('button', { name: '관악구 낙성대동 상세 보기' })
    expect(firstDetail).toHaveFocus()
    await user.keyboard('{Enter}')
    expect(screen.getByRole('heading', { name: '관악구 낙성대동 상세' })).toHaveFocus()
  })
})
