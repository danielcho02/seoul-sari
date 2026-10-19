import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import geoRaw from '../../public/data/adm_dong_20260701.geojson?raw'
import guRaw from '../../public/data/gu_20260701.geojson?raw'
import { recommendNow } from '../api/mockClient'
import type { Area } from '../api/types'
import { INITIAL_FORM, PRESET_DESTINATIONS, toRequest } from '../lib/form'
import SeoulMap from './SeoulMap'

const res = recommendNow(toRequest({ ...INITIAL_FORM, destination: PRESET_DESTINATIONS[2] }))
if (!res.success) throw new Error('fixture')
const AREAS: Area[] = res.data.areas // P3 결과 10곳

beforeEach(() => {
  vi.stubGlobal('fetch', vi.fn(async (url: string) => new Response(url.includes('/gu_') ? guRaw : geoRaw)))
})

afterEach(() => {
  vi.unstubAllGlobals()
})

function setup(props: Partial<Parameters<typeof SeoulMap>[0]> = {}) {
  const handlers = { onSelect: vi.fn(), onHover: vi.fn(), onClear: vi.fn() }
  const view = render(<SeoulMap areas={AREAS} selectedId={null} hoveredId={null} {...handlers} {...props} />)
  return { ...handlers, ...view }
}

describe('SeoulMap', () => {
  it('draws all 427 dongs from the boundary file without Kakao', async () => {
    const { container } = setup()
    await screen.findByRole('img', { name: '서울 행정동 지도' })
    expect(container.querySelectorAll('path.dong')).toHaveLength(427)
    expect(container.querySelectorAll('path.dong[data-score]')).toHaveLength(AREAS.length)
    expect(fetch).toHaveBeenCalledWith('/data/adm_dong_20260701.geojson')
  })

  it('outlines the 25 gu and names them only at whole-city zoom', async () => {
    const { container, rerender } = setup({ areas: [] })
    await screen.findByRole('img', { name: '서울 행정동 지도' })
    expect(container.querySelectorAll('path.gu')).toHaveLength(25)
    expect(screen.queryByRole('list', { name: '점수 구간' })).not.toBeInTheDocument()
    const names = Array.from(container.querySelectorAll('text.gu-label')).map((t) => t.textContent)
    expect(names).toContain('관악구')
    expect(names.length).toBeGreaterThan(15)

    rerender(<SeoulMap areas={AREAS} selectedId={AREAS[0].adm_cd10} hoveredId={null} onSelect={vi.fn()} onHover={vi.fn()} onClear={vi.fn()} />)
    expect(container.querySelectorAll('text.gu-label')).toHaveLength(0)
    expect(container.querySelectorAll('path.gu')).toHaveLength(25)
  })

  it('pins the top 9 in rank order as buttons showing rank and median rent', async () => {
    setup()
    const pins = within(await screen.findByRole('list', { name: '지도 핀' })).getAllByRole('button')
    expect(pins).toHaveLength(9)
    expect(pins[0]).toHaveTextContent(`1 · ${AREAS[0].rent.median_rent}만`)
    expect(pins[0]).toHaveAccessibleName(`1위 ${AREAS[0].name}, ${AREAS[0].rent.median_rent}만원`)
    expect(pins.map((p) => p.textContent?.split(' · ')[0])).toEqual(['1', '2', '3', '4', '5', '6', '7', '8', '9'])
  })

  it('selects an area from its pin or its polygon, but not from a dong outside the results', async () => {
    const user = userEvent.setup()
    const { container, onSelect } = setup()
    const pins = within(await screen.findByRole('list', { name: '지도 핀' })).getAllByRole('button')
    await user.click(pins[1])
    expect(onSelect).toHaveBeenLastCalledWith(AREAS[1].adm_cd10)

    fireEvent.click(container.querySelector(`path[data-code="${AREAS[2].adm_cd10}"]`)!)
    expect(onSelect).toHaveBeenLastCalledWith(AREAS[2].adm_cd10)
    fireEvent.click(container.querySelector('path[data-code="1111051500"]')!) // 청운효자동: 결과 밖
    expect(onSelect).toHaveBeenCalledTimes(2)
  })

  it('reports polygon hover for result dongs and marks the hovered pin', async () => {
    const { container, onHover, rerender } = setup()
    await screen.findByRole('list', { name: '지도 핀' })
    fireEvent.pointerOver(container.querySelector(`path[data-code="${AREAS[0].adm_cd10}"]`)!)
    expect(onHover).toHaveBeenLastCalledWith(AREAS[0].adm_cd10)
    fireEvent.pointerLeave(container.querySelector('g.dongs')!)
    expect(onHover).toHaveBeenLastCalledWith(null)

    rerender(<SeoulMap areas={AREAS} selectedId={null} hoveredId={AREAS[0].adm_cd10} onSelect={vi.fn()} onHover={vi.fn()} onClear={vi.fn()} />)
    expect(screen.getByRole('button', { name: new RegExp(`^1위 ${AREAS[0].name},`) })).toHaveAttribute('data-state', 'hover')
  })

  it('zooms to the selected dong and offers 전체 보기', async () => {
    const { container, rerender, onClear } = setup()
    const svg = await screen.findByRole('img', { name: '서울 행정동 지도' })
    expect(svg.getAttribute('viewBox')).toMatch(/^0 0 1000 /)
    expect(screen.queryByRole('button', { name: '전체 보기' })).not.toBeInTheDocument()

    rerender(<SeoulMap areas={AREAS} selectedId={AREAS[0].adm_cd10} hoveredId={null} onSelect={vi.fn()} onHover={vi.fn()} onClear={onClear} />)
    expect(svg.getAttribute('viewBox')).not.toMatch(/^0 0 1000 /)
    expect(screen.getByRole('button', { name: new RegExp(`^1위 ${AREAS[0].name},`) })).toHaveAttribute('aria-pressed', 'true')
    expect(container.querySelector('path.dong-focus')).not.toBeNull()
    await userEvent.setup().click(screen.getByRole('button', { name: '전체 보기' }))
    expect(onClear).toHaveBeenCalled()
  })

  it('shows a score legend and dims while loading', async () => {
    const { container } = setup({ dimmed: true })
    await screen.findByRole('img', { name: '서울 행정동 지도' })
    expect(screen.getByRole('list', { name: '점수 구간' })).toHaveTextContent('80')
    expect(container.querySelector('.map')).toHaveClass('is-dimmed')
  })

  it('collapses overlapping lower-ranked pins to dots inside the overlay-free area; a tap reveals, a second tap selects', async () => {
    // 지도 틀을 360×300으로 잰 것처럼 만든다(핀 위치를 픽셀로 계산하게).
    const W = 360
    const H = 300
    const rect = (w: number, h: number) => ({ width: w, height: h, top: 0, left: 0, right: w, bottom: h, x: 0, y: 0, toJSON: () => ({}) }) as DOMRect
    const spy = vi.spyOn(HTMLElement.prototype, 'getBoundingClientRect').mockImplementation(function (this: HTMLElement) {
      return this.classList.contains('map-frame') ? rect(W, H) : rect(0, 0)
    })
    const user = userEvent.setup()
    const { onSelect } = setup()
    const list = await screen.findByRole('list', { name: '지도 핀' })
    const pins = () => within(list).getAllByRole('button')
    // 첫 그림은 지도 틀을 재기 전이라 % 자리다. 잰 뒤 px 자리로 바뀔 때까지 기다린다.
    await waitFor(() => expect(list.querySelector('li')?.style.transform).toMatch(/^translate\(/))

    // 지도 위 막대·범례가 덮는 가장자리(좁은 화면: 위 64, 아래 48, 좌우 16px)에는 핀을 두지 않는다.
    for (const li of Array.from(list.querySelectorAll('li'))) {
      const [, x, y] = (li as HTMLElement).style.transform.match(/translate\(([\d.]+)px, ([\d.]+)px\)/)!.map(Number)
      expect(x).toBeGreaterThanOrEqual(16)
      expect(x).toBeLessThanOrEqual(W - 16)
      expect(y).toBeGreaterThanOrEqual(64)
      expect(y).toBeLessThanOrEqual(H - 48)
    }

    const dots = pins().filter((b) => b.classList.contains('is-dot'))
    expect(dots.length).toBeGreaterThan(0)
    // 점은 알약보다 위 층에 그려(li.is-dot) 맨 앞·펼친 알약 밑에 깔려도 누를 수 있다.
    for (const d of dots) expect(d.closest('li')).toHaveClass('is-dot')
    expect(pins()[0]).not.toHaveClass('is-dot')
    expect(pins()[0]).toHaveTextContent(`1 · ${AREAS[0].rent.median_rent}만`)

    const name = dots[0].getAttribute('aria-label')!
    await user.click(dots[0])
    expect(onSelect).not.toHaveBeenCalled()
    const revealed = within(list).getByRole('button', { name })
    expect(revealed).not.toHaveClass('is-dot')
    await user.click(revealed)
    expect(onSelect).toHaveBeenCalledTimes(1)
    spy.mockRestore()
  })

  it('keeps working without a map when the boundary file fails', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => new Response('x', { status: 500 })))
    vi.resetModules()
    const { default: FreshMap } = await import('./SeoulMap')
    render(<FreshMap areas={AREAS} selectedId={null} hoveredId={null} onSelect={vi.fn()} onHover={vi.fn()} onClear={vi.fn()} />)
    expect(await screen.findByText('지도를 불러오지 못했습니다')).toBeInTheDocument()
  })
})
