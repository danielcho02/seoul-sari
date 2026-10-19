import { render } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { GuMedia, SeoulLoop } from './Media'

const READY = { label: '관악구', downloaded: true, source_page: 'https://example.org', author: 'a', license: 'CC BY 4.0', license_url: null }

afterEach(() => {
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

describe('GuMedia', () => {
  it('keeps a same-ratio gray slot until the file is downloaded', () => {
    const { container } = render(<GuMedia admCd10="1162059500" size="thumb" />)
    expect(container.querySelector('.media-ph')).toHaveAttribute('aria-hidden', 'true')
    expect(container.querySelector('img')).toBeNull()
  })

  it('serves AVIF, WebP and a lazy JPEG with explicit size once downloaded', () => {
    const { container } = render(<GuMedia admCd10="1162059500" size="hero" credit={READY} />)
    const sources = Array.from(container.querySelectorAll('source')).map((s) => s.getAttribute('srcset'))
    expect(sources).toEqual(['/media/gu/1162-960.avif', '/media/gu/1162-960.webp'])
    const img = container.querySelector('img')!
    expect(img).toHaveAttribute('src', '/media/gu/1162-960.jpg')
    expect(img).toHaveAttribute('width', '960')
    expect(img).toHaveAttribute('height', '600')
    expect(img).toHaveAttribute('loading', 'lazy')
    expect(img).toHaveAttribute('alt', '')
  })
})

describe('SeoulLoop', () => {
  it('is a placeholder until the clip is downloaded', () => {
    const { container } = render(<SeoulLoop />)
    expect(container.querySelector('video')).toBeNull()
  })

  it('is a muted inline loop with a poster and pauses under reduced motion', () => {
    const pause = vi.spyOn(HTMLMediaElement.prototype, 'pause').mockImplementation(() => {})
    const { container } = render(<SeoulLoop credit={READY} />)
    const video = container.querySelector('video')!
    expect(video.muted).toBe(true)
    expect(video).toHaveAttribute('playsinline')
    expect(video).toHaveAttribute('loop')
    expect(video).toHaveAttribute('poster', '/media/video/seoul-loop-poster.jpg')
    expect(Array.from(video.querySelectorAll('source')).map((s) => s.getAttribute('type'))).toEqual(['video/webm', 'video/mp4'])
    // 테스트 환경은 matchMedia가 없어 동작 줄이기로 본다.
    expect(pause).toHaveBeenCalled()
  })

  it('plays only while on screen when motion is allowed', () => {
    vi.stubGlobal('matchMedia', () => ({ matches: false }))
    let callback: (entries: { isIntersecting: boolean }[]) => void = () => {}
    const disconnect = vi.fn()
    vi.stubGlobal(
      'IntersectionObserver',
      vi.fn(function IO(cb: typeof callback) {
        callback = cb
        return { observe: vi.fn(), disconnect }
      }),
    )
    const play = vi.spyOn(HTMLMediaElement.prototype, 'play').mockResolvedValue()
    const pause = vi.spyOn(HTMLMediaElement.prototype, 'pause').mockImplementation(() => {})
    const { unmount } = render(<SeoulLoop credit={READY} />)

    callback([{ isIntersecting: true }])
    expect(play).toHaveBeenCalled()
    callback([{ isIntersecting: false }])
    expect(pause).toHaveBeenCalled()
    unmount()
    expect(disconnect).toHaveBeenCalled()
  })
})
