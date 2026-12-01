import { useCallback, useEffect, useRef, useState, type RefObject } from 'react'
import { clampCamera, panBy, zoomAt, type CameraLimits, type Point, type Size } from '../lib/camera'
import type { Box, Insets } from '../lib/mapFocus'
import { MOTION, prefersReducedMotion, tween } from '../lib/motion'

// 이만큼(px) 넘게 움직이면 끌기다. 끌기를 끝낸 클릭은 핀으로 가지 않는다(모바일 오클릭).
export const DRAG_PX = 5
// 휠 한 칸(deltaY 100)에 약 16% 확대. 방향키 한 번 80px, +/− 1.5배, 더블클릭 2배.
const WHEEL_ZOOM = 0.0015
// 트랙패드 두 손가락 확대는 ctrl + 작은 deltaY(1~10)로 온다. 그만큼 크게 친다.
// Ctrl + 마우스 휠 한 칸(약 100)은 트랙패드가 아니라 브라우저 확대(WCAG 1.4.4)라 건드리지 않는다.
const TRACKPAD_PINCH = 10
const TRACKPAD_MAX_DELTA = 50
// 휠 한 번에 최대 2배까지만(빠른 휠·관성 스크롤에서 확 튀지 않게).
const WHEEL_STEP_MAX = 2
const KEY_PAN_PX = 80
const KEY_ZOOM = 1.5
const DOUBLE_CLICK_ZOOM = 2

interface Options {
  frame: RefObject<HTMLElement | null>
  // 포커스 단계(서울·구·동·역·결과)에 맞춘 viewBox. 사용자가 움직이기 전까지 이것을 따라간다.
  target: Box
  size: Size
  limits: CameraLimits
  // 위치 줄·"전체 보기"·새 검색 때 바뀐다. 바뀌면 사용자가 움직인 보기를 버리고 다시 포커스를 따라간다.
  refocusKey: number
}

type Move = (next: (vb: Box, size: Size, limits: CameraLimits) => Box) => void

const centerOf = (size: Size, insets: Insets): Point => [(insets.left + size.w - insets.right) / 2, (insets.top + size.h - insets.bottom) / 2]

// 지도 카메라. 포커스를 트윈으로 따라가다가(움직임 줄이기면 바로), 휠·끌기·두 손가락·더블클릭·방향키·버튼으로
// 사용자가 움직이면 그 보기를 쓴다(즉시, 트윈 없음). 포커스가 바뀌어도 사용자 보기는 그대로이고, refocusKey가 바뀔 때만 다시 맞춘다.
export function useMapCamera({ frame, target, size, limits, refocusKey }: Options) {
  const [shown, setShown] = useState<Box>(target)
  const [movedAt, setMovedAt] = useState<number | null>(null)
  const moved = movedAt === refocusKey
  const current = useRef<Box>(target)
  // 진행 중인 포커스 트윈을 멈춘다. 사용자가 움직이면 다음 프레임이 그 보기를 덮지 않게 바로 부른다.
  const stopTween = useRef<() => void>(() => {})
  const live = useRef({ size, limits, refocusKey })
  useEffect(() => {
    // 축소 한계를 지금 포커스에 맞춘 보기보다 좁게 두지 않는다(그러면 "지도 축소"가 오히려 확대한다).
    live.current = { size, limits: { ...limits, maxW: Math.max(limits.maxW, target[2]) }, refocusKey }
  })

  const key = target.join(' ')
  // 움직임 줄이기면 트윈이 없으니 포커스 상자를 렌더 중에 바로 쓴다(효과를 한 번 더 기다리지 않는다).
  const still = prefersReducedMotion()
  useEffect(() => {
    if (moved) return
    if (still) {
      current.current = key.split(' ').map(Number) as Box
      return
    }
    // 다시 맞출 때는 사용자가 두고 간 자리에서 출발한다.
    const stop = tween(current.current, key.split(' ').map(Number), MOTION.normal, (v) => {
      current.current = v as Box
      setShown(v as Box)
    })
    stopTween.current = stop
    return stop
  }, [key, moved, still])

  const move = useCallback<Move>((next) => {
    const { size: s, limits: liveLimits, refocusKey: k } = live.current
    if (!s.w || !s.h) return
    stopTween.current()
    // 사용자가 움직인 뒤 포커스가 좁아져도 지금 보기보다 좁게 막지 않는다(움직임 하나가 보기를 확대하지 않게).
    const l = { ...liveLimits, maxW: Math.max(liveLimits.maxW, current.current[2]) }
    const box = clampCamera(next(current.current, s, l), s, l)
    current.current = box
    setShown(box)
    setMovedAt(k)
  }, [])

  useEffect(() => {
    const el = frame.current
    return el ? attachGestures(el, move) : undefined
  }, [frame, move])

  const zoomBy = useCallback((factor: number) => move((vb, s, l) => zoomAt(vb, s, centerOf(s, l.insets), factor, l)), [move])
  // 화면의 한 점(px)을 중심으로 확대(묶음 핀을 누를 때).
  const zoomAtPoint = useCallback((point: Point, factor: number) => move((vb, s, l) => zoomAt(vb, s, point, factor, l)), [move])
  return { vb: moved || !still ? shown : target, moved, zoomBy, zoomAtPoint }
}

