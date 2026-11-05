import { act, renderHook } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { CameraLimits } from '../lib/camera'
import type { Box } from '../lib/mapFocus'
import { DRAG_PX, useMapCamera } from './useMapCamera'

// 지도 카메라 훅(PR A, QA Q1·Q6). 포커스를 따라가다가 휠·끌기·두 손가락·더블클릭·방향키로 사용자가 움직이면 그 보기를 쓴다.
// jsdom에는 레이아웃이 없어 크기는 인자로 주고, 포인터 이벤트는 합성 이벤트로 순서만 흉내 낸다.
const SIZE = { w: 200, h: 100 }
const LIMITS: CameraLimits = { bounds: [0, 0, 100, 50], minW: 5, maxW: 400, insets: { top: 0, right: 0, bottom: 0, left: 0 } }
const TARGET: Box = [0, 0, 100, 50]

let frame: HTMLDivElement
beforeEach(() => {
  frame = document.createElement('div')
  document.body.append(frame)
})
afterEach(() => frame.remove())

function pointer(type: string, x: number, y: number, id = 1, target: Element = frame) {
  const e = new MouseEvent(type, { clientX: x, clientY: y, bubbles: true, cancelable: true, button: 0 })
  Object.defineProperty(e, 'pointerId', { value: id })
  act(() => {
    target.dispatchEvent(e)
  })
  return e
}

type Props = { target: Box; refocusKey: number }
function setup(initial: Props = { target: TARGET, refocusKey: 0 }) {
  // 실제로는 useRef라 렌더마다 같은 객체다(새 객체면 끌기 중에 이벤트를 다시 달아 끌기 상태를 잃는다).
  const ref = { current: frame }
  return renderHook((p: Props) => useMapCamera({ frame: ref, target: p.target, size: SIZE, limits: LIMITS, refocusKey: p.refocusKey }), {
    initialProps: initial,
  })
}

