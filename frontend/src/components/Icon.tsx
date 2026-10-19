import { useTweenedNumber } from '../hooks/useMotion'

// 쓰는 아이콘이 몇 개뿐이라 인라인 SVG로 둔다. 모두 장식이며 이름은 버튼이나 옆 글자가 가진다.
const PATHS = {
  search: 'M11 4a7 7 0 1 0 4.3 12.5l4.1 4.1 1.4-1.4-4.1-4.1A7 7 0 0 0 11 4Zm0 2a5 5 0 1 1 0 10 5 5 0 0 1 0-10Z',
  filter: 'M4 6h16v2H4V6Zm3 5h10v2H7v-2Zm3 5h4v2h-4v-2Z',
  close: 'm6.4 5 5.6 5.6L17.6 5 19 6.4 13.4 12l5.6 5.6-1.4 1.4-5.6-5.6L6.4 19 5 17.6l5.6-5.6L5 6.4 6.4 5Z',
  chevron: 'm9 6 6 6-6 6-1.4-1.4 4.6-4.6-4.6-4.6L9 6Z',
  walk: 'M13.5 2.5a2 2 0 1 1 0 4 2 2 0 0 1 0-4ZM12 7.6l2.4.4-1.7 6.4-2.4-.4ZM10.3 13.4l2.3.8-3 7.4H7.3ZM11 14.8l1.8-1.6 3 3.4 1 5h-2.2l-.8-4ZM12.4 8.4l1.2 1.6-3.2 3-1.2-1.4ZM13.4 9.8l1-1.6 3.4 2.2-1 1.6Z',
} as const

export function Icon({ name }: { name: keyof typeof PATHS }) {
  return (
    <svg className="icon" viewBox="0 0 24 24" width="20" height="20" aria-hidden="true" focusable="false">
      <path d={PATHS[name]} fill="currentColor" />
    </svg>
  )
}

// 값이 바뀌면 이전 값에서 세어 올라가는 숫자(동작 줄이기면 즉시).
export function Num({ value, digits = 0 }: { value: number; digits?: number }) {
  const shown = useTweenedNumber(value)
  return <>{shown.toLocaleString('ko-KR', { minimumFractionDigits: digits, maximumFractionDigits: digits })}</>
}
