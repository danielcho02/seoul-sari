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

function pointer(type: string, x: number, y: number, id = 1, target: Element = frame, extra: { button?: number; buttons?: number; pointerType?: string; detail?: number } = {}) {
  const pressed = type === 'pointerdown' || type === 'pointermove'
  const e = new MouseEvent(type, { clientX: x, clientY: y, bubbles: true, cancelable: true, button: extra.button ?? 0, buttons: extra.buttons ?? (pressed ? 1 : 0), detail: extra.detail ?? 1 })
  Object.defineProperty(e, 'pointerId', { value: id })
  Object.defineProperty(e, 'pointerType', { value: extra.pointerType ?? 'touch' })
  act(() => {
    target.dispatchEvent(e)
  })
  return e
}

type Props = { target: Box; refocusKey: number }
function setup(initial: Props = { target: TARGET, refocusKey: 0 }, limits: CameraLimits = LIMITS) {
  // 실제로는 useRef라 렌더마다 같은 객체다(새 객체면 끌기 중에 이벤트를 다시 달아 끌기 상태를 잃는다).
  const ref = { current: frame }
  return renderHook((p: Props) => useMapCamera({ frame: ref, target: p.target, size: SIZE, limits, refocusKey: p.refocusKey }), {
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

  it('leaves the wheel to a scrollable results page and still supports trackpad zoom', () => {
    const scroller = document.createElement('div')
    Object.defineProperties(scroller, { scrollHeight: { value: 900 }, clientHeight: { value: 600 } })
    const original = Object.getOwnPropertyDescriptor(document, 'scrollingElement')
    Object.defineProperty(document, 'scrollingElement', { configurable: true, value: scroller })
    try {
      const { result } = setup()
      const wheel = (ctrlKey: boolean) => {
        const e = new WheelEvent('wheel', { deltaY: -10, ctrlKey, cancelable: true })
        act(() => { frame.dispatchEvent(e) })
        return e.defaultPrevented
      }
      expect(wheel(false)).toBe(false)
      expect(result.current.vb).toEqual(TARGET)
      expect(wheel(true)).toBe(true)
      expect(result.current.vb[2]).toBeLessThan(TARGET[2])
    } finally {
      if (original) Object.defineProperty(document, 'scrollingElement', original)
      else Reflect.deleteProperty(document, 'scrollingElement')
    }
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

  // 리뷰(React HIGH 1·santa B·C): 브라우저 단축키와 안쪽 버튼의 키를 가로채지 않는다.
  it('leaves browser shortcuts and keys aimed at controls inside the map alone', () => {
    const { result } = setup()
    const key = (init: KeyboardEventInit, target: Element = frame) => {
      const e = new KeyboardEvent('keydown', { bubbles: true, cancelable: true, ...init })
      act(() => {
        target.dispatchEvent(e)
      })
      return e
    }
    expect(key({ key: '=', ctrlKey: true }).defaultPrevented).toBe(false)
    expect(key({ key: '-', metaKey: true }).defaultPrevented).toBe(false)
    expect(key({ key: 'ArrowLeft', altKey: true }).defaultPrevented).toBe(false)
    const pin = document.createElement('button')
    frame.append(pin)
    expect(key({ key: 'ArrowRight' }, pin).defaultPrevented).toBe(false)
    expect(result.current.moved).toBe(false)
  })

  // 리뷰(santa B): 오른쪽 버튼으로는 끌지 않고, 놓친 pointerup 뒤 버튼 없이 움직이는 마우스는 지도를 끌지 않는다.
  it('pans only with the primary button and forgets a mouse whose button is no longer held', () => {
    const { result } = setup()
    pointer('pointerdown', 100, 50, 1, frame, { button: 2, buttons: 2, pointerType: 'mouse' })
    pointer('pointermove', 160, 50, 1, frame, { buttons: 2, pointerType: 'mouse' })
    expect(result.current.moved).toBe(false)
    pointer('pointerdown', 100, 50, 3, frame, { pointerType: 'mouse' })
    pointer('pointermove', 160, 50, 3, frame, { buttons: 0, pointerType: 'mouse' })
    expect(result.current.moved).toBe(false)
  })

  // 리뷰(React MEDIUM 5·santa B): 끌기 뒤 click이 오지 않았어도 키보드 Enter의 click(detail 0)은 막지 않는다.
  it('never swallows a keyboard click after a drag', () => {
    setup()
    const pin = document.createElement('button')
    frame.append(pin)
    const onClick = vi.fn()
    pin.addEventListener('click', onClick)
    pointer('pointerdown', 100, 50, 1, pin)
    pointer('pointermove', 160, 50, 1, pin)
    pointer('pointerup', 160, 50, 1, pin)
    pointer('click', 0, 0, 1, pin, { detail: 0 })
    expect(onClick).toHaveBeenCalledTimes(1)
  })

  // 리뷰(React MEDIUM 3): 두 손가락이 같은 점에서 시작해도 viewBox가 NaN이 되지 않는다.
  it('stays finite when a pinch starts with both fingers on the same point', () => {
    const { result } = setup()
    pointer('pointerdown', 100, 50, 1)
    pointer('pointerdown', 100, 50, 2)
    pointer('pointermove', 80, 50, 1)
    pointer('pointermove', 120, 50, 2)
    expect(result.current.vb.every(Number.isFinite)).toBe(true)
  })

  // 리뷰(React MEDIUM 4): 가로 스와이프(deltaY 0)는 지도를 움직인 것으로 치지 않고, 트랙패드 두 손가락(ctrl+휠)은 더 크게 확대한다.
  it('ignores a zero wheel delta and zooms trackpad pinches (ctrl + wheel) faster', () => {
    const { result } = setup()
    const wheel = (init: WheelEventInit) => act(() => {
      frame.dispatchEvent(new WheelEvent('wheel', { clientX: 100, clientY: 50, bubbles: true, cancelable: true, ...init }))
    })
    wheel({ deltaY: 0, deltaX: 30 })
    expect(result.current.moved).toBe(false)
    wheel({ deltaY: -10 })
    const plain = 100 / result.current.vb[2]
    act(() => result.current.zoomBy(1 / plain))
    wheel({ deltaY: -10, ctrlKey: true })
    expect(100 / result.current.vb[2]).toBeGreaterThan(plain)
  })

  // santa 2라운드: Ctrl + 마우스 휠 한 칸(deltaY 100)은 브라우저 확대에 넘기고, 트랙패드 핀치(작은 delta)만 지도를 확대한다.
  it('leaves Ctrl + mouse-wheel notches to browser zoom and caps a single wheel step', () => {
    const { result } = setup()
    const e = new WheelEvent('wheel', { deltaY: -100, ctrlKey: true, clientX: 100, clientY: 50, bubbles: true, cancelable: true })
    act(() => {
      frame.dispatchEvent(e)
    })
    expect(e.defaultPrevented).toBe(false)
    expect(result.current.moved).toBe(false)
    act(() => {
      frame.dispatchEvent(new WheelEvent('wheel', { deltaY: -5000, clientX: 100, clientY: 50, bubbles: true, cancelable: true }))
    })
    expect(100 / result.current.vb[2]).toBeLessThanOrEqual(2)
  })

  it('treats a pen like a mouse: only the primary button pans', () => {
    const { result } = setup()
    pointer('pointerdown', 100, 50, 7, frame, { button: 2, buttons: 2, pointerType: 'pen' })
    pointer('pointermove', 160, 50, 7, frame, { buttons: 2, pointerType: 'pen' })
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

  // 리뷰(React MEDIUM 6·santa B·C): 움직임을 허용하면 포커스는 트윈으로 가고, 그 사이 사용자가 움직이면 트윈이 그 보기를 덮지 않는다.
  it('tweens to a new focus when motion is allowed, and a gesture during the tween wins', () => {
    vi.stubGlobal('matchMedia', () => ({ matches: false, addEventListener() {}, removeEventListener() {} }))
    let now = 0
    // 브라우저처럼 취소한 프레임은 부르지 않는다.
    const frames = new Map<number, FrameRequestCallback>()
    let nextId = 1
    vi.stubGlobal('requestAnimationFrame', (cb: FrameRequestCallback) => {
      frames.set(nextId, cb)
      return nextId++
    })
    vi.stubGlobal('cancelAnimationFrame', (id: number) => frames.delete(id))
    vi.spyOn(performance, 'now').mockImplementation(() => now)
    const step = (ms: number) => act(() => {
      now += ms
      const due = [...frames.values()]
      frames.clear()
      due.forEach((cb) => cb(now))
    })
    try {
      const { result, rerender } = setup()
      rerender({ target: [50, 25, 50, 25], refocusKey: 0 })
      expect(result.current.vb).toEqual(TARGET)
      step(60)
      const mid = result.current.vb[0]
      expect(mid).toBeGreaterThan(0)
      expect(mid).toBeLessThan(50)
      act(() => result.current.zoomBy(2))
      const mine = result.current.vb
      step(500)
      expect(result.current.vb).toEqual(mine)
    } finally {
      vi.unstubAllGlobals()
      vi.restoreAllMocks()
    }
  })

  // 리뷰(63-A): 확대 한계에서 더 확대해도 보기가 옆으로 밀리지 않는다(포인터·빈 자리 가운데가 상자 가운데가 아니어도).
  it('does not drift when zooming in further at the zoom limit', () => {
    const { result } = setup()
    act(() => result.current.zoomBy(1000))
    const x = result.current.vb[0]
    act(() => {
      frame.dispatchEvent(new WheelEvent('wheel', { deltaY: -100, clientX: 170, clientY: 30, bubbles: true, cancelable: true }))
    })
    expect(result.current.vb[0]).toBeCloseTo(x)
  })

  it('does not drift on "+" at the zoom limit when panels cover one side', () => {
    const { result } = setup(undefined, { ...LIMITS, insets: { ...LIMITS.insets, left: 120 } })
    act(() => result.current.zoomBy(1000))
    const x = result.current.vb[0]
    act(() => {
      frame.dispatchEvent(new KeyboardEvent('keydown', { key: '+', bubbles: true, cancelable: true }))
    })
    expect(result.current.vb[0]).toBeCloseTo(x)
  })

  // 리뷰(63-B): 축소 한계가 처음 맞춘 보기보다 좁으면 "지도 축소"가 오히려 확대했다.
  it('never zooms in on "zoom out" when maxW is narrower than the focus target', () => {
    const { result } = setup(undefined, { ...LIMITS, maxW: 80 })
    act(() => result.current.zoomBy(1 / 1.5))
    expect(result.current.vb[2]).toBeCloseTo(100)
  })

  // 2차 리뷰: 사용자가 움직인 뒤 포커스가 좁아져도(다른 동 고르기) 지금 보기보다 좁게 막지 않는다.
  it('never zooms in on "zoom out" after the user moved and the focus target got narrower', () => {
    const { result, rerender } = setup(undefined, { ...LIMITS, maxW: 80 })
    act(() => result.current.zoomBy(1))
    expect(result.current.moved).toBe(true)
    rerender({ target: [40, 20, 20, 10], refocusKey: 0 })
    act(() => result.current.zoomBy(1 / 1.5))
    expect(result.current.vb[2]).toBeCloseTo(100)
  })

  it('does not drift on a double click at the zoom limit', () => {
    const { result } = setup()
    act(() => result.current.zoomBy(1000))
    const x = result.current.vb[0]
    pointer('dblclick', 170, 30)
    expect(result.current.vb[0]).toBeCloseTo(x)
  })

  it('does not drift when two fingers spread at the zoom limit', () => {
    const { result } = setup()
    act(() => result.current.zoomBy(1000))
    const x = result.current.vb[0]
    pointer('pointerdown', 150, 30, 1)
    pointer('pointerdown', 170, 30, 2)
    pointer('pointermove', 140, 30, 1)
    pointer('pointermove', 180, 30, 2)
    expect(result.current.vb[0]).toBeCloseTo(x)
    pointer('pointerup', 140, 30, 1)
    pointer('pointerup', 180, 30, 2)
  })

  it('does nothing before the map has a size', () => {
    const { result } = renderHook(() => useMapCamera({ frame: { current: frame }, target: TARGET, size: { w: 0, h: 0 }, limits: LIMITS, refocusKey: 0 }))
    act(() => result.current.zoomBy(2))
    pointer('dblclick', 10, 10)
    expect(result.current.vb).toEqual(TARGET)
  })
})
