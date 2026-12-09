import { afterEach, describe, expect, it, vi } from 'vitest'
import * as envelopeModule from './envelope'
import { INITIAL_FORM, PRESET_DESTINATIONS, toBuildingRequest, toRequest } from '../lib/form'
import { createHttpClient, REQUEST_TIMEOUT_MS } from './httpClient'
import { recommendBuildingsNow, recommendNow, VALIDATION_ERROR_FIXTURE } from './mockClient'
import type { AreaRequest, AreaResponse } from './types'

// 실제 API 클라이언트(S5b). fetch는 vi.fn 스텁이다(MSW는 의존성에 없다).
// 봉투 해석 중 예외(코드 버그)를 흉내 내려고 fromEnvelope만 바꿔 끼울 수 있게 한다. 기본은 실제 구현이다.
vi.mock('./envelope', async (importOriginal) => {
  const actual = await importOriginal<typeof import('./envelope')>()
  return { ...actual, fromEnvelope: vi.fn(actual.fromEnvelope) }
})

const P1 = toRequest({ ...INITIAL_FORM, destination: PRESET_DESTINATIONS[0] })
const AREAS = '/v1/recommendations/areas'

const envelope = (status: number, body: unknown, headers: Record<string, string> = {}) => () =>
  Promise.resolve(Response.json(body, { status, headers }))

const envelope200 = () => Promise.resolve(Response.json(recommendNow(P1)))

const errorEnvelope = (code: string, message: string, fields: string[] = []) => ({
  success: false,
  data: null,
  error: { code, message, fields },
  meta: null,
})

function client(impl: (url: string, init: RequestInit) => Promise<Response>, baseUrl = '') {
  const fetch = vi.fn(impl)
  return { fetch, api: createHttpClient({ baseUrl, fetch }) }
}

afterEach(() => {
  vi.useRealTimers()
})

describe('createHttpClient — request', () => {
  it('POSTs the request body as JSON to /v1/recommendations/areas on the base URL', async () => {
    const { fetch, api } = client(envelope(200, recommendNow(P1)), 'https://api.example.test/')
    await api.recommend(P1)
    expect(fetch).toHaveBeenCalledTimes(1)
    const [url, init] = fetch.mock.calls[0]
    expect(url).toBe(`https://api.example.test${AREAS}`)
    expect(init.method).toBe('POST')
    expect(new Headers(init.headers).get('content-type')).toBe('application/json')
    expect(JSON.parse(init.body as string)).toEqual(P1)
    // 쿠키·자격 증명을 싣지 않는다(공개 API, CORS AllowCredentials 없음).
    expect(init.credentials).toBe('omit')
  })

  it('uses the same origin (dev proxy) when the base URL is empty', async () => {
    const { fetch, api } = client(envelope(200, recommendNow(P1)))
    await api.recommend(P1)
    expect(fetch.mock.calls[0][0]).toBe(AREAS)
  })

  it('is real data, not a sample', () => {
    expect(createHttpClient().isSample).toBe(false)
  })
})

