import { render, screen, within } from '@testing-library/react'
import userEvent, { type UserEvent } from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import geoRaw from '../public/data/adm_dong_20260701.geojson?raw'
import guRaw from '../public/data/gu_20260701.geojson?raw'
import subwayRaw from '../public/data/subway_osm.geojson?raw'
import App from './App'
import { createMockRecommend, createMockRecommendBuildings, mockClient } from './api/mockClient'
import type { Area } from './api/types'
import { DongPins } from './components/MapPins'
import { markerFits } from './lib/mapFocus'
import { placeMarkers } from './lib/markers'

// PR B(QA Q3·Q4): 멀리 본 지도에서 접힌 점끼리 겹치지 않고(겹치면 묶음 "외 n곳"), 건물 핀은 동·역 단계에서
// 가까이 볼 때만 보인다(결정 3). 지도 칸 크기만 1000×900으로 주고(테스트마다 바꿀 수 있다), 데스크톱 폭·움직임 줄이기로 본다.
let frameSize = { width: 1000, height: 900 }
beforeEach(() => {
  frameSize = { width: 1000, height: 900 }
  window.history.replaceState(null, '')
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string) =>
      url.endsWith('.geojson')
        ? new Response(url.includes('/subway_') ? subwayRaw : url.includes('/gu_') ? guRaw : geoRaw)
        : Response.json({ status: 'ok' }),
    ),
  )
  vi.stubGlobal('matchMedia', () => ({ matches: true, addEventListener() {}, removeEventListener() {} }))
  const original = HTMLElement.prototype.getBoundingClientRect
  vi.spyOn(HTMLElement.prototype, 'getBoundingClientRect').mockImplementation(function (this: HTMLElement) {
    return this.classList.contains('map-frame') ? DOMRect.fromRect({ x: 0, y: 0, ...frameSize }) : original.call(this)
  })
})

afterEach(() => {
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
})

