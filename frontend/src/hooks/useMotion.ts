import { useEffect, useRef, useState } from 'react'
import type { Box } from '../lib/mapFocus'
import { MOTION, prefersReducedMotion, tween } from '../lib/motion'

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
