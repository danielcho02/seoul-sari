import { useId, useRef, type ReactNode } from 'react'
import { useDialog } from '../hooks/useDialog'
import { Icon } from './Icon'

interface Props {
  title: string
  onClose: () => void
  children: ReactNode
  className?: string
}

// 결과 화면의 조건 시트와 데이터 안내가 같이 쓰는 모달. 초점을 가두고, Esc로 닫고, 연 버튼으로 초점을 돌려준다.
// 모바일은 아래에서 올라오는 시트, 데스크톱은 가운데 패널(CSS).
export default function Sheet({ title, onClose, children, className = '' }: Props) {
  const id = useId()
  const root = useRef<HTMLDivElement>(null)
  useDialog(true, onClose, root, { trap: true })
  return (
    <div className="sheet-backdrop">
      <div ref={root} className={`sheet ${className}`} role="dialog" aria-modal="true" aria-labelledby={id}>
        <div className="sheet-head">
          <h2 id={id}>{title}</h2>
          <button type="button" className="icon-button" aria-label="닫기" onClick={onClose}>
            <Icon name="close" />
          </button>
        </div>
        <div className="sheet-body">{children}</div>
      </div>
    </div>
  )
}
