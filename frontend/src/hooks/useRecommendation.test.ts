import { act, renderHook, waitFor } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { createMockRecommend } from '../api/mockClient'
import type { ApiError, AreaRequest, RecommendAreas } from '../api/types'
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

  it('ignores stale explanations even if the server returns after the next search', async () => {
    let finish!: (texts: Map<string, string>) => void
    const explain = vi.fn()
      .mockImplementationOnce(() => new Promise<Map<string, string>>((resolve) => { finish = resolve }))
      .mockRejectedValueOnce(new Error('connection lost'))
    const recommend = createMockRecommend(0)
    const { result } = renderHook(() => useRecommendation(recommend, explain))
    act(() => result.current.submit(REQ))
    await waitFor(() => expect(explain).toHaveBeenCalledTimes(1))
    const firstSignal = explain.mock.calls[0][1] as AbortSignal
    act(() => result.current.submit(REQ))
    await waitFor(() => expect(explain).toHaveBeenCalledTimes(2))
    expect(firstSignal.aborted).toBe(true)
    await act(async () => finish(new Map([['old', '이전 추천 문장']])))
    expect(result.current.state.status).toBe('success')
    expect(result.current.explanations).toBeUndefined()
  })

  it('passes a failed result through as an error state', async () => {
    const error: ApiError = { kind: 'server', code: 'INTERNAL_ERROR', status: 500, message: '잠시 후 다시 시도해 주세요.', fields: [] }
    const { result } = renderHook(() => useRecommendation(async () => ({ ok: false, error })))
    act(() => result.current.submit(REQ))
    await waitFor(() => expect(result.current.state).toEqual({ status: 'error', error }))
  })

  it('retries the last request', async () => {
    const recommend = vi.fn<RecommendAreas>(async () => {
      throw new Error('boom')
    })
    const { result } = renderHook(() => useRecommendation(recommend))

    act(() => result.current.retry())
    expect(recommend).not.toHaveBeenCalled()
    act(() => result.current.submit(REQ))
    // 클라이언트가 던진 예외의 메시지(URL·내부 정보가 섞일 수 있다)는 화면에 옮기지 않는다.
    await waitFor(() => expect(result.current.state).toMatchObject({ status: 'error', error: { kind: 'network', code: 'NETWORK_ERROR' } }))
    expect(JSON.stringify(result.current.state)).not.toContain('boom')
    act(() => result.current.retry())
    expect(recommend).toHaveBeenCalledTimes(2)
    expect(recommend.mock.calls[1][0]).toBe(REQ)
  })
})
