import { render, screen, within } from '@testing-library/react'
import userEvent, { type UserEvent } from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi, type Mock } from 'vitest'
import geoRaw from '../public/data/adm_dong_20260701.geojson?raw'
import guRaw from '../public/data/gu_20260701.geojson?raw'
import subwayRaw from '../public/data/subway_osm.geojson?raw'
import App from './App'
import { createMockRecommend, createMockRecommendBuildings, mockClient } from './api/mockClient'
import type { Area, AreaMeta, AreaResult, Building, BuildingResult, RecommendAreas } from './api/types'
import { expectedStep } from './lib/buildings'
import { AMENITY_LABELS, budgetPercent, FALLBACK_LABELS } from './lib/format'

// PRD 5장 완료 조건을 화면 통합으로 본다(#59). 규칙 문구는 docs/PRD.md가 이 describe 이름을 인용한다.
// 목업 응답이 실제 계약 모양인지는 api/contract.test.ts가 맡는다.
vi.mock('./lib/kakao', () => ({ kakaoJsKey: () => '', loadKakao: vi.fn() }))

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
})

function setup(recommend: RecommendAreas = createMockRecommend(0)) {
  const user = userEvent.setup()
  const recommendSpy = vi.fn(recommend)
  const buildings = vi.fn(createMockRecommendBuildings(0))
  render(<App client={{ ...mockClient, recommend: recommendSpy, recommendBuildings: buildings }} />)
  return { user, recommend: recommendSpy, buildings }
}