const pointOf = (el: HTMLElement, e: MouseEvent): Point => {
  const r = el.getBoundingClientRect()
  return [e.clientX - r.left, e.clientY - r.top]
}
const dist = (a: Point, b: Point) => Math.hypot(a[0] - b[0], a[1] - b[1])
const mid = (a: Point, b: Point): Point => [(a[0] + b[0]) / 2, (a[1] + b[1]) / 2]

// 휠·더블클릭·방향키. 포인터(끌기·두 손가락)는 attachPointers.
function attachGestures(el: HTMLElement, move: Move) {
  const onWheel = (e: WheelEvent) => {
    // 가로 스와이프(deltaY 0)는 지도를 움직이지 않는다(페이지에 넘긴다).
    if (!e.deltaY) return
    // 결과 목록이 화면 아래에 이어지면 일반 휠은 페이지를 이동시킨다. 두 손가락 확대는 유지한다.
    const page = el.ownerDocument.scrollingElement
    if (!e.ctrlKey && page && page.scrollHeight > page.clientHeight) return
    const unit = e.deltaMode === 1 ? 16 : e.deltaMode === 2 ? 400 : 1
    const delta = e.deltaY * unit
    if (e.ctrlKey && Math.abs(delta) >= TRACKPAD_MAX_DELTA) return
    e.preventDefault()
    const at = pointOf(el, e)
    const speed = WHEEL_ZOOM * (e.ctrlKey ? TRACKPAD_PINCH : 1)
    const factor = Math.min(WHEEL_STEP_MAX, Math.max(1 / WHEEL_STEP_MAX, Math.exp(-delta * speed)))
    move((vb, s, l) => zoomAt(vb, s, at, factor, l))
  }
  const onDoubleClick = (e: MouseEvent) => {
    if ((e.target as Element).closest('button')) return
    const at = pointOf(el, e)
    move((vb, s, l) => zoomAt(vb, s, at, DOUBLE_CLICK_ZOOM, l))
  }
  const onKey = (e: KeyboardEvent) => {
    // 브라우저 단축키(Ctrl/⌘ +·−, Alt+←)와 안쪽 핀·버튼의 키는 건드리지 않는다. 지도 자체에 초점이 있을 때만 받는다.
    if (e.ctrlKey || e.metaKey || e.altKey || e.target !== el) return
    const pan: Record<string, Point> = { ArrowLeft: [KEY_PAN_PX, 0], ArrowRight: [-KEY_PAN_PX, 0], ArrowUp: [0, KEY_PAN_PX], ArrowDown: [0, -KEY_PAN_PX] }
    const zoom: Record<string, number> = { '+': KEY_ZOOM, '=': KEY_ZOOM, '-': 1 / KEY_ZOOM }
    if (pan[e.key]) move((vb, s) => panBy(vb, s, ...pan[e.key]))
    else if (zoom[e.key]) move((vb, s, l) => zoomAt(vb, s, centerOf(s, l.insets), zoom[e.key], l))
    else return
    e.preventDefault()
  }
  const detachPointers = attachPointers(el, move)
  el.addEventListener('wheel', onWheel, { passive: false })
  el.addEventListener('dblclick', onDoubleClick)
  el.addEventListener('keydown', onKey)
  return () => {
    detachPointers()
    el.removeEventListener('wheel', onWheel)
    el.removeEventListener('dblclick', onDoubleClick)
    el.removeEventListener('keydown', onKey)
  }
}

