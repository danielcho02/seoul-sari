import { useEffect, useRef } from 'react'
import { prefersReducedMotion } from '../lib/motion'
import { guSlot, mediaCredit, mediaUrl, VIDEO_SLOT, type MediaCredit } from '../media/media'

const SIZES = { thumb: [320, 200], hero: [960, 600] } as const

interface GuMediaProps {
  admCd10: string
  size: keyof typeof SIZES
  eager?: boolean
  // 테스트에서 받은 파일이 있는 경우를 흉내 낸다.
  credit?: MediaCredit
}

// 구별 풍경 사진(16:10). 파일이 없으면 같은 비율의 회색 자리. 내용 정보가 아니라 alt는 비운다.
export function GuMedia({ admCd10, size, eager = false, credit }: GuMediaProps) {
  const slot = guSlot(admCd10)
  const entry = credit ?? mediaCredit(slot)
  const [w, h] = SIZES[size]
  if (!entry?.downloaded) return <span className={`media media-${size} media-ph`} aria-hidden="true" />
  const src = (ext: string) => mediaUrl(`${slot}-${w}.${ext}`)
  return (
    <picture className={`media media-${size}`}>
      <source type="image/avif" srcSet={src('avif')} />
      <source type="image/webp" srcSet={src('webp')} />
      <img src={src('jpg')} width={w} height={h} alt="" loading={eager ? 'eager' : 'lazy'} decoding="async" />
    </picture>
  )
}

// 첫 화면 뒤에 흐리게 까는 짧은 서울 영상. 동작 줄이기거나 화면 밖이면 멈춘다.
export function SeoulLoop({ credit }: { credit?: MediaCredit }) {
  const video = useRef<HTMLVideoElement>(null)
  const entry = credit ?? mediaCredit(VIDEO_SLOT)

  useEffect(() => {
    const el = video.current
    if (!el) return
    if (prefersReducedMotion()) return void el.pause()
    if (typeof IntersectionObserver === 'undefined') return
    const io = new IntersectionObserver(([e]) => (e.isIntersecting ? void el.play().catch(() => {}) : el.pause()))
    io.observe(el)
    return () => io.disconnect()
  }, [entry?.downloaded])

  if (!entry?.downloaded) return <span className="loop media-ph" aria-hidden="true" />
  return (
    <video
      ref={video}
      className="loop"
      muted
      loop
      playsInline
      preload="metadata"
      poster={mediaUrl(`${VIDEO_SLOT}-poster.jpg`)}
      aria-hidden="true"
    >
      <source src={mediaUrl(`${VIDEO_SLOT}.webm`)} type="video/webm" />
      <source src={mediaUrl(`${VIDEO_SLOT}.mp4`)} type="video/mp4" />
    </video>
  )
}