// 넓은 예산: 결과 동의 저장 좌표 아파트가 건물 핀으로 나온다.
async function searchWide(user: UserEvent) {
  render(<App client={{ ...mockClient, recommend: createMockRecommend(0), recommendBuildings: createMockRecommendBuildings(0) }} />)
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

const where = (i: number) => within(screen.getByRole('group', { name: '지도 범위' })).getAllByRole('button')[i]

// 접힌 점의 화면 자리(px). li의 transform: translate(x, y)
function dotCenters(): [number, number][] {
  return Array.from(document.querySelectorAll<HTMLElement>('.pins li'))
    .filter((li) => li.querySelector('.is-dot'))
    .map((li) => (li.style.transform.match(/-?[\d.]+/g) ?? []).map(Number) as [number, number])
}

describe('pin layout at a distance', () => {
  it('opens a single edge dot by click or Enter when there is no room to expand it', async () => {
    const user = userEvent.setup()
    const area = { adm_cd10: '1', rank: 1, name: '낙성대동', rent: { median_rent: 48 } } as Area
    const pins = [{ area, at: { x: 150, y: 26, style: {} }, label: '1 · 48만' }]
    const layout = placeMarkers(pins, [], null, new Set(), (box) => markerFits(box, { w: 578, h: 280 }, true, true))
    const onSelect = vi.fn()
    const onReveal = vi.fn()
    render(<DongPins pins={pins} layout={layout} selectedId={null} hoveredId={null}
      onSelect={onSelect} onReveal={onReveal} onHover={vi.fn()} onZoomAt={vi.fn()} />)

    const dot = screen.getByRole('button', { name: /1위 낙성대동/ })
    expect(dot).toHaveClass('is-dot')
    await user.click(dot)
    await user.keyboard('{Enter}')
    expect(onSelect.mock.calls).toEqual([['1'], ['1']])
    expect(onReveal).not.toHaveBeenCalled()
  })

  it('never lets two collapsed dots sit on each other at the 서울 level, and names the merged ones', async () => {
    const user = userEvent.setup()
    const rail = await searchWide(user)
    await user.click(rail[0])
    await user.click(where(0))
    const dots = dotCenters()
    // 상자끼리 겹침을 보므로 가로·세로 중 큰 쪽 거리(24px 간격)로 잰다.
    for (let i = 0; i < dots.length; i++)
      for (let j = i + 1; j < dots.length; j++) expect(Math.max(Math.abs(dots[i][0] - dots[j][0]), Math.abs(dots[i][1] - dots[j][1]))).toBeGreaterThanOrEqual(24)
    const pins = within(screen.getByRole('list', { name: '지도 핀' })).getAllByRole('button')
    expect(pins.some((p) => /외 \d+곳/.test(p.getAttribute('aria-label') ?? ''))).toBe(true)
  })

  it('zooms in when a stacked dot is pressed, also right after hovering it (리뷰 HIGH)', async () => {
    // 짧은 데스크톱에서 상세 패널을 열어 지도 폭이 줄면 서울 보기에 묶음 점이 생긴다.
    frameSize = { width: 500, height: 360 }
    const user = userEvent.setup()
    const rail = await searchWide(user)
    await user.click(rail[0])
    await user.click(where(0))
    const vb = () => Number(screen.getByRole('img', { name: '서울 행정동 지도' }).getAttribute('viewBox')!.split(' ')[2])
    const stack = within(screen.getByRole('list', { name: '지도 핀' }))
      .getAllByRole('button')
      .find((b) => b.classList.contains('is-stack'))
    expect(stack).toBeDefined()
    const before = vb()
    await user.hover(stack!)
    // 올려도 알약으로 펼치지 않는다(펼치면 자리가 움직여 누를 수 없다).
    expect(stack).toHaveAccessibleName(/눌러서 확대/)
    await user.click(screen.getAllByRole('button').find((b) => b.getAttribute('aria-label') === stack!.getAttribute('aria-label'))!)
    expect(vb()).toBeLessThan(before)
  })

  it('shows building pins only when a dong is opened up close', async () => {
    const user = userEvent.setup()
    const rail = await searchWide(user)
    await user.click(rail[0])
    expect(await screen.findByRole('list', { name: '건물 핀' })).toBeInTheDocument()
    await user.click(where(1))
    expect(screen.queryByRole('list', { name: '건물 핀' })).not.toBeInTheDocument()
    await user.click(where(2))
    expect(screen.getByRole('list', { name: '건물 핀' })).toBeInTheDocument()
    // 동 단계에서도 직접 멀리 물러나면 숨긴다.
    for (let i = 0; i < 4; i++) await user.click(screen.getByRole('button', { name: '지도 축소' }))
    expect(screen.queryByRole('list', { name: '건물 핀' })).not.toBeInTheDocument()
  })

  it('opens a long-route dong without building pins until the user zooms in once (결정 3 그대로)', async () => {
    frameSize = { width: 800, height: 400 }
    const user = userEvent.setup()
    const rail = await searchWide(user)
    expect(rail[4]).toHaveAccessibleName(/대학동/)
    await user.click(rail[4])
    // 목록이 온 뒤에 본다(핀 데이터가 아직 없어서 핀이 없는 것과 가리지 않는다).
    await screen.findByRole('list', { name: '건물 후보 목록' })
    // 경로 전체를 맞춘 보기는 BUILDING_MAX_VIEW_W보다 넓어 건물 핀을 찍지 않는다.
    expect(screen.queryByRole('list', { name: '건물 핀' })).not.toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: '지도 확대' }))
    expect(screen.getByRole('list', { name: '건물 핀' })).toBeInTheDocument()
  })
})

describe('the top pick on the first view (browser QA F1)', () => {
  it('gives rank 1 its own pill even when it sits beside the destination', async () => {
    // 브라우저 QA(1280×800, 지도 칸 1246×658): 목적지 알약이 먼저 자리를 잡아 1위 낙성대동이 다른 동의 "외 1곳"에 묶였다.
    frameSize = { width: 1246, height: 658 }
    const user = userEvent.setup()
    await searchWide(user)
    const top = within(screen.getByRole('list', { name: '지도 핀' })).getByRole('button', { name: /^1위 / })
    expect(top).not.toHaveClass('is-dot')
  })
})

describe('station labels under the pins (QA Q5)', () => {
  it('drops a station name that a pin covers and keeps the open ones', async () => {
    frameSize = { width: 500, height: 360 }
    const user = userEvent.setup()
    const rail = await searchWide(user)
    expect(rail[0]).toHaveAccessibleName(/낙성대동/)
    await user.click(rail[0])
    await screen.findByRole('list', { name: '건물 후보 목록' })
    // 이 보기에서는 핀이 낙성대역 이름표를 덮는다. 덮는 자리를 지도에서 StationLabels로 넘기지 않으면 둘 다 보인다.
    // 목적지 점은 알약만 피하고 역 이름표는 지우지 않는다(목적지 이름이 가려질 때도 그 역 이름은 남는다).
    const labels = () => Array.from(document.querySelectorAll('.station-label'), (t) => t.textContent)
    expect(labels()).toEqual(['서울대입구'])
    // 역 단계로 더 가까이 가면 두 이름표 모두 빈 자리에 있어 남는다. 덮는 자리를 지도 좌표로 바꾸지 않으면(/ px) 하나가 빠진다.
    await user.click(where(3))
    expect(labels()).toEqual(['낙성대', '서울대입구'])
  })
})