// 손가락이 처음 닿은 자리(from)에서 지금 자리(now)까지: 하나면 이동, 둘이면 두 점 거리 비율로 확대하고 가운데점만큼 이동.
function gestureBox(at: Box, size: Size, limits: CameraLimits, from: Point[], now: Point[]): Box {
  if (now.length < 2) return panBy(at, size, now[0][0] - from[0][0], now[0][1] - from[0][1])
  const [a, b] = from
  const [m0, m1] = [mid(a, b), mid(now[0], now[1])]
  // 두 손가락이 같은 점에서 시작하면 비율을 낼 수 없으니 이동만 한다.
  const start = dist(a, b)
  const zoomed = start > 0 ? zoomAt(at, size, m0, dist(now[0], now[1]) / start, limits) : at
  return panBy(zoomed, size, m1[0] - m0[0], m1[1] - m0[1])
}

// 끌기 중 지도 밖으로 나가도 이어지게 포인터를 잡는다. 이미 끝난 포인터면 브라우저가 예외를 던지므로 그냥 둔다.
function capture(el: HTMLElement, pointerId: number) {
  try {
    el.setPointerCapture(pointerId)
  } catch {
    // 잡지 못해도 지도 안에서는 끌기가 된다.
  }
}

// 한 손가락(또는 마우스) 끌기 = 이동, 두 손가락 = 확대·이동. 끌기로 끝난 클릭은 캡처 단계에서 막는다.
function attachPointers(el: HTMLElement, move: Move) {
  const down = new Map<number, Point>()
  let start: { points: Point[]; at: Box | null } = { points: [], at: null }
  let dragging = false
  const guard = clickGuard(el)
  const restart = () => {
    start = { points: [...down.values()], at: null }
  }
  const onDown = (e: PointerEvent) => {
    // 마우스·펜은 주 버튼만 끈다(오른쪽 버튼은 메뉴, 가운데는 브라우저 몫).
    if (e.pointerType !== 'touch' && e.button !== 0) return
    // 새 손짓이 시작되면 지난 끌기의 클릭 막기는 끝난다(끌기 뒤 click이 오지 않는 브라우저가 있다).
    if (down.size === 0) guard.disarm()
    down.set(e.pointerId, pointOf(el, e))
    dragging = false
    restart()
  }
  const onMove = (e: PointerEvent) => {
    if (!down.has(e.pointerId)) return
    // pointerup을 놓친 마우스(메뉴가 가로챔 등)는 버튼을 떼고 움직이면 잊는다. 그냥 지나가는 마우스로 끌리지 않게.
    if (e.pointerType !== 'touch' && e.buttons === 0) {
      down.delete(e.pointerId)
      restart()
      return
    }
    down.set(e.pointerId, pointOf(el, e))
    const now = [...down.values()]
    if (!dragging && now.every((p, i) => dist(p, start.points[i] ?? p) <= DRAG_PX)) return
    if (!dragging) capture(el, e.pointerId)
    dragging = true
    move((vb, s, l) => {
      start.at ??= vb
      return gestureBox(start.at, s, l, start.points, now)
    })
  }
  const onUp = (e: PointerEvent) => {
    down.delete(e.pointerId)
    if (dragging) guard.arm()
    restart()
  }
  const pairs = [['pointerdown', onDown], ['pointermove', onMove], ['pointerup', onUp], ['pointercancel', onUp]] as [string, EventListener][]
  for (const [type, fn] of pairs) el.addEventListener(type, fn)
  return () => {
    for (const [type, fn] of pairs) el.removeEventListener(type, fn)
    guard.detach()
  }
}

// 끌기로 끝난 클릭을 캡처 단계에서 한 번 막는다. 새 손짓이 시작되거나 키보드로 누른 click(detail 0)이면 풀린다.
function clickGuard(el: HTMLElement) {
  let armed = false
  const onClick = (e: MouseEvent) => {
    if (e.detail === 0) armed = false
    if (!armed) return
    armed = false
    e.stopPropagation()
    e.preventDefault()
  }
  el.addEventListener('click', onClick, { capture: true })
  return {
    arm: () => {
      armed = true
    },
    disarm: () => {
      armed = false
    },
    detach: () => el.removeEventListener('click', onClick, { capture: true }),
  }
}
