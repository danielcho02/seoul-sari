import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const geometry = { type: 'Polygon', coordinates: [[[127, 37], [128, 37], [128, 38], [127, 38], [127, 37]]] }
const revision = { iistart: '2020-04-01T00:00:00Z', continue: '||' }
const page = (title) => ({ title, imageinfo: [{ sha1: 'latest' }] })

describe('collector Commons requests', () => {
  let collector
  let fetchMock
  let starts

  beforeEach(async () => {
    vi.resetModules()
    collector = await import('./collect-commons.mjs')
    vi.useFakeTimers({ toFake: ['performance', 'setTimeout', 'clearTimeout'] })
    starts = []
    fetchMock = vi.fn()
    vi.stubGlobal('fetch', (_url, { body }) => {
      starts.push(performance.now())
      return Promise.resolve({ ok: true, json: async () => fetchMock(body) })
    })
  })

  afterEach(() => {
    vi.unstubAllGlobals()
    vi.useRealTimers()
  })

  it('spaces category pages, geosearch, nested splits, siblings, the next batch and the next dong', async () => {
    const order = []
    fetchMock.mockImplementation((body) => {
      const list = body.get('list')
      if (list === 'categorymembers') {
        const next = body.has('cmcontinue')
        order.push(next ? 'category-2' : 'category-1')
        return { query: { categorymembers: [{ title: next ? 'B' : 'A' }] }, ...(!next && { continue: { cmcontinue: 'more' } }) }
      }
      if (list === 'geosearch') {
        order.push(list)
        return { query: { geosearch: [] } }
      }
      const titles = body.get('titles')
      order.push(titles)
      if (titles.includes('|')) return { continue: { cocontinue: 'more' }, query: { pages: [page('partial')] } }
      return { query: { pages: [page(titles)] }, ...(titles === 'A' && { continue: revision }) }
    })

    const run = (async () => {
      const category = await collector.categoryFiles('example')
      await collector.geoFiles(geometry)
      const files = await collector.fileInfo([...category.titles, 'C', 'D', 'E'], 4)
      await collector.geoFiles(geometry)
      return files
    })()
    await vi.runAllTimersAsync()
    expect((await run).map((p) => p.asked)).toEqual(['A', 'B', 'C', 'D', 'E'])
    expect(order).toEqual(['category-1', 'category-2', 'geosearch', 'A|B|C|D', 'A|B', 'A', 'B', 'C|D', 'C', 'D', 'E', 'geosearch'])
    for (let i = 1; i < starts.length; i++) expect(starts[i] - starts[i - 1], order[i]).toBeGreaterThanOrEqual(1000)
  })

  it('spaces retries and overlapping calls from the previous actual start', async () => {
    fetchMock.mockResolvedValueOnce({ error: { code: 'maxlag' } }).mockResolvedValue({ query: { geosearch: [] } })
    const requests = Promise.all([collector.geoFiles(geometry), collector.geoFiles(geometry), collector.geoFiles(geometry)])
    await vi.runAllTimersAsync()
    expect(await requests).toHaveLength(3)
    expect(starts).toHaveLength(4)
    for (let i = 1; i < starts.length; i++) expect(starts[i] - starts[i - 1]).toBeGreaterThanOrEqual(1000)
  })

  it.each([
    ['generic continue alone', { continue: '||' }, [page('A')]],
    ['empty continuation object', {}, [page('A')]],
    ['blank revision cursor', { iistart: ' ' }, [page('A')]],
    ['non-string cursor', { iistart: true }, [page('A')]],
    ['additional coordinate continuation', { ...revision, cocontinue: 'more' }, [page('A')]],
    ['no page', revision, []],
    ['missing image information', revision, [{ title: 'A' }]],
    ['empty image information', revision, [{ title: 'A', imageinfo: [] }]],
  ])('rejects incomplete single-file responses with %s', async (_, continuation, pages) => {
    fetchMock.mockReturnValue({ continue: continuation, query: { pages } })
    await expect(collector.fileInfo(['A'])).rejects.toThrow(/파일 정보가 한 번에 다 오지 않음/)
    expect(starts).toHaveLength(1)
  })
})
