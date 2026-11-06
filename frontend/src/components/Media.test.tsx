import { act, fireEvent, render } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { DongPhoto, GuSlideshow } from './Media'

const PHOTOS = [{ sgg5: '11620' }, { sgg5: '11650' }, { sgg5: '11680' }, { sgg5: '11710' }]

afterEach(() => {
  vi.unstubAllGlobals()
  vi.useRealTimers()
})

describe('DongPhoto', () => {
  it('loads the dong webp (960×600) lazily with an empty alt', () => {
    const { container } = render(<DongPhoto admCd10="1162058500" />)
    const img = container.querySelector('img')!
    expect(img).toHaveAttribute('src', '/media/dong/1162058500.webp')
    expect(img).toHaveAttribute('width', '960')
    expect(img).toHaveAttribute('height', '600')
    expect(img).toHaveAttribute('loading', 'lazy')
    expect(img).toHaveAttribute('decoding', 'async')
    expect(img).toHaveAttribute('alt', '')
    expect(img).toHaveAttribute('aria-hidden', 'true')
  })

  it('removes itself when the file fails, so the silhouette under it stays visible', () => {
    const { container } = render(<DongPhoto admCd10="1162058500" />)
    fireEvent.error(container.querySelector('img')!)
    expect(container).toBeEmptyDOMElement()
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