describe('area explanations', () => {
  const rec = recommendNow(P1)
  if (!rec.success) throw new Error('페르소나 추천 실패')
  const areas = rec.data.areas.filter((area) => area.rent.fallback === 'dong')
  const [first, second] = areas
  const broaderSamples = [
    { ...second, rent: { ...second.rent, fallback: 'gu' as const } },
    { ...areas[2], rent: { ...areas[2].rent, fallback: 'seoul' as const } },
  ]
  const signal = new AbortController().signal

  it('sends only the six calculated facts and keeps only requested, unique generated sentences', async () => {
    const fetch = vi.fn<(url: string, init: RequestInit) => Promise<Response>>(envelope(200, {
      success: true, error: null, meta: null, data: { items: [
        { id: second.adm_cd10, text: '다른 템플릿', source: 'template' },
        { id: first.adm_cd10, text: '검증된 문장', source: 'llm' },
        { id: 'unknown', text: '다른 동', source: 'llm' },
        { id: areas[2].adm_cd10, text: '문장 A', source: 'llm' },
        { id: areas[2].adm_cd10, text: '문장 B', source: 'llm' },
      ] },
    }))
    const api = createHttpClient({ explanationsEnabled: true, baseUrl: 'https://api.test', fetch })
    expect(await api.explainAreas!(areas, signal)).toEqual(new Map([[first.adm_cd10, '검증된 문장']]))
    const [url, init] = fetch.mock.calls[0]
    expect(url).toBe('https://api.test/v1/explanations')
    expect(init).toMatchObject({ method: 'POST', credentials: 'omit' })
    expect(JSON.parse(init.body as string)).toEqual({ items: areas.map((a) => ({
      id: a.adm_cd10,
      facts: { adm_cd10: a.adm_cd10, station_id: a.nearest_station.id, median_rent: a.rent.median_rent,
        commute_min: a.commute.minutes, walk_min: a.nearest_station.walk_min, budget_fit_share: a.rent.budget_fit_share },
    })) })
  })

  it('does not request explanations for an empty recommendation', async () => {
    const fetch = vi.fn()
    const api = createHttpClient({ explanationsEnabled: true, fetch })
    expect(await api.explainAreas!([], signal)).toEqual(new Map())
    expect(fetch).not.toHaveBeenCalled()
  })

  it('requests only dong statistics and keeps the original reasons for gu and Seoul samples', async () => {
    const mixed = [broaderSamples[0], first, broaderSamples[1]]
    const fetch = vi.fn<(url: string, init: RequestInit) => Promise<Response>>(envelope(200, {
      success: true, error: null, meta: null, data: {
        items: mixed.map((area) => ({ id: area.adm_cd10, text: '생성된 문장', source: 'llm' })),
      },
    }))
    const api = createHttpClient({ explanationsEnabled: true, fetch })
    expect(await api.explainAreas!(mixed, signal)).toEqual(new Map([[first.adm_cd10, '생성된 문장']]))
    const [, init] = fetch.mock.calls[0]
    expect(JSON.parse(init.body as string).items).toEqual([expect.objectContaining({ id: first.adm_cd10 })])
  })

  it('skips the explanations request when all rent samples cover a gu or Seoul', async () => {
    const fetch = vi.fn()
    const api = createHttpClient({ explanationsEnabled: true, fetch })
    expect(await api.explainAreas!(broaderSamples, signal)).toEqual(new Map())
    expect(fetch).not.toHaveBeenCalled()
  })

  it('keeps distance and unknown-score notes while allowing measured zero scores', async () => {
    const known = { ...first, breakdown: { ...first.breakdown, station: 0, amenity: 0 } }
    const withNotes = [
      { ...second, breakdown: { ...second.breakdown, station: null } },
      { ...areas[2], breakdown: { ...areas[2].breakdown, amenity: null } },
      { ...areas[3], nearest_station: { ...areas[3].nearest_station, far_from_station: true } },
    ]
    const fetch = vi.fn<(url: string, init: RequestInit) => Promise<Response>>(envelope(200, {
      success: true, error: null, meta: null, data: {
        items: [known, ...withNotes].map((area) => ({ id: area.adm_cd10, text: '생성된 문장', source: 'llm' })),
      },
    }))
    const api = createHttpClient({ explanationsEnabled: true, fetch })
    expect(await api.explainAreas!(withNotes, signal)).toEqual(new Map())
    expect(fetch).not.toHaveBeenCalled()
    expect(await api.explainAreas!([...withNotes, known], signal)).toEqual(new Map([[known.adm_cd10, '생성된 문장']]))
    expect(JSON.parse(fetch.mock.calls[0][1].body as string).items).toEqual([expect.objectContaining({ id: known.adm_cd10 })])
  })

  it.each([429, 503])('keeps all templates without retrying HTTP %s', async (status) => {
    const fetch = vi.fn(envelope(status, { message: 'unavailable' }))
    const api = createHttpClient({ explanationsEnabled: true, fetch })
    expect(await api.explainAreas!(areas, signal)).toEqual(new Map())
    expect(fetch).toHaveBeenCalledTimes(1)
  })
})

