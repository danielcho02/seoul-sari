import { act, fireEvent, render } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { GuPhoto, GuSlideshow } from './Media'

const READY = { label: '관악구', downloaded: true, source_page: 'https://example.org', author: 'a', license: 'CC BY 4.0', license_url: null }
const PHOTOS = [{ sgg5: '11620' }, { sgg5: '11650' }, { sgg5: '11680' }, { sgg5: '11710' }]

afterEach(() => {
  vi.unstubAllGlobals()
  vi.useRealTimers()
})

describe('GuPhoto', () => {
  it('keeps a same-ratio gray slot when the gu has no photo (구로구 is excluded)', () => {
    const { container } = render(<GuPhoto sgg5="11530" variant="thumb" />)
    expect(container.querySelector('.media-ph')).toHaveAttribute('aria-hidden', 'true')
    expect(container.querySelector('img')).toBeNull()
  })

  it('loads the webp with explicit size, and falls back to gray if it fails', () => {
    const { container } = render(<GuPhoto sgg5="11620" variant="hero" credit={READY} />)
    const img = container.querySelector('img')!
    expect(img).toHaveAttribute('src', '/media/gu/11620.webp')
    expect(img).toHaveAttribute('width', '1200')
    expect(img).toHaveAttribute('height', '750')
    expect(img).toHaveAttribute('loading', 'lazy')
    expect(img).toHaveAttribute('alt', '')
    expect(img).toHaveAttribute('aria-hidden', 'true')
    expect(img).toHaveAttribute('decoding', 'async')
    fireEvent.error(img)
    expect(container.querySelector('img')).toBeNull()
    expect(container.querySelector('.media-ph')).not.toBeNull()
  })

  it('uses the 240×150 thumbnail file for list items', () => {
    const { container } = render(<GuPhoto sgg5="11620" variant="thumb" credit={READY} />)
    expect(container.querySelector('img')).toHaveAttribute('src', '/media/gu/11620-thumb.webp')
  })
})

describe('GuSlideshow', () => {
  const current = (c: HTMLElement) => c.querySelector('.slide.is-on')?.getAttribute('src')

  it('is a gray block when no photo is available', () => {
    const { container } = render(<GuSlideshow photos={[]} />)
    expect(container.querySelector('.media-ph')).not.toBeNull()
  })

  it('shows one still photo under reduced motion (tests have no matchMedia)', () => {
    vi.useFakeTimers()
    const { container } = render(<GuSlideshow photos={PHOTOS} />)
    act(() => void vi.advanceTimersByTime(30_000))
    expect(current(container)).toBe('/media/gu/11620.webp')
    expect(container.querySelectorAll('img')).toHaveLength(1)
  })

  it('crossfades every 7 s, keeping only the previous, current and next photo in the page', () => {
    vi.stubGlobal('matchMedia', () => ({ matches: false }))
    vi.useFakeTimers()
    const { container } = render(<GuSlideshow photos={PHOTOS} />)
    const srcs = () => Array.from(container.querySelectorAll('img')).map((i) => i.getAttribute('src'))
    expect(srcs()).toEqual(['/media/gu/11620.webp', '/media/gu/11650.webp', '/media/gu/11710.webp'])
    act(() => void vi.advanceTimersByTime(7000))
    expect(current(container)).toBe('/media/gu/11650.webp')
    expect(srcs()).toEqual(['/media/gu/11620.webp', '/media/gu/11650.webp', '/media/gu/11680.webp'])
  })

  it('stops when the user turns on reduced motion mid-session', () => {
    let reduce = false
    const listeners: (() => void)[] = []
    vi.stubGlobal('matchMedia', () => ({
      get matches() {
        return reduce
      },
      addEventListener: (_: string, cb: () => void) => listeners.push(cb),
      removeEventListener: vi.fn(),
    }))
    vi.useFakeTimers()
    const { container } = render(<GuSlideshow photos={PHOTOS} />)
    act(() => void vi.advanceTimersByTime(7000))
    expect(current(container)).toBe('/media/gu/11650.webp')

    reduce = true
    act(() => listeners.forEach((cb) => cb()))
    act(() => void vi.advanceTimersByTime(21_000))
    expect(current(container)).toBe('/media/gu/11650.webp')
    expect(container.querySelectorAll('img')).toHaveLength(1)
  })

  it('pauses while the tab is hidden', () => {
    vi.stubGlobal('matchMedia', () => ({ matches: false }))
    vi.useFakeTimers()
    const { container } = render(<GuSlideshow photos={PHOTOS} />)
    act(() => void vi.advanceTimersByTime(7000))
    expect(current(container)).toBe('/media/gu/11650.webp')

    const hidden = vi.spyOn(document, 'hidden', 'get').mockReturnValue(true)
    act(() => void document.dispatchEvent(new Event('visibilitychange')))
    act(() => void vi.advanceTimersByTime(21_000))
    expect(current(container)).toBe('/media/gu/11650.webp')
    hidden.mockRestore()
  })
})
