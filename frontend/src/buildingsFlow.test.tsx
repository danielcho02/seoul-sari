import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent, { type UserEvent } from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import geoRaw from '../public/data/adm_dong_20260701.geojson?raw'
import guRaw from '../public/data/gu_20260701.geojson?raw'
import subwayRaw from '../public/data/subway_osm.geojson?raw'
import App from './App'
import { createMockRecommend, createMockRecommendBuildings, mockClient } from './api/mockClient'
import type { BuildingResult, RecommendBuildings } from './api/types'
import { SERVER_FIELD_ERROR } from './lib/form'

// S6b 화면 통합: 동 상세를 열면 결과 동 전체를 한 건물 요청에 묶어 보낸다(요구 9, 스로틀 2 rps).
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

function setup(recommendBuildings: RecommendBuildings = createMockRecommendBuildings(0)) {
  const user = userEvent.setup()
  const recommend = vi.fn(createMockRecommend(0))
  const buildings = vi.fn(recommendBuildings)
  render(<App client={{ ...mockClient, recommend, recommendBuildings: buildings }} />)
  return { user, recommend, buildings }
}

async function searchP1(user: UserEvent) {
  await user.selectOptions(screen.getByRole('combobox', { name: '목적지' }), '서울대입구역 (2호선)')
  await user.click(screen.getByRole('button', { name: '동네 찾기' }))
  return within(await screen.findByRole('list', { name: '추천 동 순위' })).getAllByRole('button')
}

const buildingRegion = () => screen.getByRole('region', { name: '건물 후보' })

describe('building candidates in the dong detail', () => {
  it('sends one request for every result dong when a detail opens, and none when switching dongs', async () => {
    const { user, buildings } = setup()
    const rail = await searchP1(user)
    expect(buildings).not.toHaveBeenCalled()
    await user.click(rail[0])
    expect(await within(buildingRegion()).findByRole('list', { name: '건물 후보 목록' })).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: '닫기' }))
    await user.click(within(screen.getByRole('list', { name: '추천 동 순위' })).getAllByRole('button')[1])
    expect(await within(buildingRegion()).findByRole('heading', { level: 3, name: '건물 후보' })).toBeInTheDocument()
    expect(buildings).toHaveBeenCalledTimes(1)
    const codes = buildings.mock.calls[0][0].adm_cd10s
    expect(codes.length).toBeGreaterThan(1)
    expect(codes.length).toBeLessThanOrEqual(10)
    expect(new Set(codes).size).toBe(codes.length)
    expect(buildings.mock.calls[0][0]).not.toHaveProperty('min_build_year')
  })

  it('asks for buildings again with min_build_year when only the build year changes, without a new area search', async () => {
    const { user, recommend, buildings } = setup()
    const rail = await searchP1(user)
    await user.click(rail[0])
    await within(buildingRegion()).findByRole('list', { name: '건물 후보 목록' })
    await user.click(screen.getByRole('button', { name: /^조건 바꾸기/ }))
    const sheet = screen.getByRole('dialog', { name: '조건' })
    await user.click(within(sheet).getByRole('button', { name: '더 보기' }))
    await user.type(within(sheet).getByRole('textbox', { name: '최소 건축연도 (년 이후)' }), '2010')
    await waitFor(() => expect(buildings).toHaveBeenCalledTimes(2))
    expect(buildings.mock.calls[1][0].min_build_year).toBe(2010)
    expect(recommend).toHaveBeenCalledTimes(1)
  })

  it('puts a building 422 on min_build_year back on the field in the condition sheet', async () => {
    const reject: RecommendBuildings = async () =>
      ({ ok: false, error: { kind: 'validation', code: 'VALIDATION_ERROR', status: 422, message: '입력값을 확인해 주세요.', fields: ['min_build_year'] } }) satisfies BuildingResult
    const { user } = setup(reject)
    const rail = await searchP1(user)
    await user.click(rail[0])
    expect(await within(buildingRegion()).findByRole('alert')).toHaveTextContent('건축연도')
    await user.click(within(buildingRegion()).getByRole('button', { name: '조건 고치기' }))
    const field = within(screen.getByRole('dialog', { name: '조건' })).getByRole('textbox', { name: '최소 건축연도 (년 이후)' })
    expect(field).toHaveAttribute('aria-invalid', 'true')
    expect(field).toHaveAccessibleDescription(new RegExp(SERVER_FIELD_ERROR.minBuildYear))
  })

  it('shows a building error in the panel and retries the same request', async () => {
    let calls = 0
    const flaky: RecommendBuildings = (req, signal) =>
      ++calls === 1
        ? Promise.resolve({ ok: false, error: { kind: 'timeout', code: 'TIMEOUT', status: null, message: '응답이 늦어요. 잠시 후 다시 시도해 주세요.', fields: [] } })
        : createMockRecommendBuildings(0)(req, signal)
    const { user, buildings } = setup(flaky)
    const rail = await searchP1(user)
    await user.click(rail[0])
    expect(await within(buildingRegion()).findByRole('alert')).toHaveTextContent('응답 지연')
    await user.click(within(buildingRegion()).getByRole('button', { name: '건물 후보 다시 시도' }))
    expect(await within(buildingRegion()).findByRole('list', { name: '건물 후보 목록' })).toBeInTheDocument()
    expect(buildings.mock.calls[1][0]).toEqual(buildings.mock.calls[0][0])
  })
})
