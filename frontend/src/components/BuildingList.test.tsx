import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import { recommendBuildingsNow } from '../api/mockClient'
import type { BuildingRequest } from '../api/types'
import type { BuildingsState } from '../hooks/useBuildings'
import { INITIAL_FORM, PRESET_DESTINATIONS, toBuildingRequest, toRequest } from '../lib/form'
import BuildingList from './BuildingList'

// S6b 화면 요구 1~4·10: 동 상세의 건물 후보 목록.
const CHEONGNYONG = '1162059500'
const NANGOK = '1162077500'
const AREA = { ...toRequest({ ...INITIAL_FORM, destination: PRESET_DESTINATIONS[0] }), budget: { max_deposit: 50_000, max_rent: 500 }, max_commute_min: 90 }
const REQ: BuildingRequest = toBuildingRequest(AREA, [CHEONGNYONG, NANGOK], null)

function success(req: BuildingRequest = REQ): Extract<BuildingsState, { status: 'success' }> {
  const res = recommendBuildingsNow(req)
  if (!res.success) throw new Error('목업이 실패했다')
  return { status: 'success', dongs: res.data.dongs, meta: res.meta }
}

function setup(state: BuildingsState, admCd10 = CHEONGNYONG, selectedId: string | null = null, maxRent?: number) {
  const onSelect = vi.fn()
  const onRetry = vi.fn()
  const user = userEvent.setup()
  render(<BuildingList state={state} maxRent={maxRent} admCd10={admCd10} selectedId={selectedId} onSelect={onSelect} onRetry={onRetry} />)
  return { onSelect, onRetry, user }
}

const item = (name: string) => screen.getByRole('heading', { level: 4, name: new RegExp(name) }).closest('li')!

