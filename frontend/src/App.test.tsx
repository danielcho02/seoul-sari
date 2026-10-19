import { render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import App from './App'

function mockFetch(impl: () => Promise<Response>) {
  const fn = vi.fn(impl)
  vi.stubGlobal('fetch', fn)
  return fn
}

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('App', () => {
  it('shows the service name and a loading state first', () => {
    mockFetch(() => new Promise(() => {}))

    render(<App />)

    expect(screen.getByRole('heading', { level: 1 })).toHaveTextContent('seoul-sari')
    expect(screen.getByRole('status')).toHaveTextContent('확인 중')
  })

  it('shows ok when /health answers {"status":"ok"}', async () => {
    const fetchFn = mockFetch(async () => Response.json({ status: 'ok' }))

    render(<App />)

    expect(await screen.findByRole('status')).toHaveTextContent('API 정상')
    expect(fetchFn).toHaveBeenCalledWith('/health', { signal: expect.any(AbortSignal) })
  })

  it('keeps one status region from loading to ok so screen readers announce the change', async () => {
    mockFetch(async () => Response.json({ status: 'ok' }))

    render(<App />)
    const region = screen.getByRole('status')

    expect(await screen.findByText('API 정상')).toBe(region)
  })

  it('shows an error when the body is not {"status":"ok"}', async () => {
    mockFetch(async () => Response.json({ status: 'down' }))

    render(<App />)

    expect(await screen.findByRole('alert')).toHaveTextContent('예상하지 못한 응답')
  })

  it('shows a timeout message when the API does not answer in time', async () => {
    mockFetch(async () => {
      throw new DOMException('signal timed out', 'TimeoutError')
    })

    render(<App />)

    expect(await screen.findByRole('alert')).toHaveTextContent('응답 시간 초과')
  })

  it('shows an error when the API returns a non-2xx status', async () => {
    mockFetch(async () => new Response('boom', { status: 500 }))

    render(<App />)

    expect(await screen.findByRole('alert')).toHaveTextContent('HTTP 500')
  })

  it('shows an error when the network request fails', async () => {
    mockFetch(async () => {
      throw new TypeError('Failed to fetch')
    })

    render(<App />)

    expect(await screen.findByRole('alert')).toHaveTextContent('Failed to fetch')
  })
})
