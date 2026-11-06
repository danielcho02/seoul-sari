import { useEffect, useRef, useState, type RefObject } from 'react'
import { useReducedMotion } from '../hooks/useMotion'
import { guCredit, guPhotoUrl, guWithPhotos, usedCredits, type MediaCredit } from '../media/media'

const SIZE = { hero: [1200, 750], thumb: [240, 150] } as const

interface GuPhotoProps {
  sgg5: string
  variant: keyof typeof SIZE
  // 테스트에서 받은 파일이 있는 경우를 흉내 낸다.
  credit?: MediaCredit
}

// 구 대표 사진. 파일이 없거나 불러오지 못하면 같은 비율의 회색 자리를 둔다. 내용 정보가 아니라 alt는 비운다.
export function GuPhoto({ sgg5, variant, credit }: GuPhotoProps) {
  const entry = credit ?? guCredit(sgg5)
  const [failed, setFailed] = useState(false)
  if (!entry?.downloaded || failed) return <span className={`media media-${variant} media-ph`} aria-hidden="true" />
  const [w, h] = SIZE[variant]
  return (
    <img
      className={`media media-${variant}`}
      src={guPhotoUrl(sgg5, variant)}
      width={w}
      height={h}
      alt=""
      aria-hidden="true"
      loading="lazy"
      decoding="async"
      onError={() => setFailed(true)}
    />
  )
}

// 작가·라이선스·원본 링크·손질 내역. 상세 사진 설명과 사진 출처 목록이 같이 쓴다.
export function Credit({ credit }: { credit: MediaCredit }) {
  return (
    <>
      {credit.author} ·{' '}
      {credit.license_url ? (
        <a href={credit.license_url} target="_blank" rel="noopener noreferrer">
          {credit.license}
        </a>
      ) : (
        credit.license
      )}{' '}
      ·{' '}
      <a href={credit.source_page ?? undefined} target="_blank" rel="noopener noreferrer">
        원본
      </a>
      {credit.edited && <> · {credit.edited}</>}
    </>
  )
}

// focus: 상세 사진의 "출처"로 열었을 때 초점을 받을 항목(그 구)과 그 항목을 가리킬 ref.
export function PhotoCredits({ focus }: { focus?: { sgg5: string; ref: RefObject<HTMLLIElement | null> } }) {
  const credits = usedCredits()
  if (!credits.length) return <p>구 대표 사진은 준비 중입니다.</p>
  return (
    <ul className="credits" aria-label="사진 출처">
      {credits.map(([sgg5, c]) => {
        const target = focus?.sgg5 === sgg5
        return (
          <li key={sgg5} ref={target ? focus.ref : undefined} tabIndex={target ? -1 : undefined}>
            {c.label}: <Credit credit={c} />
          </li>
        )
      })}
    </ul>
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
          src={guPhotoUrl(photos[i].sgg5, 'hero')}
          alt=""
          width={1200}
          height={750}
          decoding="async"
        />
      ))}
    </div>
  )
}
