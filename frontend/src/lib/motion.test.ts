import { afterEach, describe, expect, it, vi } from 'vitest'
import { easeOut, prefersReducedMotion, tween } from './motion'

function stubMatchMedia(reduce: boolean) {
  vi.stubGlobal('matchMedia', (q: string) => ({ matches: reduce && q.includes('reduce') }))
}

afterEach(() => {
  vi.unstubAllGlobals()
  vi.useRealTimers()
})

describe('motion', () => {
  it('treats a missing matchMedia (tests, old browsers) as reduced motion', () => {
    expect(prefersReducedMotion()).toBe(true)
    stubMatchMedia(false)
    expect(prefersReducedMotion()).toBe(false)
  })

  it('eases out from 0 to 1', () => {
    expect(easeOut(0)).toBe(0)
    expect(easeOut(1)).toBe(1)
    expect(easeOut(0.5)).toBeGreaterThan(0.5)
  })

  it('jumps straight to the end when motion is reduced', () => {
    stubMatchMedia(true)
    const frames: number[][] = []
    tween([0], [10], 240, (v) => frames.push(v))
    expect(frames).toEqual([[10]])
  })

  it('does nothing extra when the value does not change', () => {
    stubMatchMedia(false)
    const raf = vi.fn()
    vi.stubGlobal('requestAnimationFrame', raf)
    const frames: number[][] = []
    tween([5, 5], [5, 5], 240, (v) => frames.push(v))
    expect(frames).toEqual([[5, 5]])
    expect(raf).not.toHaveBeenCalled()
  })

  it('interpolates over animation frames and can be cancelled', () => {
    stubMatchMedia(false)
    vi.useFakeTimers({ toFake: ['requestAnimationFrame', 'cancelAnimationFrame', 'performance'] })
    const frames: number[][] = []
    const stop = tween([0, 100], [10, 0], 240, (v) => frames.push(v))
    vi.advanceTimersByTime(120)
    const mid = frames.at(-1)!
    expect(mid[0]).toBeGreaterThan(0)
    expect(mid[0]).toBeLessThan(10)
    vi.advanceTimersByTime(200)
    expect(frames.at(-1)).toEqual([10, 0])

    const more: number[][] = []
    const cancel = tween([0], [1], 240, (v) => more.push(v))
    cancel()
    vi.advanceTimersByTime(300)
    expect(more).toEqual([])
    stop()
  })
})
