import { render, screen, within } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import type { Area } from '../api/types'
import { badgeInk, LINE_STYLES } from '../lib/lines'
import RouteStrip from './RouteStrip'

type Commute = Area['commute']

// 서울역 → (1호선) → 시청 환승 → (2호선) → 을지로입구
const TWO_RIDES: Commute = {
  minutes: 15,
  transfers: 1,
  mode: 'subway',
  legs: [
    { mode: 'walk', minutes: 4, to_station: '서울역' },
    { mode: 'ride', line: '1', from_station: '서울역', to_station: '시청', stops: 1, minutes: 2 },
    { mode: 'transfer', station: '시청', minutes: 4 },
    { mode: 'ride', line: '2', from_station: '시청', to_station: '을지로입구', stops: 1, minutes: 2 },
    { mode: 'walk', minutes: 3, from_station: '을지로입구' },
  ],
}

const ONE_RIDE: Commute = {
  minutes: 11,
  transfers: 0,
  mode: 'subway',
  legs: [
    { mode: 'walk', minutes: 7, to_station: '낙성대' },
    { mode: 'ride', line: '2', from_station: '낙성대', to_station: '서울대입구', stops: 1, minutes: 2 },
    { mode: 'walk', minutes: 2, from_station: '서울대입구' },
  ],
}

const WALK_ONLY: Commute = { minutes: 12, transfers: 0, mode: 'walk_only', legs: [{ mode: 'walk', minutes: 12 }] }

function legs(commute: Commute) {
  render(<RouteStrip commute={commute} />)
  return within(screen.getByRole('list', { name: '경로' })).getAllByRole('listitem')
}

describe('RouteStrip (full)', () => {
  it('reads a two-ride route leg by leg, with the transfer ring between the coloured rides', () => {
    const items = legs(TWO_RIDES)
    expect(items).toHaveLength(5)

    expect(items[0].querySelector('svg.icon')).not.toBeNull()
    expect(items[0]).toHaveTextContent('도보 4분')

    expect(items[1]).toHaveTextContent('서울역 → 시청')
    expect(items[1]).toHaveTextContent('1정거장 · 2분')
    expect(items[1].style.getPropertyValue('--line-color')).toBe(LINE_STYLES['1'].color)

    expect(items[2].querySelector('.transfer-ring')).toHaveAttribute('aria-hidden', 'true')
    expect(items[2]).toHaveTextContent('환승 4분')

    expect(items[3]).toHaveTextContent('시청 → 을지로입구')
    expect(items[4]).toHaveTextContent('도보 3분')

    // 다리마다 보이는 분은 입력 그대로다.
    TWO_RIDES.legs.forEach((leg, i) => expect(items[i]).toHaveTextContent(`${leg.minutes}분`))

    const total = screen.getByText('15분 · 환승 1')
    expect(total).toHaveClass('route-total', 'num')
  })

  it('gives each badge its short label, its full line name for assistive tech, and the higher-contrast ink', () => {
    const items = legs(TWO_RIDES)
    const one = items[1].querySelector<HTMLElement>('.line-badge')!
    const two = items[3].querySelector<HTMLElement>('.line-badge')!

    expect(within(one).getByText('1')).toHaveAttribute('aria-hidden', 'true')
    expect(within(one).getByText('1호선')).toHaveClass('sr-only')
    expect(within(two).getByText('2호선')).toHaveClass('sr-only')

    expect(one).toHaveStyle({ backgroundColor: LINE_STYLES['1'].color, color: '#ffffff' })
    expect(two).toHaveStyle({ backgroundColor: LINE_STYLES['2'].color, color: badgeInk(LINE_STYLES['2'].color) })
  })

  it('shows 환승 0 for a single ride', () => {
    const items = legs(ONE_RIDE)
    expect(items).toHaveLength(3)
    expect(items[1]).toHaveTextContent('2호선')
    expect(items[1]).toHaveTextContent('낙성대 → 서울대입구')
    expect(screen.getByText('11분 · 환승 0')).toBeInTheDocument()
  })

  it('says 걸어서 N분 for a walk-only route, without a transfer count', () => {
    const items = legs(WALK_ONLY)
    expect(items).toHaveLength(1)
    expect(items[0]).toHaveTextContent('걸어서 12분')
    expect(items[0].querySelector('svg.icon')).not.toBeNull()
    expect(screen.queryByText(/환승/)).toBeNull()
  })
})

describe('RouteStrip (compact)', () => {
  function strip(commute: Commute) {
    const { container } = render(<RouteStrip commute={commute} variant="compact" />)
    return container.querySelector<HTMLElement>('.route-strip.is-compact')!
  }

  it('is one hidden line with one element per leg', () => {
    const el = strip(TWO_RIDES)
    expect(el).toHaveAttribute('aria-hidden', 'true')
    expect(screen.queryByRole('list')).toBeNull()
    expect(el.children).toHaveLength(TWO_RIDES.legs.length)

    const [walkIn, ride1, transfer, ride2, walkOut] = Array.from(el.children)
    expect(walkIn.querySelector('svg.icon')).not.toBeNull()
    expect(walkIn).toHaveTextContent(/^4$/)
    expect(ride1.querySelector('.line-badge')).not.toBeNull()
    expect(ride1).toHaveTextContent('1정거장')
    expect(transfer.querySelector('.transfer-ring')).not.toBeNull()
    expect(ride2).toHaveTextContent('1정거장')
    expect(walkOut).toHaveTextContent(/^3$/)
  })

  it('shows minutes for a walk-only route', () => {
    const el = strip(WALK_ONLY)
    expect(el.children).toHaveLength(1)
    expect(el).toHaveTextContent('12분')
  })
})

describe('RouteStrip (unknown line from the API)', () => {
  it('draws a line id it does not know as a neutral grey badge labelled with the id', () => {
    const legs = [
      { mode: 'walk', to_station: '가', minutes: 3 },
      { mode: 'ride', line: '김포골드', from_station: '가', to_station: '나', stops: 2, minutes: 6 },
    ] as unknown as Area['commute']['legs']
    render(<RouteStrip commute={{ minutes: 9, transfers: 0, mode: 'subway', legs }} />)
    const badge = within(screen.getByRole('list', { name: '경로' })).getByText('김포골드', { selector: '.sr-only' }).closest('.line-badge') as HTMLElement
    expect(badge.style.background).toBe('rgb(107, 114, 128)')
  })
})