describe('createHttpClient — results', () => {
  it('returns the areas and meta of a 200 envelope', async () => {
    const body = recommendNow(P1)
    if (!body.success) throw new Error('목업이 실패했다')
    const { api } = client(envelope(200, body))
    expect(await api.recommend(P1)).toEqual({ ok: true, areas: body.data.areas, meta: body.meta })
  })

  it('returns an empty list with the empty reason as a success', async () => {
    const body = recommendNow({ ...P1, budget: { max_deposit: 0, max_rent: 10 }, max_commute_min: 10 })
    const { api } = client(envelope(200, body))
    expect(await api.recommend(P1)).toMatchObject({ ok: true, areas: [], meta: { empty_reason: 'NO_AREA_IN_BOTH' } })
  })

  it('turns a 422 envelope into a validation error that keeps the field paths', async () => {
    const { api } = client(envelope(422, errorEnvelope('VALIDATION_ERROR', '입력값을 확인해 주세요.', ['budget.max_rent', 'max_commute_min'])))
    expect(await api.recommend(P1)).toEqual({
      ok: false,
      error: { kind: 'validation', code: 'VALIDATION_ERROR', status: 422, message: '입력값을 확인해 주세요.', fields: ['budget.max_rent', 'max_commute_min'] },
    })
  })

  it.each([
    [500, 'INTERNAL_ERROR'],
    [503, 'DB_UNAVAILABLE'],
    [503, 'RENT_DATA_UNAVAILABLE'],
    [413, 'HTTP_ERROR'],
  ])('turns a %i %s envelope into a server error with the API message', async (status, code) => {
    const { api } = client(envelope(status, errorEnvelope(code, '잠시 후 다시 시도해 주세요.'), status === 503 ? { 'Retry-After': '30' } : {}))
    expect(await api.recommend(P1)).toEqual({
      ok: false,
      error: { kind: 'server', code, status, message: '잠시 후 다시 시도해 주세요.', fields: [] },
    })
  })

  it.each([
    ['API Gateway 404 without an envelope', 404, '{"message":"Not Found"}'],
    ['a 429 throttle', 429, '{"message":"Too Many Requests"}'],
    ['an HTML 502 from a proxy', 502, '<html>Bad Gateway</html>'],
    ['an empty 500 (dev proxy with the backend down)', 500, ''],
    ['a 200 that is not an envelope', 200, '{"areas":[]}'],
    ['an envelope with an unknown error code', 500, JSON.stringify(errorEnvelope('NOPE', 'x'))],
    ['a success envelope whose meta has no candidate count', 200, '{"success":true,"data":{"areas":[]},"error":null,"meta":{}}'],
    ['a success envelope with a non-object area', 200, '{"success":true,"data":{"areas":[1]},"error":null,"meta":{"candidates":1}}'],
    ['a success envelope on a 5xx status', 502, JSON.stringify(recommendNow(P1))],
  ])('treats %s as a server error that does not echo the body', async (_, status, text) => {
    const { api } = client(() => Promise.resolve(new Response(text, { status })))
    const res = await api.recommend(P1)
    expect(res).toMatchObject({ ok: false, error: { kind: 'server', code: 'BAD_RESPONSE', status, fields: [] } })
    if (res.ok) throw new Error('expected an error')
    expect(res.error.message).not.toContain(text || '∅')
    expect(res.error.message).toMatch(/[가-힣]/)
  })

  it('says the API is busy on a 429 throttle', async () => {
    const { api } = client(() => Promise.resolve(new Response('{"message":"Too Many Requests"}', { status: 429 })))
    expect(await api.recommend(P1)).toMatchObject({ ok: false, error: { message: expect.stringContaining('요청이 많아') } })
  })

  it('reports a bug while reading the envelope as a bad response, not as a lost connection', async () => {
    vi.mocked(envelopeModule.fromEnvelope).mockImplementationOnce(() => {
      throw new TypeError('Cannot read properties of undefined')
    })
    const { api } = client(envelope200)
    expect(await api.recommend(P1)).toEqual({
      ok: false,
      error: { kind: 'server', code: 'BAD_RESPONSE', status: 200, message: envelopeModule.CLIENT_MESSAGES.badResponse, fields: [] },
    })
  })

  it('turns a rejected fetch (offline, DNS, CORS) into a network error', async () => {
    const { api } = client(() => Promise.reject(new TypeError('Failed to fetch')))
    expect(await api.recommend(P1)).toEqual({
      ok: false,
      error: { kind: 'network', code: 'NETWORK_ERROR', status: null, message: expect.stringMatching(/연결/), fields: [] },
    })
  })
})

