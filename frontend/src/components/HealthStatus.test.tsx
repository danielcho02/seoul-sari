import { render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import HealthStatus from './HealthStatus'

function mockFetch(impl: () => Promise<Response>) {
  const fn = vi.fn(impl)
  vi.stubGlobal('fetch', fn)
  return fn
}

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('HealthStatus', () => {
  it('shows a loading state first', () => {
    mockFetch(() => new Promise(() => {}))

    render(<HealthStatus />)

    expect(screen.getByRole('status')).toHaveTextContent('확인 중')
  })

  it('shows ok when /health answers {"status":"ok"}', async () => {
    const fetchFn = mockFetch(async () => Response.json({ status: 'ok' }))

    render(<HealthStatus />)

    expect(await screen.findByRole('status')).toHaveTextContent('API 정상')
    expect(fetchFn).toHaveBeenCalledWith('/health', { signal: expect.any(AbortSignal) })
  })

  it('keeps one status region from loading to ok so screen readers announce the change', async () => {
    mockFetch(async () => Response.json({ status: 'ok' }))

    render(<HealthStatus />)
    const region = screen.getByRole('status')

    expect(await screen.findByText('API 정상')).toBe(region)
  })

  // 화면이 열릴 때마다 저절로 하는 확인이라 경고(alert)로 띄우지 않는다. 회색 점 + "API 오프라인", 자세한 이유는 title에.
  it.each([
    ['the body is not {"status":"ok"}', async () => Response.json({ status: 'down' }), '예상하지 못한 응답'],
    ['the API does not answer in time', async () => {
      throw new DOMException('signal timed out', 'TimeoutError')
    }, '응답 시간 초과'],
    ['the API returns a non-2xx status', async () => new Response('boom', { status: 500 }), 'HTTP 500'],
    ['the network request fails', async () => {
      throw new TypeError('Failed to fetch')
    }, 'Failed to fetch'],
  ] as const)('shows a neutral offline status when %s', async (_, impl, detail) => {
    mockFetch(impl)

    render(<HealthStatus />)

    const status = screen.getByRole('status')
    await waitFor(() => expect(status).toHaveTextContent('API 오프라인'))
    expect(status).toHaveAttribute('title', `API 연결 실패: ${detail}`)
    expect(status).toHaveClass('is-offline')
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
  })
})
