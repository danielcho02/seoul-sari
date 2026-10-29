import { act, renderHook } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { useExit, useReducedMotion } from './useMotion'

afterEach(() => {
  vi.unstubAllGlobals()
  vi.useRealTimers()
})

describe('useReducedMotion', () => {
  it('follows the OS setting live, and treats a missing matchMedia as reduced', () => {
    expect(renderHook(() => useReducedMotion()).result.current).toBe(true)

    let reduce = false
    let notify = () => {}
    vi.stubGlobal('matchMedia', () => ({
      get matches() {
        return reduce
      },
      addEventListener: (_: string, cb: () => void) => (notify = cb),
      removeEventListener: vi.fn(),
    }))
    const { result } = renderHook(() => useReducedMotion())
    expect(result.current).toBe(false)
    reduce = true
    act(() => notify())
    expect(result.current).toBe(true)
  })
})

describe('useExit', () => {
  it('runs the exit for 150 ms before calling onClose, and cancels on unmount', () => {
    vi.stubGlobal('matchMedia', () => ({ matches: false }))
    vi.useFakeTimers()
    const onClose = vi.fn()
    const { result, unmount } = renderHook(() => useExit(onClose))
    expect(result.current[0]).toBe(false)

    act(() => result.current[1]())
    expect(result.current[0]).toBe(true)
    act(() => void vi.advanceTimersByTime(149))
    expect(onClose).not.toHaveBeenCalled()
    act(() => void vi.advanceTimersByTime(1))
    expect(onClose).toHaveBeenCalledTimes(1)

    const late = vi.fn()
    const second = renderHook(() => useExit(late))
    act(() => second.result.current[1]())
    second.unmount()
    act(() => void vi.advanceTimersByTime(500))
    expect(late).not.toHaveBeenCalled()
    unmount()
  })

  it('closes immediately under reduced motion', () => {
    const onClose = vi.fn()
    const { result } = renderHook(() => useExit(onClose))
    act(() => result.current[1]())
    expect(onClose).toHaveBeenCalledTimes(1)
    expect(result.current[0]).toBe(false)
  })
})