// 신호를 따르는 fetch: 끝나지 않다가 신호가 오면 AbortError로 거부한다(브라우저 fetch와 같다).
function hangingFetch(url: string, init: RequestInit): Promise<Response> {
  void url
  return new Promise((_, reject) => {
    init.signal?.addEventListener('abort', () => reject(init.signal!.reason ?? new DOMException('aborted', 'AbortError')))
  })
}

describe('createHttpClient — timeout and cancel', () => {
  it('gives up after REQUEST_TIMEOUT_MS and returns a timeout error', async () => {
    vi.useFakeTimers()
    const { fetch, api } = client(hangingFetch)
    const pending = api.recommend(P1)
    await vi.advanceTimersByTimeAsync(REQUEST_TIMEOUT_MS - 1)
    expect((fetch.mock.calls[0][1].signal as AbortSignal).aborted).toBe(false)
    await vi.advanceTimersByTimeAsync(1)
    expect(await pending).toEqual({
      ok: false,
      error: { kind: 'timeout', code: 'TIMEOUT', status: null, message: expect.stringMatching(/응답이 늦/), fields: [] },
    })
  })

  it('also times out while reading a slow body', async () => {
    vi.useFakeTimers()
    const stalled = new ReadableStream({ start: () => {} })
    const { api } = client((_, init) => {
      const res = new Response(stalled, { status: 200, headers: { 'content-type': 'application/json' } })
      // 본문 읽기는 신호를 따르지 않는 환경도 있다. 그래도 시간 제한이 걸리는지 본다.
      void init
      return Promise.resolve(res)
    })
    const pending = api.recommend(P1)
    await vi.advanceTimersByTimeAsync(REQUEST_TIMEOUT_MS)
    expect(await pending).toMatchObject({ ok: false, error: { kind: 'timeout' } })
  })

  it('stays a timeout when fetch answers after the deadline', async () => {
    vi.useFakeTimers()
    let answer!: (res: Response) => void
    const { api } = client(() => new Promise((resolve) => (answer = resolve)))
    const pending = api.recommend(P1)
    await vi.advanceTimersByTimeAsync(REQUEST_TIMEOUT_MS)
    answer(Response.json(recommendNow(P1)))
    expect(await pending).toMatchObject({ ok: false, error: { kind: 'timeout' } })
  })

  it('rejects with AbortError when the caller cancels while the body is being read', async () => {
    const stalled = new ReadableStream({ start: () => {} })
    const { api } = client(() => Promise.resolve(new Response(stalled, { status: 200 })))
    const controller = new AbortController()
    const pending = api.recommend(P1, controller.signal)
    await new Promise((r) => setTimeout(r, 0))
    controller.abort()
    await expect(pending).rejects.toMatchObject({ name: 'AbortError' })
  })

  it('honours a custom timeout', async () => {
    vi.useFakeTimers()
    const api = createHttpClient({ fetch: hangingFetch, timeoutMs: 50 })
    const pending = api.recommend(P1)
    await vi.advanceTimersByTimeAsync(50)
    expect(await pending).toMatchObject({ ok: false, error: { kind: 'timeout' } })
  })

  it('rejects with AbortError when the caller cancels, and is not reported as a timeout', async () => {
    const { api } = client(hangingFetch)
    const controller = new AbortController()
    const pending = api.recommend(P1, controller.signal)
    controller.abort()
    await expect(pending).rejects.toMatchObject({ name: 'AbortError' })
  })

  it('rejects at once when the signal is already aborted, without calling fetch', async () => {
    const { fetch, api } = client(hangingFetch)
    await expect(api.recommend(P1, AbortSignal.abort())).rejects.toMatchObject({ name: 'AbortError' })
    expect(fetch).not.toHaveBeenCalled()
  })

  it('clears its timer after an answer so nothing fires later', async () => {
    vi.useFakeTimers()
    const { api } = client(envelope(200, recommendNow(P1)))
    await api.recommend(P1)
    expect(vi.getTimerCount()).toBe(0)
  })
})

