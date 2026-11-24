import { useEffect, useRef, type RefObject } from 'react'

const FOCUSABLE = 'a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea, [tabindex]:not([tabindex="-1"])'

interface Options {
  // 모달(모바일 필터 시트)이면 Tab을 안에 가둔다.
  trap?: boolean
  // 열릴 때 초점을 줄 요소. 없으면 잘못된 칸(aria-invalid), 그것도 없으면 첫 번째 초점 가능한 요소.
  initialFocus?: RefObject<HTMLElement | null>
  // 주면 Esc를 닫기 대신 이 함수가 처리한다(상세 패널: 위치 줄에서는 서울 전체로 돌아가기).
  onEscape?: (e: KeyboardEvent) => void
  // 닫힐 때 연 요소가 DOM에서 사라졌으면 초점을 줄 곳.
  returnFocus?: RefObject<HTMLElement | null>
}

// 열리면 초점을 안으로 옮기고, Esc로 닫고, 닫히면 연 요소로 초점을 돌려준다.
export function useDialog(open: boolean, onClose: () => void, ref: RefObject<HTMLElement | null>, options: Options = {}) {
  const handlers = useRef({ onClose, onEscape: options.onEscape })
  const { trap = false, initialFocus, returnFocus } = options

  useEffect(() => {
    handlers.current = { onClose, onEscape: options.onEscape }
  })

  useEffect(() => {
    const root = ref.current
    if (!open || !root) return
    const opener = document.activeElement as HTMLElement | null
    // 결과 제목처럼 대화상자가 열린 동안 그대로 있는 요소다. 열 때 잡아 둔다.
    const fallback = returnFocus?.current
    // 서버가 거절한 칸을 들고 열린 조건 시트는 그 칸부터 고치게 한다.
    const invalid = root.querySelector<HTMLElement>('[aria-invalid="true"]')
    const first = initialFocus?.current ?? invalid ?? root.querySelector<HTMLElement>(FOCUSABLE)
    // 오류 입력란은 바로 고칠 수 있게 드러내고, 일반 초점 이동은 패널 스크롤을 유지한다.
    first?.focus({ preventScroll: first !== invalid })

    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        e.preventDefault()
        const { onEscape, onClose: close } = handlers.current
        if (onEscape) onEscape(e)
        else close()
        return
      }
      if (!trap || e.key !== 'Tab') return
      const items = Array.from(root.querySelectorAll<HTMLElement>(FOCUSABLE))
      if (!items.length) return
      const [head, tail] = [items[0], items[items.length - 1]]
      if (e.shiftKey && document.activeElement === head) {
        e.preventDefault()
        tail.focus()
      } else if (!e.shiftKey && document.activeElement === tail) {
        e.preventDefault()
        head.focus()
      }
    }
    root.addEventListener('keydown', onKey)
    return () => {
      root.removeEventListener('keydown', onKey)
      // 초점이 패널 안에 있었거나 패널과 함께 사라졌을 때만 연 요소로 돌려준다.
      // (다른 항목을 눌러 패널이 바뀌는 중이면 사용자가 누른 곳에 초점을 둔다.)
      const active = document.activeElement
      const lost = !active || active === document.body || root.contains(active)
      if (!lost) return
      if (opener?.isConnected) opener.focus()
      else if (fallback?.isConnected) fallback.focus()
    }
  }, [open, ref, trap, initialFocus, returnFocus])
}
