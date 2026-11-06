import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import geoRaw from '../public/data/adm_dong_20260701.geojson?raw'
import guRaw from '../public/data/gu_20260701.geojson?raw'
import subwayRaw from '../public/data/subway_osm.geojson?raw'
import App from './App'
import { mockClient } from './api/mockClient'

// 관악구는 구 사진이 있고, 동 사진은 낙성대동만 있다고 둔다(코드 목록은 빌드 때 credits.json에서 만든다).
vi.mock('virtual:photo-index', () => ({ gu: ['11620'], dong: ['1162058500'] }))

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

const heroImg = () => screen.getByRole('region', { name: /상세$/ }).querySelector('.detail-media img')

describe('detail hero photo is the dong’s own photo', () => {
  it('shows the dong photo when it exists and only the silhouette when it does not, never the gu photo', async () => {
    const user = userEvent.setup()
    render(<App client={mockClient} />)
    await user.selectOptions(screen.getByRole('combobox', { name: '목적지' }), '서울대입구역 (2호선)')
    await user.click(screen.getByRole('button', { name: '동네 찾기' }))
    const rail = () => within(screen.getByRole('list', { name: '추천 동 순위' }))
    await screen.findByRole('list', { name: '추천 동 순위' })

    await user.click(rail().getByRole('button', { name: /관악구 낙성대동 / }))
    const img = heroImg()!
    expect(img).toHaveAttribute('src', '/media/dong/1162058500.webp')
    expect(img).toHaveAttribute('width', '960')
    expect(img).toHaveAttribute('height', '600')
    expect(img).toHaveAttribute('alt', '')

    await user.click(screen.getByRole('button', { name: '닫기' }))
    await user.click(rail().getByRole('button', { name: /관악구 청룡동 / }))
    expect(screen.getByRole('region', { name: '관악구 청룡동 상세' })).toBeInTheDocument()
    expect(heroImg()).toBeNull()
    expect(document.querySelector('img[src*="/media/gu/"]')).toBeNull()
  })
})