describe('createHttpClient — countCandidates', () => {
  it('asks for one area only and returns meta.candidates', async () => {
    const body = recommendNow(P1) as Extract<AreaResponse, { success: true }>
    const { fetch, api } = client(envelope(200, body))
    expect(await api.countCandidates(P1)).toBe(body.meta.candidates)
    const sent = JSON.parse(fetch.mock.calls[0][1].body as string) as AreaRequest
    expect(sent).toEqual({ ...P1, limit: 1 })
  })

  it('rejects instead of returning 0 when the API fails', async () => {
    const { api } = client(envelope(422, VALIDATION_ERROR_FIXTURE))
    await expect(api.countCandidates(P1)).rejects.toThrow(VALIDATION_ERROR_FIXTURE.error.message)
    const offline = client(() => Promise.reject(new TypeError('Failed to fetch')))
    await expect(offline.api.countCandidates(P1)).rejects.toThrow()
  })

  it('passes the caller signal through', async () => {
    const { api } = client(hangingFetch)
    await expect(api.countCandidates(P1, AbortSignal.abort())).rejects.toMatchObject({ name: 'AbortError' })
  })
})

// S6b 건물 추천. 지역과 같은 봉투·시간 제한·취소 규칙을 쓰고, 성공 봉투는 건물 응답의 모양으로 따로 본다.
const B1 = toBuildingRequest(P1, ['1162059500', '1162057500'], 2010)
// 정상 목업 응답에서 첫 동(또는 그 첫 건물)만 바꾼 본문.
function withDong(change: (dong: Record<string, unknown>) => Record<string, unknown>): string {
  const body = recommendBuildingsNow({ ...B1, budget: { max_deposit: 50_000, max_rent: 500 }, max_commute_min: 90 })
  if (!body.success) throw new Error('목업이 실패했다')
  const [first, ...rest] = body.data.dongs
  return JSON.stringify({ ...body, data: { dongs: [change(first as unknown as Record<string, unknown>), ...rest] } })
}
const withBuilding = (change: (b: Record<string, unknown>) => Record<string, unknown>) =>
  withDong((d) => {
    const [first, ...rest] = d.buildings as Record<string, unknown>[]
    return { ...d, buildings: [change(first), ...rest] }
  })

