import { fireEvent, render, screen, within } from '@testing-library/react'
import userEvent, { type UserEvent } from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import geoRaw from '../public/data/adm_dong_20260701.geojson?raw'
import guRaw from '../public/data/gu_20260701.geojson?raw'
import subwayRaw from '../public/data/subway_osm.geojson?raw'
import App from './App'
import { createMockRecommend, createMockRecommendBuildings, mockClient } from './api/mockClient'

// PR A(QA Q1·Q2·Q6): 지도를 직접 확대·이동하고, 위치 줄·"전체 보기"·새 검색 때만 포커스로 다시 맞춘다(결정 2).
// jsdom에는 레이아웃이 없어 지도 칸 크기만 1000×600으로 준다(다른 요소는 그대로).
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
  const original = HTMLElement.prototype.getBoundingClientRect
  vi.spyOn(HTMLElement.prototype, 'getBoundingClientRect').mockImplementation(function (this: HTMLElement) {
    return this.classList.contains('map-frame') ? DOMRect.fromRect({ x: 0, y: 0, width: 1000, height: 600 }) : original.call(this)
  })
})

afterEach(() => {
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
})

async function search(user: UserEvent) {
  render(<App client={{ ...mockClient, recommend: createMockRecommend(0), recommendBuildings: createMockRecommendBuildings(0) }} />)
  await user.selectOptions(screen.getByRole('combobox', { name: '목적지' }), '서울대입구역 (2호선)')
  await user.click(screen.getByRole('button', { name: '동네 찾기' }))
  return within(await screen.findByRole('list', { name: '추천 동 순위' })).getAllByRole('button')
}

const viewBox = () => (screen.getByRole('img', { name: '서울 행정동 지도' }).getAttribute('viewBox') ?? '').split(' ').map(Number)
const mapRegion = () => screen.getByRole('region', { name: '지도' })

describe('map camera in the app', () => {
  it('zooms with the + and − buttons', async () => {
    const user = userEvent.setup()
    await search(user)
    const before = viewBox()[2]
    await user.click(screen.getByRole('button', { name: '지도 확대' }))
    expect(viewBox()[2]).toBeLessThan(before)
    await user.click(screen.getByRole('button', { name: '지도 축소' }))
    await user.click(screen.getByRole('button', { name: '지도 축소' }))
    expect(viewBox()[2]).toBeGreaterThan(before)
  })

  it('makes the map focusable and moves it with the arrow keys', async () => {
    const user = userEvent.setup()
    await search(user)
    const region = mapRegion()
    expect(region).toHaveAttribute('tabindex', '0')
    const x = viewBox()[0]
    fireEvent.keyDown(region, { key: 'ArrowRight' })
    expect(viewBox()[0]).toBeGreaterThan(x)
  })

  it('keeps a view the user moved when another dong opens, and refits on 전체 보기', async () => {
    const user = userEvent.setup()
    const rail = await search(user)
    await user.click(screen.getByRole('button', { name: '지도 확대' }))
    const moved = viewBox()
    await user.click(rail[1])
    expect(viewBox()).toEqual(moved)
    // 직접 움직였으면 서울 단계가 아니어도 "전체 보기"가 있다.
    await user.click(screen.getByRole('button', { name: '전체 보기' }))
    expect(viewBox()).not.toEqual(moved)
  })

  it('refits when a level on the location line is chosen', async () => {
    const user = userEvent.setup()
    const rail = await search(user)
    await user.click(rail[0])
    fireEvent.keyDown(mapRegion(), { key: 'ArrowLeft' })
    const moved = viewBox()
    // 위치 줄: 서울특별시 · 구 · 동 · 역 차례
    await user.click(within(screen.getByRole('group', { name: '지도 범위' })).getAllByRole('button')[2])
    expect(viewBox()).not.toEqual(moved)
  })

  // 리뷰(santa C): 새 검색은 직접 움직인 보기를 버리고 결과 범위로 다시 맞춘다.
  it('refits on a new search', async () => {
    const user = userEvent.setup()
    await search(user)
    const fitted = viewBox()
    await user.click(screen.getByRole('button', { name: '지도 확대' }))
    expect(viewBox()).not.toEqual(fitted)
    await user.click(screen.getByRole('button', { name: /^조건 바꾸기/ }))
    const sheet = screen.getByRole('dialog', { name: '조건' })
    const rent = within(sheet).getByRole('textbox', { name: '최대 월세 (만원)' })
    await user.clear(rent)
    await user.type(rent, '61')
    await within(sheet).findByRole('textbox', { name: '최대 월세 (만원)' })
    await new Promise((r) => setTimeout(r, 400))
    expect(viewBox()).toEqual(fitted)
  })

  it('names the map region and describes its keys separately (screen readers keep browse mode)', async () => {
    const user = userEvent.setup()
    await search(user)
    const region = screen.getByRole('region', { name: '지도' })
    expect(region).toHaveAttribute('tabindex', '0')
    expect(region).toHaveAccessibleDescription(/방향키로 이동/)
  })

  it('shows Seoul large at the 서울 level even with the detail open on a wide screen (QA Q2)', async () => {
    // 데스크톱 폭(패널 420px이 지도를 덮는 배치)으로 본다. 움직임 줄이기도 켜서 트윈 없이 바로 잰다.
    vi.stubGlobal('matchMedia', () => ({ matches: true, addEventListener() {}, removeEventListener() {} }))
    const user = userEvent.setup()
    const rail = await search(user)
    await user.click(rail[0])
    await user.click(within(screen.getByRole('group', { name: '지도 범위' })).getByRole('button', { name: /서울특별시/ }))
    // 지도 전체 폭(지도 좌표 약 1000)이 화면 폭 1000px의 절반 넘게 그려진다.
    expect(1000 / viewBox()[2]).toBeGreaterThan(0.5)
    // 넓은 화면은 목록과 지도를 함께 보므로 위치 줄이 보기를 바꾸지 않는다(브라우저 QA F2는 좁은 화면만).
    expect(screen.getByRole('main')).toHaveClass('view-list')
  })
})
