import { useEffect, useId, useRef, type ReactNode, type RefObject } from 'react'
import { useDialog } from '../hooks/useDialog'
import { useExit } from '../hooks/useMotion'
import { Icon } from './Icon'

interface Props {
  title: string
  onClose: () => void
  children: ReactNode
  className?: string
  // 연 버튼이 닫힐 때 이미 사라졌으면(예: 오류 줄의 "조건 고치기") 초점을 돌려줄 곳.
  returnFocus?: RefObject<HTMLElement | null>
  // 열릴 때 초점을 줄 요소(없으면 첫 번째 초점 가능한 요소).
  initialFocus?: RefObject<HTMLElement | null>
}

// 결과 화면의 조건 시트와 데이터 안내가 같이 쓰는 모달(motion-patterns 모달 규칙):
// 초점 가두기, Esc로 닫기, 뒤 페이지 스크롤 잠금, role="dialog" + aria-modal, 짧은 퇴장.
// 모바일은 아래에서 올라오는 시트, 데스크톱은 가운데 패널(CSS).
export default function Sheet({ title, onClose, children, className = '', returnFocus, initialFocus }: Props) {
  const id = useId()
  const root = useRef<HTMLDivElement>(null)
  const [closing, close] = useExit(onClose)
  useDialog(true, close, root, { trap: true, returnFocus, initialFocus })

  useEffect(() => {
    const previous = document.body.style.overflow
    document.body.style.overflow = 'hidden'
    return () => {
      document.body.style.overflow = previous
    }
  }, [])

  return (
    <div className={closing ? 'sheet-backdrop is-closing' : 'sheet-backdrop'}>
      <div
        ref={root}
        className={`sheet ${className}${closing ? ' is-closing' : ''}`}
        role="dialog"
        aria-modal="true"
        aria-labelledby={id}
      >
        <div className="sheet-head">
          <h2 id={id}>{title}</h2>
          <button type="button" className="icon-button" aria-label="닫기" onClick={close}>
            <Icon name="close" />
          </button>
        </div>
        <div className="sheet-body">{children}</div>
      </div>
    </div>
  )
}