describe('BuildingList', () => {
  it('운영 응답의 편의시설 명칭을 한국어로 표시한다', () => {
    const state = success()
    const building = state.dongs[0].buildings[0]
    building.amenity.counts = { pharmacy: 2, restaurant: 0, supermarket: null }
    setup(state)
    const row = item(building.name)
    for (const label of ['약국 2', '음식점 0', '슈퍼마켓 —']) expect(row).toHaveTextContent(label)
  })

  it('shows the safety band, counts and basis without the ranking percentile', () => {
    const state = success()
    const building = state.dongs[0].buildings.find((b) => b.name === '관악 청솔')!
    const dong = state.dongs[0].buildings.find((b) => b.name === '관악 스카이뷰')!
    building.safety = { band: 'medium', cctv_count: null, bell_count: 0, basis: 'building' }
    building.breakdown.safety = 96.7
    dong.safety = { band: 'low', cctv_count: 3, bell_count: 1, basis: 'dong' }
    setup(state)
    expect(item('관악 청솔')).toHaveTextContent(/방범시설 보통.*건물 기준.*CCTV 모름.*안전비상벨 0개소/)
    expect(item('관악 청솔')).not.toHaveTextContent('96.7')
    expect(screen.getAllByText(/대리지표.*범죄 발생 통계/)).toHaveLength(1)
    expect(within(screen.getByRole('list', { name: '건물 후보 목록' })).getAllByText('방범시설 자료 없음').length).toBeGreaterThan(0)
    expect(item('관악 스카이뷰')).toHaveTextContent(/방범시설 적음.*동 기준.*CCTV 3개소.*안전비상벨 1개소/)
  })

  it('announces an entirely missing safety dataset once for the displayed buildings', () => {
    const state = success()
    for (const building of state.dongs[0].buildings) {
      building.safety = { basis: 'building', band: null, cctv_count: null, bell_count: null }
    }
    setup(state)
    expect(screen.getAllByText('표시된 건물의 방범시설 자료 없음')).toHaveLength(1)
    expect(within(screen.getByRole('list', { name: '건물 후보 목록' })).queryByText(/방범시설 자료 없음/)).toBeNull()
  })

  it('is a real list of headed items, one per candidate', () => {
    const state = success()
    setup(state)
    const list = screen.getByRole('list', { name: '건물 후보 목록' })
    const count = state.dongs[0].buildings.length
    expect(within(list).getAllByRole('listitem').filter((li) => li.parentElement === list)).toHaveLength(count)
    expect(within(list).getAllByRole('heading', { level: 4 })).toHaveLength(count)
  })

  it('shows every PRD 5.3 field for a building', () => {
    setup(success())
    const li = item('관악 청솔')
    for (const text of ['아파트', '최근 실거래', '전용면적', '29.8㎡', '건축', '2016년', '통근', '편의점', '카페', '적합도']) expect(li).toHaveTextContent(text)
    // 값까지 본다: 실거래(월세·보증금·사분위·표본), 예상 월세와 출처, 역 이름·도보·직선거리, 적합도 점수.
    expect(li).toHaveTextContent(/최근 실거래월세 \d+만 · 보증금 [\d,]+만 \(월세 \d+~\d+만 · 표본 18건/)
    expect(li).toHaveTextContent(/예상 월세\d+만 보증금 [\d,]+만 · 학습 모델/)
    expect(li).toHaveTextContent('서울대입구역 도보 3분 · 210m')
    expect(li).toHaveTextContent(/적합도[\d.]+점/)
    // 주소와 통근 분도 값으로 본다(santa 3라운드).
    const b = success().dongs[0].buildings.find((x) => x.name === '관악 청솔')!
    expect(li).toHaveTextContent(b.address)
    expect(li).toHaveTextContent(`통근${b.commute.minutes}분`)
    expect(li).toHaveTextContent(/최근 12개월 월세 중앙값/)
  })

  // 예상 월세 줄은 서버가 고른 expected.shown을 그대로 보이고, null이면 줄이 없다(PRD 5.5, #95).
  it('shows expected.shown as the expected-rent row, and hides the row when it is null', () => {
    const state = success()
    const building = state.dongs[0].buildings.find((b) => b.name === '관악 청솔')!
    building.expected.shown = { deposit: 1000.25, rent: 60 }
    const { unmount } = render(<BuildingList state={state} admCd10={CHEONGNYONG} selectedId={null} onSelect={vi.fn()} onRetry={vi.fn()} />)
    const row = within(item('관악 청솔')).getByText('예상 월세', { selector: 'dt' }).nextElementSibling
    expect(row).toHaveTextContent('60만 보증금 1,000.3만 · 학습 모델')
    unmount()
    building.expected.shown = null
    setup(state)
    expect(within(item('관악 청솔')).queryByText('예상 월세')).toBeNull()
  })

  it.each([[150.8, '8천'], [152.3, '2.3만'], [150, null], [149.9, null], [null, null]])(
    'compares a displayed estimate of %s with the submitted monthly budget',
    (rent, excess) => {
      const state = success()
      const building = state.dongs[0].buildings.find((b) => b.name === '관악 청솔')!
      building.expected.shown = rent === null ? null : { deposit: 1000, rent }
      setup(state, CHEONGNYONG, null, 150)
      const warning = within(item('관악 청솔')).queryByText(/^예상 월세 .* 원 초과$/)
      if (excess) expect(warning).toHaveTextContent(`예상 월세 ${excess} 원 초과`)
      else expect(warning).toBeNull()
    },
  )

  it('labels each expected-rent source in words', () => {
    setup(success())
    const panel = screen.getByRole('list', { name: '건물 후보 목록' })
    for (const label of ['학습 모델', '기준선', '최근 중앙값']) expect(within(panel).getAllByText(new RegExp(label)).length).toBeGreaterThan(0)
  })

  it('marks dong-basis commute, station and amenities as "동 기준" in text, and building-basis ones not', () => {
    setup(success())
    const dongBasis = item('관악 스카이뷰')
    for (const term of ['통근', '역', '편의시설']) {
      const dd = within(dongBasis).getByText(term, { selector: 'dt' }).nextElementSibling!
      expect(dd).toHaveTextContent('동 기준')
    }
    const buildingBasis = item('관악 청솔')
    expect(buildingBasis).not.toHaveTextContent('동 기준')
  })

  // 선언 줄이기(council 2026-11-23): "동 기준"은 값마다 남기되 알약이 아니라 값 옆 작은 글로 둔다(값 칸 <dd> 안, 스크린리더가 값과 함께 읽는다).
  it('writes "동 기준" as small inline text inside the value cell, not as a pill tag', () => {
    setup(success())
    const dd = within(item('관악 스카이뷰')).getByText('통근', { selector: 'dt' }).nextElementSibling!
    // 요소 자체의 글은 문구 그대로다(괄호는 CSS가 붙인다). 알약(.tag)이 아니다.
    const note = within(dd as HTMLElement).getByText('동 기준')
    expect(note).not.toHaveClass('tag')
    expect(note).toHaveClass('basis-note')
  })

  // 이유 문장은 접어 둔다. 동 상세의 '근거'와 겹치지 않게 요약 글은 '추천 이유'다. 숫자는 필드와 맞아야 하니 문장 자체는 DOM에 남는다.
  it('folds the reason sentence behind a 추천 이유 summary and opens it on click', async () => {
    const state = success()
    const { user } = setup(state)
    const b = state.dongs[0].buildings.find((x) => x.name === '관악 청솔')!
    const li = item('관악 청솔')
    const reason = within(li).getByText(b.reason.text)
    expect(reason).not.toBeVisible()
    await user.click(within(li).getByText('추천 이유'))
    expect(reason).toBeVisible()
  })

  it('gives same-name buildings different accessible reason labels by rank', () => {
    const state = success()
    const [first, second] = state.dongs[0].buildings
    second.name = first.name
    setup(state)

    expect(screen.getByLabelText(`추천 이유: ${first.rank}위 ${first.name}`)).toHaveTextContent('추천 이유')
    expect(screen.getByLabelText(`추천 이유: ${second.rank}위 ${second.name}`)).toHaveTextContent('추천 이유')
  })

  it('puts the sample count next to the dong rent when the sample is small', () => {
    setup(success())
    const small = item('114-3')
    expect(small).toHaveTextContent('표본 6건')
    expect(small).toHaveTextContent(/동 시세.*52만.*1,000만/)
    expect(item('관악 청솔')).not.toHaveTextContent('동 시세')
  })

  it('says why a dong has fewer than 5 candidates and where the funnel dropped below', () => {
    setup(success(), NANGOK)
    expect(screen.getByText(/후보 건물이 원래 적어요/)).toBeInTheDocument()
    const funnel = screen.getByRole('list', { name: '후보가 줄어든 단계' })
    const steps = within(funnel).getAllByRole('listitem')
    // 모든 단계가 3이라 줄어든 곳이 없다. 첫 단계(모자라진 곳)만 남는다.
    expect(steps.map((li) => li.textContent)).toEqual([expect.stringMatching(/후보 건물.*3.*여기서 5개 미만/)])
  })

  it('shows only the first step, the short step and steps whose count dropped', () => {
    const state = success()
    const funnel = { buildings: 10, area_band: 8, budget: 4, build_year: 4, commute: 3 }
    const dongs = state.dongs.map((d) => (d.adm_cd10 === NANGOK ? { ...d, shortage_reason: 'FEW_IN_BUDGET' as const, funnel } : d))
    setup({ ...state, dongs }, NANGOK)
    const steps = within(screen.getByRole('list', { name: '후보가 줄어든 단계' })).getAllByRole('listitem')
    expect(steps.map((li) => li.textContent)).toEqual(['후보 건물 10', '선호 면적 8', '예산 4 여기서 5개 미만', '통근 3'])
  })

  it('shows the empty case with its reason when no building is left', () => {
    const state = success({ ...REQ, budget: { max_deposit: 0, max_rent: 10 } })
    setup(state)
    expect(screen.getByText('조건에 맞는 건물 후보가 없어요.')).toBeInTheDocument()
    expect(screen.getByText(/예산 안 건물이 적어요/)).toBeInTheDocument()
    expect(screen.queryByRole('list', { name: '건물 후보 목록' })).not.toBeInTheDocument()
  })

  it('says when the rent model could not be read and every expectation is the recent median', () => {
    const state = success()
    setup({ ...state, meta: { ...state.meta, sources: { ...state.meta.sources, rent_model: null, rent_model_status: 'unavailable' } } })
    expect(screen.getByText(/예상 월세 모델을 읽지 못해/)).toBeInTheDocument()
  })

  it('says so and offers a retry when the answer has no entry for this dong', async () => {
    const { onRetry, user } = setup(success(), '1111053000')
    expect(screen.getByText('이 동의 건물 후보를 받지 못했어요.')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: '건물 후보 다시 시도' }))
    expect(onRetry).toHaveBeenCalledTimes(1)
  })

  it('says nothing while idle (no endless "찾는 중")', () => {
    setup({ status: 'idle' })
    expect(screen.getByRole('status')).toHaveTextContent('')
  })

  it('announces loading politely', () => {
    setup({ status: 'loading' })
    expect(screen.getByRole('status')).toHaveTextContent('건물 후보를 찾는 중…')
  })

  it('shows an error with its API message and retries on demand, including a 429', async () => {
    const { onRetry, user } = setup({
      status: 'error',
      error: { kind: 'server', code: 'BAD_RESPONSE', status: 429, message: '요청이 많아 잠시 막혔어요. 잠시 후 다시 시도해 주세요.', fields: [] },
    })
    expect(screen.getByRole('alert')).toHaveTextContent('서버 오류(429) 요청이 많아 잠시 막혔어요.')
    await user.click(screen.getByRole('button', { name: '건물 후보 다시 시도' }))
    expect(onRetry).toHaveBeenCalledTimes(1)
  })

  it('names the fields of a 422 in words', () => {
    setup({ status: 'error', error: { kind: 'validation', code: 'VALIDATION_ERROR', status: 422, message: '입력값을 확인해 주세요.', fields: ['min_build_year', 'adm_cd10s.0'] } })
    expect(screen.getByRole('alert')).toHaveTextContent('조건 확인 입력값을 확인해 주세요. · 건축연도, 대상 동')
  })

  it.each([
    [false, 'smooth'],
    [true, 'auto'],
  ])('scrolls the chosen row into view (reduced motion %s → %s)', (reduce, behavior) => {
    vi.stubGlobal('matchMedia', (q: string) => ({ matches: reduce && q.includes('reduce') }))
    const scroll = vi.fn()
    Element.prototype.scrollIntoView = scroll
    try {
      const state = success()
      const second = state.dongs[0].buildings[1]
      const { rerender } = render(<BuildingList state={state} admCd10={CHEONGNYONG} selectedId={null} onSelect={() => {}} onRetry={() => {}} />)
      rerender(<BuildingList state={state} admCd10={CHEONGNYONG} selectedId={second.building_id} onSelect={() => {}} onRetry={() => {}} />)
      expect(scroll).toHaveBeenCalledWith({ block: 'nearest', behavior })
      expect(scroll.mock.contexts.at(-1)).toBe(item(second.name))
    } finally {
      delete (Element.prototype as Partial<Element>).scrollIntoView
      vi.unstubAllGlobals()
    }
  })

  it('selects a building from its row button and shows which one is selected', async () => {
    const state = success()
    const first = state.dongs[0].buildings[0]
    const { onSelect, user } = setup(state, CHEONGNYONG, first.building_id)
    const buttons = within(screen.getByRole('list', { name: '건물 후보 목록' })).getAllByRole('button')
    expect(buttons[0]).toHaveAttribute('aria-pressed', 'true')
    expect(buttons[1]).toHaveAttribute('aria-pressed', 'false')
    await user.click(buttons[1])
    expect(onSelect).toHaveBeenCalledWith(state.dongs[0].buildings[1].building_id)
  })
})