async function search(user: UserEvent, maxDeposit?: number) {
  await user.selectOptions(screen.getByRole('combobox', { name: '목적지' }), '서울대입구역 (2호선)')
  if (maxDeposit !== undefined)
    for (const [name, value] of [
      ['최대 보증금 (만원)', String(maxDeposit)],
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

const detailRegion = () => screen.getByRole('region', { name: /상세$/ })
const noDetail = () => screen.queryByRole('region', { name: /상세$/ })

// 결과 응답. 화면이 보여야 하는 값은 모두 여기서 읽는다(숫자를 테스트에 다시 적지 않는다).
async function firstResult(recommend: Mock<RecommendAreas>): Promise<Extract<AreaResult, { ok: true }>> {
  const res = (await recommend.mock.results[0].value) as AreaResult
  if (!res.ok) throw new Error('목업이 실패했다')
  return res
}

// 상세의 숫자 네 칸(월세·보증금·통근·역 도보). 건물 후보 목록에도 같은 이름의 칸이 있어 먼저 나오는 것을 쓴다.
const fact = (detail: HTMLElement, term: string) => within(detail).getAllByText(term, { selector: 'dt' })[0].parentElement!

const budgetShareText = (area: Area) => `예산 안 거래 ${budgetPercent(area.rent.budget_fit_share)}%`
// 통계 단위 문구는 대체일 때 위 경고 꼬리표가 말하니 품질 줄에는 동 단위일 때만 둔다(council 2026-11-23, 같은 문구를 두 번 적지 않는다).
const qualityText = (area: Area, meta: AreaMeta) =>
  `표본 ${area.rent.n.toLocaleString('ko-KR')}건 · ${area.rent.fallback === 'dong' ? `${FALLBACK_LABELS.dong} · ` : ''}${meta.rent_period}`

// PRD 5.2 ⑥·K8: 통계 단위는 모든 동에서 보인다. 동 단위는 품질 줄이, 구·서울 대체는 경고 꼬리표가 말하고 품질 줄에는 되풀이하지 않는다.
function expectUnitShown(detail: HTMLElement, area: Area) {
  const label = FALLBACK_LABELS[area.rent.fallback]
  const quality = within(detail).getByText(/^표본 /)
  if (area.rent.fallback === 'dong') {
    expect(quality).toBeVisible()
    expect(quality).toHaveTextContent(label)
  } else {
    expect(within(detail).getByText(label)).toBeVisible()
    expect(quality).not.toHaveTextContent(label)
  }
}
const amenityText = (area: Area) =>
  Object.entries(area.amenity)
    .map(([k, v]) => `${AMENITY_LABELS[k] ?? k} ${v ?? '—'}`)
    .join(' · ')

describe('PRD 5.2 결과 목록에서 2회 이내', () => {
  it('shows items 1-6 after one click on the dong card and item 7 after one more click on 근거', async () => {
    const { user, recommend } = setup()
    const rail = await search(user)
    const { areas, meta } = await firstResult(recommend)
    const area = areas[0]
    expect(rail[0]).toHaveAccessibleName(new RegExp(`^1위 ${area.name} `))

    // 결과 목록이 보이는 지금부터 사용자의 클릭을 센다(검색 단추까지의 클릭은 세지 않는다).
    const clicks: string[] = []
    const count = (e: Event) => clicks.push((e.target as HTMLElement).textContent ?? '')
    document.addEventListener('click', count, true)
    try {
      // 카드를 누르기 전에는 상세도 접힌 '근거'도 없다.
      expect(noDetail()).toBeNull()
      expect(screen.queryByText('근거')).toBeNull()

      await user.click(rail[0])
      expect(clicks).toHaveLength(1)

      const detail = detailRegion()
      const basis = within(detail).getByText('근거').closest('details')!
      expect(basis.open).toBe(false)

      // 1 월세·보증금 중앙값
      for (const [term, value] of [['월세', area.rent.median_rent], ['보증금', area.rent.median_deposit]] as const) {
        expect(fact(detail, term)).toBeVisible()
        expect(fact(detail, term)).toHaveTextContent(`${term}${value.toLocaleString('ko-KR')}만`)
      }
      // 2 예산 안 거래 비율: 이유 문장 말고 늘 보이는 품질 줄에 있다.
      const quality = within(detail).getByText(/^표본 /)
      expect(quality).toBeVisible()
      expect(quality.closest('details')).toBeNull()
      expect(quality).toHaveTextContent(budgetShareText(area))
      // 3 통근시간과 경로
      expect(fact(detail, '통근')).toBeVisible()
      expect(fact(detail, '통근')).toHaveTextContent(`통근${area.commute.minutes}분`)
      expect(within(detail).getByRole('list', { name: '경로' })).toBeVisible()
      expect(within(detail).getByText(`${area.commute.minutes}분 · 환승 ${area.commute.transfers}`)).toBeVisible()
      // 4 가까운 지하철역 이름과 도보 시간
      expect(within(detail).getByRole('button', { name: area.nearest_station.name })).toBeVisible()
      expect(fact(detail, '역 도보')).toBeVisible()
      expect(fact(detail, '역 도보')).toHaveTextContent(`역 도보${area.nearest_station.walk_min}분`)
      // 5 항목별 점수
      const factors = within(detail).getByRole('list', { name: '항목별 점수' })
      expect(factors).toBeVisible()
      expect(within(factors).getAllByRole('listitem')).toHaveLength(4)
      // 6 표본 수·통계 단위·기간
      expect(quality).toHaveTextContent(qualityText(area, meta))
      expectUnitShown(detail, area)
      // 7종류별 시설 수와 이유 문장은 아직 접혀 있다.
      expect(within(basis).getByText(area.reason.text)).not.toBeVisible()
      expect(within(basis).getByText(amenityText(area))).not.toBeVisible()

      await user.click(within(detail).getByText('근거'))
      expect(clicks).toHaveLength(2)
      expect(basis.open).toBe(true)
      expect(within(basis).getByText(area.reason.text)).toBeVisible()
      expect(within(basis).getByText(amenityText(area))).toBeVisible()
    } finally {
      document.removeEventListener('click', count, true)
    }
    // 건물 후보 요청이 끝나기를 기다려 테스트 뒤에 상태가 바뀌지 않게 한다.
    await within(detailRegion()).findByRole('list', { name: '건물 후보 목록' })
  })
})

describe('PRD 5.5 근거 수치와 표시', () => {
  it('labels a substituted statistic in words next to the rent, and a dong-level one with no label', async () => {
    const { user, recommend } = setup()
    const rail = await search(user)
    const { areas } = await firstResult(recommend)
    const fallback = areas.find((a) => a.rent.fallback !== 'dong')!
    const own = areas.find((a) => a.rent.fallback === 'dong')!
    expect(fallback).toBeDefined()

    await user.click(rail[areas.indexOf(fallback)])
    let detail = detailRegion()
    // 대체 단위는 꼬리표 한 곳에만 보이고 품질 줄에는 되풀이하지 않는다.
    expectUnitShown(detail, fallback)
    expect(FALLBACK_LABELS[fallback.rent.fallback]).toContain('대체')

    await user.click(screen.getByRole('button', { name: '닫기' }))
    await user.click(rail[areas.indexOf(own)])
    detail = detailRegion()
    expectUnitShown(detail, own)
    expect(detail).not.toHaveTextContent('(대체)')
    await within(detail).findByRole('list', { name: '건물 후보 목록' })
  })

  it('shows the statistic unit for every area after one click (K8)', async () => {
    const { user, recommend } = setup()
    const rail = await search(user)
    const { areas } = await firstResult(recommend)
    for (const [i, area] of areas.entries()) {
      await user.click(rail[i])
      const detail = detailRegion()
      expectUnitShown(detail, area)
      await within(detail).findByRole('list', { name: '건물 후보 목록' })
      await user.click(screen.getByRole('button', { name: '닫기' }))
    }
  })

  it('shows the budget share as the reason sentence rounds it (Python: 0.425 → 42, not 43)', async () => {
    const tie: RecommendAreas = async (req, signal) => {
      const res = await createMockRecommend(0)(req, signal)
      return res.ok ? { ...res, areas: res.areas.map((a, i) => (i ? a : { ...a, rent: { ...a.rent, budget_fit_share: 0.425 } })) } : res
    }
    const { user } = setup(tie)
    await user.click((await search(user))[0])
    const detail = detailRegion()
    expect(within(detail).getByText(/^표본 /)).toHaveTextContent('예산 안 거래 42%')
    await within(detail).findByRole('list', { name: '건물 후보 목록' })
  })

  // 패널의 예상 월세 = 이유 문장과 같은 단계: 사용자 보증금 상한 이하에서 가장 높은 단계(council 2026-11-23).
  // backend/tests/test_reason_numbers.py의 _panel_step이 이 규칙의 파이썬 거울이다.
  describe('expected rent step', () => {
    const steps = [{ deposit: 3000, rent: 44.9 }, { deposit: 500, rent: 61.7 }, { deposit: 1000, rent: 56.8 }, { deposit: 5000, rent: 35.2 }]
    const b = { recent: { median_deposit: 1200 }, expected: { source: 'model', steps } } as Building
    it.each([
      [3500, { deposit: 3000, rent: 44.9 }],
      [1000, { deposit: 1000, rent: 56.8 }],
      [50_000, { deposit: 5000, rent: 35.2 }],
    ])('cap %i picks the highest step at or under it, whatever the step order', (cap, step) => {
      expect(expectedStep(b, cap)).toEqual(step)
    })
    it('has no step when the cap is under every step, so the row is hidden like the sentence', () => {
      expect(expectedStep(b, 499)).toBeUndefined()
    })

    it.each([3500, 400])('shows matching mock card rows and reasons for a deposit cap of %i', async (cap) => {
      const { user, buildings } = setup()
      await search(user, cap)
      const rail = within(screen.getByRole('list', { name: '추천 동 순위' }))
      await user.click(rail.getByRole('button', { name: /위 관악구 대학동 / }))
      const list = within(await screen.findByRole('list', { name: '건물 후보 목록' }))
      expect(buildings.mock.calls[0][0].budget.max_deposit).toBe(cap)
      const response: BuildingResult = await buildings.mock.results[0].value
      if (!response.ok) throw new Error('목업 건물 요청 실패')
      const candidates = response.dongs.find((dong) => dong.name === '관악구 대학동')!.buildings
      for (const [source, label] of [['model', '학습 모델'], ['baseline', '기준선'], ['recent_median', '최근 중앙값']] as const) {
        const candidate = candidates.find((item) => item.expected.source === source)!
        const card = within(list.getByRole('heading', { name: new RegExp(candidate.name) }).closest('li')!)
        const term = card.queryByText('예상 월세', { selector: 'dt' })
        const reason = card.getByText(candidate.reason.text)
        expect(reason).not.toBeVisible()
        await user.click(card.getByLabelText(`추천 이유: ${candidate.rank}위 ${candidate.name}`))
        expect(reason).toBeVisible()
        if (cap === 400 && source !== 'recent_median') {
          expect(term).toBeNull()
          expect(reason).not.toHaveTextContent('예상 월세')
          continue
        }
        const deposit = source === 'recent_median' ? candidate.recent.median_deposit : 3000
        const step = candidate.expected.steps.find((s) => s.deposit === deposit)!
        const amount = deposit.toLocaleString('ko-KR')
        expect(term).toBeVisible()
        expect(term!.nextElementSibling).toHaveTextContent(`월 ${step.rent}만 (보증금 ${amount}만) ${label}`)
        if (source === 'recent_median') expect(reason).not.toHaveTextContent('예상 월세')
        else expect(reason).toHaveTextContent(`보증금 ${amount}만원이면 예상 월세는 ${step.rent}만원입니다(${label})`)
      }
    })
  })

  it('writes 동 기준 next to station, commute and amenities of a building without stored coordinates', async () => {
    const { user, recommend, buildings } = setup()
    const rail = await search(user, 50_000)
    const { areas } = await firstResult(recommend)
    expect(rail[0]).toHaveAccessibleName(new RegExp(`^1위 ${areas[0].name} `))
    await user.click(rail[0])
    await within(detailRegion()).findByRole('list', { name: '건물 후보 목록' })
    const res = (await buildings.mock.results[0].value) as BuildingResult
    if (!res.ok) throw new Error('목업이 실패했다')
    const dong = res.dongs.find((d) => d.adm_cd10 === areas[0].adm_cd10)!
    const unlocated = dong.buildings.find((b) => b.location === null)
    if (!unlocated) throw new Error('좌표 없는 건물이 없어 이 검사가 아무것도 보지 않는다')
    const row = screen.getByRole('heading', { level: 4, name: new RegExp(unlocated.name) }).closest('li')!
    for (const term of ['역', '통근', '편의시설']) {
      const dd = within(row).getByText(term, { selector: 'dt' }).nextElementSibling as HTMLElement
      expect(within(dd).getByText('동 기준')).toBeVisible()
    }
  })
})