describe('createHttpClient — buildings', () => {
  const BUILDINGS = '/v1/recommendations/buildings'

  it('POSTs the building request to /v1/recommendations/buildings and returns dongs and meta', async () => {
    const body = recommendBuildingsNow(B1)
    if (!body.success) throw new Error('목업이 실패했다')
    const { fetch, api } = client(envelope(200, body), 'https://api.example.test')
    expect(await api.recommendBuildings(B1)).toEqual({ ok: true, dongs: body.data.dongs, meta: body.meta })
    const [url, init] = fetch.mock.calls[0]
    expect(url).toBe(`https://api.example.test${BUILDINGS}`)
    expect(init.method).toBe('POST')
    expect(init.credentials).toBe('omit')
    expect(JSON.parse(init.body as string)).toEqual(B1)
  })

  it('keeps the field paths of a 422 (adm_cd10s position, min_build_year)', async () => {
    const { api } = client(envelope(422, errorEnvelope('VALIDATION_ERROR', '입력값을 확인해 주세요.', ['adm_cd10s.1', 'min_build_year'])))
    expect(await api.recommendBuildings(B1)).toMatchObject({
      ok: false,
      error: { kind: 'validation', status: 422, fields: ['adm_cd10s.1', 'min_build_year'] },
    })
  })

  it('says the API is busy on a 429 throttle', async () => {
    const { api } = client(() => Promise.resolve(new Response('{"message":"Too Many Requests"}', { status: 429 })))
    expect(await api.recommendBuildings(B1)).toMatchObject({ ok: false, error: { kind: 'server', status: 429, message: expect.stringContaining('요청이 많아') } })
  })

  it.each([
    ['an area envelope', JSON.stringify(recommendNow(P1))],
    ['a success envelope without dongs', '{"success":true,"data":{},"error":null,"meta":{"candidates":0,"min_candidates":5,"sources":{}}}'],
    ['a dong without buildings', '{"success":true,"data":{"dongs":[{"adm_cd10":"1162059500","funnel":{}}]},"error":null,"meta":{"candidates":0,"min_candidates":5,"sources":{}}}'],
    ['a building without an id', '{"success":true,"data":{"dongs":[{"adm_cd10":"1162059500","funnel":{},"buildings":[{"rank":1}]}]},"error":null,"meta":{"candidates":0,"min_candidates":5,"sources":{}}}'],
    // 화면이 읽는 안쪽 칸이 빠지거나 모양이 틀리면 그리다 멈추지 않고 읽지 못한 응답으로 본다(리뷰 TS MEDIUM 1).
    ...(['recent', 'station', 'commute', 'amenity', 'expected', 'reason', 'name'] as const).map((field) => [`a building without ${field}`, withBuilding((b) => ({ ...b, [field]: undefined }))] as [string, string]),
    ['a building whose stored location is not a number pair', withBuilding((b) => ({ ...b, location: { lat: '37.5', lng: 127 } }))],
    ['a building whose expected steps are not a list', withBuilding((b) => ({ ...b, expected: { source: 'model', steps: {} } }))],
    ['a building whose expected.shown is malformed', withBuilding((b) => ({ ...b, expected: { ...(b.expected as object), shown: { deposit: 1000 } } }))],
    ['a building without expected.shown', withBuilding((b) => ({ ...b, expected: { ...(b.expected as object), shown: undefined } }))],
    ['a dong whose funnel is missing a step', withDong((d) => ({ ...d, funnel: { buildings: 1 } }))],
    // 계약 밖 부족 사유·동 시세 모양은 그리다 멈추게 하므로 받지 않는다(santa 리뷰).
    ['a dong with an unknown shortage reason', withDong((d) => ({ ...d, shortage_reason: 'FEW_SOMETHING' }))],
    ['a dong whose rent has no sample count', withDong((d) => ({ ...d, rent: { median_rent: 50, median_deposit: 1000, fallback: 'dong' } }))],
    ['a dong without a candidate count', withDong((d) => ({ ...d, candidates: undefined }))],
    // basis를 모르면 '동 기준' 꼬리표가 소리 없이 빠지므로 받지 않는다(santa 2라운드).
    ...(['station', 'commute', 'amenity'] as const).map(
      (part) => [`a building whose ${part} basis is unknown`, withBuilding((b) => ({ ...b, [part]: { ...(b[part] as object), basis: 'centroid' } }))] as [string, string],
    ),
  ])('treats %s on the building path as a bad response', async (_, text) => {
    const { api } = client(() => Promise.resolve(new Response(text, { status: 200 })))
    expect(await api.recommendBuildings(B1)).toMatchObject({ ok: false, error: { kind: 'server', code: 'BAD_RESPONSE', status: 200 } })
  })

  it('times out and honours the caller signal like the area request', async () => {
    vi.useFakeTimers()
    const { api } = client(hangingFetch)
    const pending = api.recommendBuildings(B1)
    await vi.advanceTimersByTimeAsync(REQUEST_TIMEOUT_MS)
    expect(await pending).toMatchObject({ ok: false, error: { kind: 'timeout' } })
    const controller = new AbortController()
    const cancelled = api.recommendBuildings(B1, controller.signal)
    controller.abort()
    await expect(cancelled).rejects.toMatchObject({ name: 'AbortError' })
  })
})
