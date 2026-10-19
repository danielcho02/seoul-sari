import { render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import geoRaw from '../../public/data/adm_dong_20260701.geojson?raw'
import { recommendNow } from '../api/mockClient'
import type { Area } from '../api/types'
import { INITIAL_FORM, PRESET_DESTINATIONS, toRequest } from '../lib/form'
import ResultRail from './ResultRail'

const res = recommendNow(toRequest({ ...INITIAL_FORM, destination: PRESET_DESTINATIONS[0] }))
if (!res.success) throw new Error('fixture')
const AREAS: Area[] = res.data.areas // P1: 9곳 중 7곳이 관악구

beforeEach(() => {
  vi.stubGlobal('fetch', vi.fn(async () => new Response(geoRaw)))
})

afterEach(() => {
  vi.unstubAllGlobals()
})

function setup() {
  render(<ResultRail areas={AREAS} selectedId={null} onSelect={vi.fn()} onHover={vi.fn()} />)
  return within(screen.getByRole('list', { name: '추천 동 순위' })).getAllByRole('button')
}

describe('ResultRail', () => {
  it('shows each dong’s own silhouette instead of repeating the gu photo', async () => {
    const items = setup()
    for (const item of items) expect(item.querySelector('img')).toBeNull()
    await waitFor(() => expect(items[0].querySelector('.silhouette path')).not.toBeNull())
    const shapes = items.map((item) => item.querySelector('.silhouette path')?.getAttribute('d'))
    expect(new Set(shapes).size).toBe(AREAS.length)
  })

  it('adds a muted second line with commute and station walk, and marks stations over 1 km', () => {
    const items = setup()
    const first = items[0] // 낙성대동
    expect(within(first).getByText('통근 11분 · 역 도보 7분')).toHaveClass('rail-meta')
    expect(first).toHaveAccessibleName('1위 관악구 낙성대동 월세 48만원, 통근 11분, 역 도보 7분')

    // hover·초점 때 둘째 줄을 대신하는 경로 도식(장식이라 읽지 않는다).
    const compact = first.querySelector('.route-strip.is-compact')!
    expect(compact).toHaveAttribute('aria-hidden', 'true')
    expect(compact.querySelector('.line-badge')).toHaveTextContent('2')

    const far = items.find((b) => b.textContent?.includes('난곡동'))!
    expect(far).toHaveTextContent('통근 36분 · 역 도보 17분')
    expect(far).toHaveTextContent('역 1km+')
    expect(far).toHaveAccessibleName(/역에서 1km 넘게 멂/)
  })
})
