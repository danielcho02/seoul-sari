// 움직임 토큰과 rAF 트윈. ecc:motion-foundations 규칙(250ms 이하 ease-out, transform·opacity·viewBox만,
// 동작 줄이기면 즉시 끝냄)을 라이브러리 없이 따른다. CSS 쪽 값은 app.css의 --motion-* 변수와 같다.

export const MOTION = {
  fast: 160,
  normal: 240,
  // 퇴장은 등장보다 짧고 조용하게(make-interfaces-feel-better).
  exit: 150,
} as const

export const REDUCED_MOTION_QUERY = '(prefers-reduced-motion: reduce)'

export const easeOut = (t: number) => 1 - (1 - t) ** 3

// matchMedia가 없는 환경(테스트·구형 브라우저)도 움직임 없이 바로 끝낸다.
export function prefersReducedMotion(): boolean {
  if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') return true
  return window.matchMedia(REDUCED_MOTION_QUERY).matches
}

// from→to를 duration 동안 보간해 onFrame에 넘긴다. 반환값을 부르면 멈춘다.
export function tween(
  from: number[],
  to: number[],
  duration: number,
  onFrame: (values: number[]) => void,
): () => void {
  if (prefersReducedMotion() || duration <= 0 || from.every((f, i) => f === to[i])) {
    onFrame(to)
    return () => {}
  }
  let frame = 0
  const start = performance.now()
  const step = (now: number) => {
    const t = Math.min(1, Math.max(0, (now - start) / duration))
    const e = easeOut(t)
    onFrame(from.map((f, i) => f + (to[i] - f) * e))
    if (t < 1) frame = requestAnimationFrame(step)
  }
  frame = requestAnimationFrame(step)
  return () => cancelAnimationFrame(frame)
}
