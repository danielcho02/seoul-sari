import { useCallback, useEffect, useRef, useState, useSyncExternalStore } from 'react'
import type { Box } from '../lib/mapFocus'
import { MOTION, prefersReducedMotion, REDUCED_MOTION_QUERY, tween } from '../lib/motion'

// OS의 "동작 줄이기" 설정을 따라간다(세션 중에 바꿔도 바로 반영). matchMedia가 없으면 줄인 것으로 본다.
function subscribe(onChange: () => void) {
  if (typeof window.matchMedia !== 'function') return () => {}
  const query = window.matchMedia(REDUCED_MOTION_QUERY)
  query.addEventListener?.('change', onChange)
  return () => query.removeEventListener?.('change', onChange)
}

export function useReducedMotion(): boolean {
  return useSyncExternalStore(subscribe, prefersReducedMotion, () => true)
}

// 닫을 때 짧은 퇴장(150ms)을 보여 준 뒤 onClose를 부른다. 동작 줄이기면 바로 닫는다.
export function useExit(onClose: () => void): [closing: boolean, close: () => void] {
  const [closing, setClosing] = useState(false)
  const timer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined)
  const latest = useRef(onClose)

  useEffect(() => {
    latest.current = onClose
  })

  useEffect(() => () => clearTimeout(timer.current), [])

  const close = useCallback(() => {
    if (prefersReducedMotion()) return latest.current()
    setClosing(true)
    clearTimeout(timer.current)
    timer.current = setTimeout(() => latest.current(), MOTION.exit)
  }, [])

  return [closing, close]
}

// 지도 viewBox를 목표 상자로 옮긴다(rAF 트윈, 새 목표나 언마운트 때 취소). 동작 줄이기면 바로 바뀐다.
export function useViewBoxTween(target: Box): Box {
  const [box, setBox] = useState<Box>(target)
  const current = useRef<Box>(target)
  const key = target.join(' ')

  useEffect(() => {
    const to = key.split(' ').map(Number)
    return tween(current.current, to, MOTION.normal, (v) => {
      current.current = v as Box
      setBox(v as Box)
    })
  }, [key])

  return prefersReducedMotion() ? target : box
}

// 숫자가 바뀌면 이전 값에서 세어 올라간다. 동작 줄이기면 바로 새 값.
export function useTweenedNumber(value: number): number {
  const [shown, setShown] = useState(value)
  const current = useRef(value)

  useEffect(
    () =>
      tween([current.current], [value], MOTION.normal, ([v]) => {
        current.current = v
        setShown(v)
      }),
    [value],
  )

  return prefersReducedMotion() ? value : shown
}
