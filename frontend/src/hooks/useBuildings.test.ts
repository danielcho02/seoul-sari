import { act, renderHook, waitFor } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { createMockRecommendBuildings } from '../api/mockClient'
import type { BuildingRequest, BuildingResult, RecommendBuildings } from '../api/types'
import { INITIAL_FORM, PRESET_DESTINATIONS, toBuildingRequest, toRequest } from '../lib/form'
import { useBuildings } from './useBuildings'

// 건물 요청은 사용자 동작 하나에 하나다(스로틀 2 rps). 대상 동을 한 요청에 묶고, 같은 요청은 다시 보내지 않는다.
const AREA = toRequest({ ...INITIAL_FORM, destination: PRESET_DESTINATIONS[0] })
const REQ = toBuildingRequest(AREA, ['1162059500', '1162057500', '1162058500'], null)

function setup(recommend: RecommendBuildings, initial: { request: BuildingRequest | null; active: boolean }) {
  const fn = vi.fn(recommend)
  const hook = renderHook((props: { request: BuildingRequest | null; active: boolean }) => useBuildings(fn, props.request, props.active), {
    initialProps: initial,
  })
  return { fn, ...hook }
}

describe('useBuildings', () => {
  it('stays idle and sends nothing until a detail is open', () => {
    const { fn, result, rerender } = setup(createMockRecommendBuildings(0), { request: REQ, active: false })
    expect(result.current.state).toEqual({ status: 'idle' })
    rerender({ request: null, active: true })
    expect(result.current.state).toEqual({ status: 'idle' })
    expect(fn).not.toHaveBeenCalled()
  })

  it('loads every target dong in one request when a detail opens', async () => {
    const { fn, result } = setup(createMockRecommendBuildings(0), { request: REQ, active: true })
    expect(result.current.state.status).toBe('loading')
    await waitFor(() => expect(result.current.state.status).toBe('success'))
    expect(fn).toHaveBeenCalledTimes(1)
    expect(fn.mock.calls[0][0].adm_cd10s).toEqual(REQ.adm_cd10s)
    if (result.current.state.status === 'success') expect(result.current.state.dongs).toHaveLength(3)
  })

  it('does not ask again for the same request: equal copies, closing and reopening the detail', async () => {
    const { fn, result, rerender } = setup(createMockRecommendBuildings(0), { request: REQ, active: true })
    rerender({ request: { ...REQ }, active: true })
    await waitFor(() => expect(result.current.state.status).toBe('success'))
    rerender({ request: { ...REQ }, active: false })
    expect(result.current.state.status).toBe('success')
    rerender({ request: { ...REQ }, active: true })
    expect(result.current.state.status).toBe('success')
    expect(fn).toHaveBeenCalledTimes(1)
  })

  it('asks again when the request changes (new search or build year) and drops the old answer', async () => {
    const { fn, result, rerender } = setup(createMockRecommendBuildings(0), { request: REQ, active: true })
    await waitFor(() => expect(result.current.state.status).toBe('success'))
    rerender({ request: { ...REQ, min_build_year: 2010 }, active: true })
    expect(result.current.state.status).toBe('loading')
    await waitFor(() => expect(result.current.state.status).toBe('success'))
    expect(fn).toHaveBeenCalledTimes(2)
    expect(fn.mock.calls[1][0].min_build_year).toBe(2010)
  })

  it('keeps the latest buildings and deposit cap when the old response arrives last', async () => {
    const mock = createMockRecommendBuildings(0)
    const old = await mock(REQ)
    let finishOld!: (response: BuildingResult) => void
    const pending = new Promise<BuildingResult>((resolve) => { finishOld = resolve })
    const recommend = vi.fn(mock).mockReturnValueOnce(pending)
    const { result, rerender } = setup(recommend, { request: REQ, active: true })
    const next = { ...REQ, budget: { ...REQ.budget, max_deposit: 3500 } }
    rerender({ request: next, active: true })
    await waitFor(() => expect(result.current.state).toMatchObject({ status: 'success', maxDeposit: 3500 }))
    const latest = result.current.state
    await act(async () => { finishOld(old) })
    expect(result.current.state).toBe(latest)
  })

  it('keeps the request in flight when the detail closes and reopens before the answer', async () => {
    let answer!: () => void
    const held: RecommendBuildings = (req, signal) =>
      new Promise((resolve) => (answer = () => resolve(createMockRecommendBuildings(0)(req, signal))))
    const { fn, result, rerender } = setup(held, { request: REQ, active: true })
    rerender({ request: REQ, active: false })
    rerender({ request: REQ, active: true })
    expect(fn).toHaveBeenCalledTimes(1)
    expect((fn.mock.calls[0][1] as AbortSignal).aborted).toBe(false)
    expect(result.current.state.status).toBe('loading')
    await act(async () => answer())
    await waitFor(() => expect(result.current.state.status).toBe('success'))
  })

  it('aborts the request in flight when the request changes or the hook unmounts', async () => {
    const { fn, rerender, unmount } = setup(createMockRecommendBuildings(1000), { request: REQ, active: true })
    rerender({ request: { ...REQ, min_build_year: 2010 }, active: true })
    expect((fn.mock.calls[0][1] as AbortSignal).aborted).toBe(true)
    unmount()
    expect((fn.mock.calls[1][1] as AbortSignal).aborted).toBe(true)
  })

  it('keeps an error for the request and retries it on demand', async () => {
    const failing: RecommendBuildings = async () =>
      ({ ok: false, error: { kind: 'server', code: 'BAD_RESPONSE', status: 429, message: '요청이 많아 잠시 막혔어요.', fields: [] } }) satisfies BuildingResult
    const { fn, result } = setup(failing, { request: REQ, active: true })
    await waitFor(() => expect(result.current.state.status).toBe('error'))
    act(() => result.current.retry())
    expect(result.current.state.status).toBe('loading')
    await waitFor(() => expect(result.current.state.status).toBe('error'))
    expect(fn).toHaveBeenCalledTimes(2)
    expect(fn.mock.calls[1][0]).toEqual(REQ)
  })

  it('turns an unexpected rejection into a network error without echoing it', async () => {
    const { result } = setup(() => Promise.reject(new Error('37.48 126.95')), { request: REQ, active: true })
    await waitFor(() => expect(result.current.state.status).toBe('error'))
    if (result.current.state.status !== 'error') throw new Error('expected an error')
    expect(result.current.state.error.kind).toBe('network')
    expect(result.current.state.error.message).not.toContain('37.48')
  })
})
