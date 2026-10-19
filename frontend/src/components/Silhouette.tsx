import { useDongMap } from '../hooks/useDongMap'

// 동의 실제 경계 모양. 사진이 없을 때 목록 썸네일과 상세 머리의 그림이 된다.
export default function Silhouette({ admCd10, className }: { admCd10: string; className: string }) {
  const map = useDongMap()
  const shape = map.status === 'ready' ? map.map.byCode.get(admCd10) : undefined
  return (
    <span className={className} aria-hidden="true">
      {shape && (
        <svg className="silhouette" viewBox={shape.box.join(' ')} preserveAspectRatio="xMidYMid meet">
          <path d={shape.d} />
        </svg>
      )}
    </span>
  )
}
