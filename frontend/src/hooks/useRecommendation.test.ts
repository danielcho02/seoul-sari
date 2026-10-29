import { act, renderHook, waitFor } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { createMockRecommend } from '../api/mockClient'
import type { AreaRequest, RecommendAreas } from '../api/types'
import { INITIAL_FORM, PRESET_DESTINATIONS, toRequest } from '../lib/form'
import { useRecommendation } from './useRecommendation'

const REQ: AreaRequest = toRequest({ ...INITIAL_FORM, destination: PRESET_DESTINATIONS[0] })

describe('useRecommendation', () => {
  it('goes idle → loading → success', async () => {
    const { result } = renderHook(() => useRecommendation(createMockRecommend(0)))
    expect(result.current.state.status).toBe('idle')

    act(() => result.current.submit(REQ))
    expect(result.current.state.status).toBe('loading')
    await waitFor(() => expect(result.current.state.status).toBe('success'))
  })

  it('aborts the previous request when a new one starts, and on unmount', () => {
    const signals: AbortSignal[] = []
    const recommend = vi.fn<RecommendAreas>((_req, signal) => {
      signals.push(signal!)
      return new Promise(() => {})
    })
    const { result, unmount } = renderHook(() => useRecommendation(recommend))

    act(() => result.current.submit(REQ))
    act(() => result.current.submit(REQ))
    expect(signals[0].aborted).toBe(true)
    expect(signals[1].aborted).toBe(false)
    unmount()
    expect(signals[1].aborted).toBe(true)
  })

  it('ignores the result of an aborted request', async () => {
    let resolveFirst!: (v: Awaited<ReturnType<RecommendAreas>>) => void
    const recommend = vi
      .fn<RecommendAreas>()
      .mockImplementationOnce(() => new Promise((r) => (resolveFirst = r)))
      .mockImplementationOnce(() => new Promise(() => {}))
    const { result } = renderHook(() => useRecommendation(recommend))

    act(() => result.current.submit(REQ))
    act(() => result.current.submit(REQ))
    await act(async () => resolveFirst(await createMockRecommend(0)(REQ)))
    expect(result.current.state.status).toBe('loading')
  })

  it('retries the last request', async () => {
    const recommend = vi.fn<RecommendAreas>(async () => {
      throw new Error('boom')
    })
    const { result } = renderHook(() => useRecommendation(recommend))

    act(() => result.current.retry())
    expect(recommend).not.toHaveBeenCalled()
    act(() => result.current.submit(REQ))
    await waitFor(() => expect(result.current.state).toMatchObject({ status: 'error', error: { message: 'boom' } }))
    act(() => result.current.retry())
    expect(recommend).toHaveBeenCalledTimes(2)
    expect(recommend.mock.calls[1][0]).toBe(REQ)
  })
})