describe('useMapCamera', () => {
  it('follows the focus target until the user moves the map', () => {
    const { result, rerender } = setup()
    expect(result.current.vb).toEqual(TARGET)
    expect(result.current.moved).toBe(false)
    rerender({ target: [25, 12.5, 50, 25], refocusKey: 0 })
    // jsdom에는 matchMedia가 없어 움직임 줄이기로 보고 바로 옮긴다.
    expect(result.current.vb).toEqual([25, 12.5, 50, 25])
  })

  it('zooms in at the pointer with the wheel and blocks page scrolling', () => {
    const { result } = setup()
    const e = new WheelEvent('wheel', { deltaY: -500, clientX: 100, clientY: 50, bubbles: true, cancelable: true })
    act(() => {
      frame.dispatchEvent(e)
    })
    expect(e.defaultPrevented).toBe(true)
    expect(result.current.vb[2]).toBeLessThan(100)
    expect(result.current.vb[0] + result.current.vb[2] / 2).toBeCloseTo(50)
    expect(result.current.moved).toBe(true)
  })

  it('pans with a one-finger drag and swallows the click that ends the drag', () => {
    const { result } = setup()
    const pin = document.createElement('button')
    frame.append(pin)
    const onClick = vi.fn()
    pin.addEventListener('click', onClick)
    pointer('pointerdown', 100, 50, 1, pin)
    pointer('pointermove', 100 + DRAG_PX + 15, 50, 1, pin)
    pointer('pointerup', 100 + DRAG_PX + 15, 50, 1, pin)
    pointer('click', 100 + DRAG_PX + 15, 50, 1, pin)
    expect(onClick).not.toHaveBeenCalled()
    // 오른쪽으로 끌면 지도 내용이 오른쪽으로(보기는 왼쪽으로) 간다.
    expect(result.current.vb[0]).toBeLessThan(0)
  })

  it('lets the next tap through when the browser sent no click after a drag (browser QA)', () => {
    setup()
    const pin = document.createElement('button')
    frame.append(pin)
    const onClick = vi.fn()
    pin.addEventListener('click', onClick)
    // 끌기(포인터를 잡으면 브라우저가 끝에 click을 보내지 않을 수 있다)
    pointer('pointerdown', 100, 50, 1, pin)
    pointer('pointermove', 140, 50, 1, pin)
    pointer('pointerup', 140, 50, 1, pin)
    // 다음 탭
    pointer('pointerdown', 140, 50, 2, pin)
    pointer('pointerup', 140, 50, 2, pin)
    pointer('click', 140, 50, 2, pin)
    expect(onClick).toHaveBeenCalledTimes(1)
  })

  it('lets a tap through as a click (movement under the drag threshold)', () => {
    const { result } = setup()
    const pin = document.createElement('button')
    frame.append(pin)
    const onClick = vi.fn()
    pin.addEventListener('click', onClick)
    pointer('pointerdown', 100, 50, 1, pin)
    pointer('pointermove', 102, 51, 1, pin)
    pointer('pointerup', 102, 51, 1, pin)
    pointer('click', 102, 51, 1, pin)
    expect(onClick).toHaveBeenCalledTimes(1)
    expect(result.current.moved).toBe(false)
  })

  it('zooms with two fingers moving apart', () => {
    const { result } = setup()
    pointer('pointerdown', 80, 50, 1)
    pointer('pointerdown', 120, 50, 2)
    pointer('pointermove', 60, 50, 1)
    pointer('pointermove', 140, 50, 2)
    expect(result.current.vb[2]).toBeCloseTo(50)
    pointer('pointerup', 60, 50, 1)
    pointer('pointerup', 140, 50, 2)
  })

  it('zooms in at a double-clicked point (no dragging needed, WCAG 2.5.7)', () => {
    const { result } = setup()
    pointer('dblclick', 150, 50)
    expect(result.current.vb[2]).toBeCloseTo(50)
    expect(result.current.vb[0]).toBeGreaterThan(0)
  })

  it('moves with the arrow keys and zooms with + and −', () => {
    const { result } = setup()
    const key = (k: string) => {
      const e = new KeyboardEvent('keydown', { key: k, bubbles: true, cancelable: true })
      act(() => {
        frame.dispatchEvent(e)
      })
      return e
    }
    expect(key('+').defaultPrevented).toBe(true)
    expect(result.current.vb[2]).toBeLessThan(100)
    const before = result.current.vb[0]
    expect(key('ArrowRight').defaultPrevented).toBe(true)
    expect(result.current.vb[0]).toBeGreaterThan(before)
    key('-')
    key('-')
    expect(result.current.vb[2]).toBeGreaterThan(100)
    expect(key('a').defaultPrevented).toBe(false)
  })

  it('offers zoom buttons that zoom around the middle of the free area', () => {
    const { result } = setup()
    act(() => result.current.zoomBy(2))
    expect(result.current.vb).toEqual([25, 12.5, 50, 25])
    act(() => result.current.zoomBy(0.5))
    expect(result.current.vb).toEqual(TARGET)
  })

  it('keeps the user view when the focus changes, and goes back to the focus on refocus', () => {
    const { result, rerender } = setup()
    act(() => result.current.zoomBy(2))
    rerender({ target: [10, 10, 20, 10], refocusKey: 0 })
    expect(result.current.vb).toEqual([25, 12.5, 50, 25])
    rerender({ target: [10, 10, 20, 10], refocusKey: 1 })
    expect(result.current.vb).toEqual([10, 10, 20, 10])
    expect(result.current.moved).toBe(false)
  })

  it('never lets the map leave the view (clamped by the limits)', () => {
    const { result } = setup()
    pointer('pointerdown', 0, 50)
    pointer('pointermove', 5000, 50)
    pointer('pointerup', 5000, 50)
    const [x, , w] = result.current.vb
    expect(x + w / 2).toBeGreaterThanOrEqual(0)
    act(() => result.current.zoomBy(1000))
    expect(result.current.vb[2]).toBe(LIMITS.minW)
  })

  it('does nothing before the map has a size', () => {
    const { result } = renderHook(() => useMapCamera({ frame: { current: frame }, target: TARGET, size: { w: 0, h: 0 }, limits: LIMITS, refocusKey: 0 }))
    act(() => result.current.zoomBy(2))
    pointer('dblclick', 10, 10)
    expect(result.current.vb).toEqual(TARGET)
  })
})
