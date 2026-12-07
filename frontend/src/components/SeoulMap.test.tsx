import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import geoRaw from '../../public/data/adm_dong_20260701.geojson?raw'
import guRaw from '../../public/data/gu_20260701.geojson?raw'
import subwayRaw from '../../public/data/subway_osm.geojson?raw'
import { recommendNow } from '../api/mockClient'
import type { Area, CommuteLeg } from '../api/types'
import { INITIAL_FORM, PRESET_DESTINATIONS, toRequest } from '../lib/form'
import { scoreSteps, stepLabel } from '../lib/format'
import { projectDongs, type DongCollection } from '../lib/geo'
import SeoulMap from './SeoulMap'

const res = recommendNow(toRequest({ ...INITIAL_FORM, destination: PRESET_DESTINATIONS[2] }))
if (!res.success) throw new Error('fixture')
const AREAS: Area[] = res.data.areas // P3 결과 10곳

const SUBWAY = JSON.parse(subwayRaw) as { features: { properties: { kind: string; line?: string; color?: string; transfer?: boolean } }[] }
const STATIONS = SUBWAY.features.filter((f) => f.properties.kind === 'station')
const TRANSFERS = STATIONS.filter((f) => f.properties.transfer)

// 낙성대동에서 강남역까지: 도보 → 2호선 → 강남. 지도 핀 순위와 무관하게 경로만 본다.
const NAKSEONGDAE = '1162058500'
const GANGNAM = { name: '강남역', lat: 37.4979, lng: 127.0276 }
function routed(legs: CommuteLeg[], mode: 'subway' | 'walk_only' = 'subway'): Area {
  const minutes = legs.reduce((s, l) => s + l.minutes, 0)
  const transfers = legs.filter((l) => l.mode === 'transfer').length
  return { ...AREAS[0], adm_cd10: NAKSEONGDAE, name: '관악구 낙성대동', commute: { minutes, transfers, mode, legs } }
}
const TWO_LINES: CommuteLeg[] = [
  { mode: 'walk', to_station: '낙성대', minutes: 7 },
  { mode: 'ride', line: '2', from_station: '낙성대', to_station: '사당', stops: 1, minutes: 3 },
  { mode: 'transfer', station: '사당', minutes: 4 },
  { mode: 'ride', line: '4', from_station: '사당', to_station: '동작', stops: 2, minutes: 8 },
  { mode: 'walk', from_station: '동작', minutes: 5 },
]
const TO_GANGNAM: CommuteLeg[] = [
  { mode: 'walk', to_station: '낙성대', minutes: 7 },
  { mode: 'ride', line: '2', from_station: '낙성대', to_station: '강남', stops: 5, minutes: 12 },
  { mode: 'walk', from_station: '강남', minutes: 2 },
]

