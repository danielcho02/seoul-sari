import { useEffect, useRef, useState } from 'react'
import { useReducedMotion } from '../hooks/useMotion'
import { guWithPhotos, photoUrl } from '../media/media'

// 그 동의 사진(960×600). 받은 사진이 있는 동에서만 그린다. 불러오지 못하면 아무것도 그리지 않아 밑의 실루엣이 보인다.
// 내용 정보가 아니라 alt는 비운다.
export function DongPhoto({ admCd10 }: { admCd10: string }) {
  const [failed, setFailed] = useState(false)
  if (failed) return null
  return (
    <img
      className="media media-hero"
      src={photoUrl('dong', admCd10)}
      width={960}
      height={600}
      alt=""
      aria-hidden="true"
      loading="lazy"
      decoding="async"
      onError={() => setFailed(true)}
    />
  )
}

const SLIDE_MS = 7000

// 첫 화면 뒤의 구 사진 슬라이드쇼(7초마다 1.2초 교차). 탭이 숨거나 화면 밖이면 멈추고, 동작 줄이기면 한 장만 둔다.
// 지금 사진·사라지는 앞 사진·미리 받는 다음 사진, 세 장만 그린다.
export function GuSlideshow({ photos = guWithPhotos() }: { photos?: { sgg5: string }[] }) {
  const root = useRef<HTMLDivElement>(null)
  const [index, setIndex] = useState(0)
  const [visible, setVisible] = useState(true)
  const still = useReducedMotion()
  const playing = visible && photos.length > 1 && !still

  useEffect(() => {
    const el = root.current
    const update = (onScreen = true) => setVisible(onScreen && !document.hidden)
    const onVisibility = () => update()
    document.addEventListener('visibilitychange', onVisibility)
    const io = el && typeof IntersectionObserver !== 'undefined' ? new IntersectionObserver(([e]) => update(e.isIntersecting)) : null
    if (el) io?.observe(el)
    return () => {
      document.removeEventListener('visibilitychange', onVisibility)
      io?.disconnect()
    }
  }, [])

  useEffect(() => {
    if (!playing) return
    const timer = setInterval(() => setIndex((i) => (i + 1) % photos.length), SLIDE_MS)
    return () => clearInterval(timer)
  }, [playing, photos.length])

  if (!photos.length)
    return (
      <div ref={root} className="slideshow" aria-hidden="true">
        <span className="media media-ph" />
      </div>
    )

  const n = photos.length
  const shown = still || n === 1 ? [index] : [(index - 1 + n) % n, index, (index + 1) % n]
  return (
    <div ref={root} className="slideshow" aria-hidden="true" data-playing={playing}>
      {/* 사진 순서대로 그려 DOM 위치가 바뀌지 않게 한다(위치가 바뀌면 전환이 끊길 수 있다). */}
      {[...new Set(shown)].sort((a, b) => a - b).map((i) => (
        <img
          key={photos[i].sgg5}
          className={i === index ? 'slide is-on' : 'slide'}
          src={photoUrl('gu', photos[i].sgg5)}
          alt=""
          width={1200}
          height={750}
          decoding="async"
        />
      ))}
    </div>
  )
}
