import { render, renderHook, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import geoRaw from '../../public/data/adm_dong_20260701.geojson?raw'
import guRaw from '../../public/data/gu_20260701.geojson?raw'
import SeoulMap from '../components/SeoulMap'
import { useSubway } from './useSubway'

// 노선 파일을 못 받은 경우만 본다(받은 경우는 SeoulMap.test가 실제 파일로 확인한다).
vi.mock('../lib/subwayLayer', async (original) => ({
  ...(await original<typeof import('../lib/subwayLayer')>()),
  loadSubway: () => Promise.reject(new Error('HTTP 404')),
}))

beforeEach(() => {
  vi.stubGlobal('fetch', vi.fn(async (url: string) => new Response(url.includes('/gu_') ? guRaw : geoRaw)))
})

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('useSubway', () => {
  it('reports failed instead of silently staying empty', async () => {
    const { result } = renderHook(() => useSubway())
    expect(result.current.status).toBe('loading')
    await waitFor(() => expect(result.current.status).toBe('failed'))
  })

  it('keeps the map and says in one line that the lines are missing', async () => {
    render(<SeoulMap areas={[]} selectedId={null} hoveredId={null} onSelect={vi.fn()} onHover={vi.fn()} onClear={vi.fn()} />)
    expect(await screen.findByRole('img', { name: '서울 행정동 지도' })).toBeInTheDocument()
    expect(await screen.findByText('노선도를 불러오지 못했습니다')).toBeInTheDocument()
  })
})