beforeEach(() => {
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string) => new Response(url.includes('/subway_') ? subwayRaw : url.includes('/gu_') ? guRaw : geoRaw)),
  )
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

  it('draws only available facility types and distinguishes missing data from zero', async () => {
    const id = AREAS[0].adm_cd10
    const props = { areas: AREAS, selectedId: id, hoveredId: null, onSelect: vi.fn(), onHover: vi.fn(), onClear: vi.fn() }
    const { container, rerender } = render(<SeoulMap {...props} facilities={{ status: 'ready', data: { adm_cd10: id, cctv: null, bell: [{ lat: 37.51, lng: 127.01 }] } }} />)
    await screen.findByRole('img', { name: '서울 행정동 지도' })
    const legend = screen.getByRole('group', { name: '선택한 동 방범시설' })
    expect(legend).toHaveTextContent('CCTV 모름')
    expect(legend).toHaveTextContent('안전비상벨 1개소')
    expect(legend).toHaveTextContent(/대리지표.*행정안전부/)
    expect(legend).toHaveTextContent(/시설 5곳.*독립 자료와의 좌표 대조가 아직 끝나지 않았습니다/)
    expect(container.querySelectorAll('svg .facility-bell')).toHaveLength(1)
    expect(container.querySelectorAll('svg .facility-cctv')).toHaveLength(0)
    rerender(<SeoulMap {...props} facilities={{ status: 'ready', data: { adm_cd10: id, cctv: [], bell: [] } }} />)
    expect(legend).toHaveTextContent('CCTV 0개소')
    expect(legend).toHaveTextContent('안전비상벨 0개소')
    expect(container.querySelectorAll('svg .facility-bell')).toHaveLength(0)
    rerender(<SeoulMap {...props} facilities={{ status: 'ready', data: { adm_cd10: id, cctv: null, bell: null } }} />)
    expect(legend).toHaveTextContent(/CCTV 모름.*안전비상벨 모름/)
    rerender(<SeoulMap {...props} isSample facilities={{ status: 'ready', data: { adm_cd10: id, cctv: [], bell: [] } }} />)
    expect(legend).toHaveTextContent('예시 자료')
    expect(legend).not.toHaveTextContent('독립 자료')
    rerender(<SeoulMap {...props} selectedId={null} />)
    expect(legend).not.toBeInTheDocument()
  })

  it('outlines the 25 gu and names them only at whole-city zoom', async () => {
    const { container, rerender } = setup({ areas: [] })
    await screen.findByRole('img', { name: '서울 행정동 지도' })
    expect(container.querySelectorAll('path.gu')).toHaveLength(25)
    expect(screen.queryByRole('group', { name: '지도 범례' })).not.toBeInTheDocument()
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
    // 누르면 버튼이 사라진다(서울 단계). 초점은 지도에 남는다(body로 떨어지지 않게).
    expect(screen.getByRole('region', { name: '지도' })).toHaveFocus()
  })

  it('shows a low-to-high score legend and dims while loading', async () => {
    const { container } = setup({ dimmed: true })
    await screen.findByRole('img', { name: '서울 행정동 지도' })
    const legend = screen.getByRole('group', { name: '지도 범례' })
    // 결정 D5: 이 검색 결과 안의 3단계와 그 점수 범위. 결과 동은 세 단계를 모두 쓴다.
    const steps = scoreSteps(AREAS.map((a) => a.score))
    expect(legend.querySelectorAll('.ramp-step')).toHaveLength(3)
    expect(legend).toHaveTextContent(new RegExp(`점수.*${steps.ranges.map((r) => stepLabel(r!)).join('.*')}`))
    const tones = new Set(Array.from(container.querySelectorAll('path.dong[data-score]'), (p) => p.getAttribute('class')))
    expect(tones).toEqual(new Set(['dong s0', 'dong s1', 'dong s2']))
    // 경로가 없으면 경로 범례도 없다.
    expect(legend).not.toHaveTextContent('지하철')
    expect(container.querySelector('.map')).toHaveClass('is-dimmed')
  })

  it('draws every subway line once, thin and clipped to the Seoul outline', async () => {
    const { container } = setup({ areas: [] })
    await waitFor(() => expect(container.querySelectorAll('path.line')).toHaveLength(16))
    const two = container.querySelector('path.line[data-line="2"]')!
    expect(two.getAttribute('stroke')?.toLowerCase()).toBe('#00a84d')
    const context = container.querySelector('g.subway')!
    const clipId = context.getAttribute('clip-path')!.match(/^url\(#(.+)\)$/)![1]
    const clip = container.querySelector(`clipPath[id="${clipId}"]`)!
    expect(clip.querySelectorAll('path')).toHaveLength(25)
    expect(context).not.toHaveClass('is-muted')
  })

  it('shows only transfer stations at whole-city zoom and every station once zoomed in', async () => {
    const { container, rerender } = setup({ areas: [] })
    await waitFor(() => expect(container.querySelectorAll('circle.station')).toHaveLength(TRANSFERS.length))
    expect(container.querySelectorAll('circle.station.is-transfer')).toHaveLength(TRANSFERS.length)

    rerender(<SeoulMap areas={AREAS} selectedId={AREAS[0].adm_cd10} hoveredId={null} onSelect={vi.fn()} onHover={vi.fn()} onClear={vi.fn()} />)
    expect(container.querySelectorAll('circle.station')).toHaveLength(STATIONS.length)
  })

  it('draws the selected route: dashed walks, ride legs in line colour over a casing with badges, a transfer marker and labels', async () => {
    const area = routed(TWO_LINES)
    const { container } = setup({ areas: [area], selectedId: area.adm_cd10, destination: { name: '동작역', lat: 37.5029, lng: 126.9802 } })
    const route = await waitFor(() => {
      const el = container.querySelector('g.route')
      expect(el).not.toBeNull()
      return el!
    })
    expect(route.querySelectorAll('path.route-walk')).toHaveLength(2)
    const rides = Array.from(route.querySelectorAll('path.route-ride'))
    expect(rides.map((p) => p.getAttribute('stroke')?.toLowerCase())).toEqual(['#00a84d', '#00a5de'])
    expect(route.querySelectorAll('path.route-casing')).toHaveLength(2)
    expect(Array.from(route.querySelectorAll('.route-badge text')).map((t) => t.textContent)).toEqual(['2', '4'])
    expect(route.querySelectorAll('.route-transfer')).toHaveLength(1)
    expect(route.querySelector('.route-origin')).not.toBeNull()
    // 역 이름은 경로의 승차·환승·하차 역에만 단다.
    const labels = Array.from(container.querySelectorAll('text.station-label')).map((t) => t.textContent)
    expect(labels.sort()).toEqual(['낙성대', '동작', '사당'])
    // 경로 밖 노선은 배경으로 물러난다.
    expect(container.querySelector('g.subway')).toHaveClass('is-muted')
    expect(screen.getByRole('group', { name: '지도 범례' })).toHaveTextContent(/도보.*지하철/)
    expect(container.querySelector('.dest')).toHaveTextContent('동작역')
  })

  it('draws a ride on a line id it does not know in neutral grey instead of failing', async () => {
    const area = routed([
      { mode: 'walk', to_station: '낙성대', minutes: 7 },
      { mode: 'ride', line: '김포골드' as never, from_station: '낙성대', to_station: '서울대입구', stops: 1, minutes: 3 },
    ])
    const { container } = setup({ areas: [area], selectedId: area.adm_cd10, destination: GANGNAM })
    await waitFor(() => expect(container.querySelector('g.route')).not.toBeNull())
    expect(container.querySelector('.route-badge text')).toHaveTextContent('김포골드')
  })

  it('draws a walk-only route as one dashed walk to the destination', async () => {
    const area = routed([{ mode: 'walk', minutes: 12 }], 'walk_only')
    const { container } = setup({ areas: [area], selectedId: area.adm_cd10, destination: GANGNAM })
    await waitFor(() => expect(container.querySelector('g.route')).not.toBeNull())
    expect(container.querySelectorAll('g.route path.route-walk')).toHaveLength(1)
    expect(container.querySelectorAll('g.route path.route-ride')).toHaveLength(0)
  })

  it('fits the whole route, destination included, when an area is selected', async () => {
    const map = projectDongs(JSON.parse(geoRaw) as DongCollection)
    const area = routed(TO_GANGNAM)
    const { container } = setup({ areas: [area], selectedId: area.adm_cd10, destination: GANGNAM })
    await waitFor(() => expect(container.querySelector('g.route')).not.toBeNull())
    const [x, y, w, h] = screen.getByRole('img', { name: '서울 행정동 지도' }).getAttribute('viewBox')!.split(' ').map(Number)
    for (const [px, py] of [map.project(GANGNAM.lng, GANGNAM.lat), map.byCode.get(NAKSEONGDAE)!.label]) {
      expect(px).toBeGreaterThan(x)
      expect(px).toBeLessThan(x + w)
      expect(py).toBeGreaterThan(y)
      expect(py).toBeLessThan(y + h)
    }
  })

  it('animates the route drawing only when motion is allowed', async () => {
    const area = routed(TO_GANGNAM)
    // 테스트 환경에는 matchMedia가 없어 동작 줄이기로 본다: 바로 다 그린다.
    const { container, unmount } = setup({ areas: [area], selectedId: area.adm_cd10, destination: GANGNAM })
    await waitFor(() => expect(container.querySelector('g.route')).not.toBeNull())
    expect(container.querySelector('g.route')).not.toHaveClass('is-drawing')
    unmount()

    vi.stubGlobal('matchMedia', (query: string) => ({ matches: false, media: query, addEventListener: vi.fn(), removeEventListener: vi.fn() }))
    const again = setup({ areas: [area], selectedId: area.adm_cd10, destination: GANGNAM })
    await waitFor(() => expect(again.container.querySelector('g.route')).toHaveClass('is-drawing'))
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

    // 지도 위 막대·범례가 덮는 가장자리(좁은 화면: 위 64, 아래는 두 줄 범례 76, 좌우 16px)에는 핀을 두지 않는다.
    for (const li of Array.from(list.querySelectorAll('li'))) {
      const [, x, y] = (li as HTMLElement).style.transform.match(/translate\(([\d.]+)px, ([\d.]+)px\)/)!.map(Number)
      expect(x).toBeGreaterThanOrEqual(16)
      expect(x).toBeLessThanOrEqual(W - 16)
      expect(y).toBeGreaterThanOrEqual(64)
      expect(y).toBeLessThanOrEqual(H - 76)
    }

    const dots = pins().filter((b) => b.classList.contains('is-dot'))
    expect(dots.length).toBeGreaterThan(0)
    // 점은 알약보다 위 층에 그려(li.is-dot) 맨 앞·펼친 알약 밑에 깔려도 누를 수 있다.
    for (const d of dots) expect(d.closest('li')).toHaveClass('is-dot')
    expect(pins()[0]).not.toHaveClass('is-dot')
    expect(pins()[0]).toHaveTextContent(`1 · ${AREAS[0].rent.median_rent}만`)

    // 묶음 점(외 n곳)은 확대로 펼친다(pinLayout.test). 여기서는 묶이지 않은 점의 펼치기·고르기를 본다.
    const plain = dots.find((d) => !d.classList.contains('is-stack'))!
    const name = plain.getAttribute('aria-label')!
    await user.click(plain)
    expect(onSelect).not.toHaveBeenCalled()
    // 펼친 알약이 그 밑의 점을 묶으면 이름 뒤에 "외 n곳"이 붙는다. 순위·동 이름으로 찾는다.
    const prefix = name.split(',')[0].replace(/ 외 \d+곳.*$/, '')
    const revealed = within(list).getAllByRole('button').find((b) => b.getAttribute('aria-label')?.startsWith(prefix))!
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
