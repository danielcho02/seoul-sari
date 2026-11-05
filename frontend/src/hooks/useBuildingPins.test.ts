import { act, renderHook, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { recommendBuildingsNow } from '../api/mockClient'
import type { Building } from '../api/types'
import { INITIAL_FORM, PRESET_DESTINATIONS, toBuildingRequest, toRequest } from '../lib/form'
import { GEOCODE_TIMEOUT_MS, useBuildingPins } from './useBuildingPins'

// S6b 요구 5: 저장 좌표가 있으면 그 자리, 없으면 브라우저에서 카카오 Geocoder로 주소를 찾아 표시만 한다.
const kakao = vi.hoisted(() => ({ key: '', load: vi.fn() }))
vi.mock('../lib/kakao', () => ({ kakaoJsKey: () => kakao.key, loadKakao: kakao.load }))

type Answer = { x: string; y: string }[] | 'ZERO_RESULT' | 'ERROR'
function fakeSdk(answer: (address: string) => Answer) {
  const addressSearch = vi.fn((address: string, cb: (r: unknown[], s: string) => void) => {
    const a = answer(address)
    queueMicrotask(() => (typeof a === 'string' ? cb([], a) : cb(a, 'OK')))
  })
  const sdk = {
    maps: {
      services: {
        Geocoder: function Geocoder() {
          return { addressSearch }
        },
        Status: { OK: 'OK', ZERO_RESULT: 'ZERO_RESULT', ERROR: 'ERROR' },
      },
    },
  }
  return { sdk, addressSearch }
}

const AREA = { ...toRequest({ ...INITIAL_FORM, destination: PRESET_DESTINATIONS[0] }), budget: { max_deposit: 50_000, max_rent: 500 }, max_commute_min: 90 }
function buildingsOf(): Building[] {
  const res = recommendBuildingsNow(toBuildingRequest(AREA, ['1162059500'], null))
  if (!res.success) throw new Error('목업이 실패했다')
  return res.data.dongs[0].buildings
}
const BUILDINGS = buildingsOf()
const located = BUILDINGS.filter((b) => b.location)
const unlocated = BUILDINGS.filter((b) => !b.location)

afterEach(() => {
  kakao.key = ''
  kakao.load.mockReset()
})

describe('useBuildingPins', () => {
  it('pins stored coordinates at once and never geocodes them', async () => {
    const { result } = renderHook(() => useBuildingPins(located))
    expect(result.current.pins.map((p) => [p.id, p.lat, p.lng])).toEqual(located.map((b) => [b.building_id, b.location!.lat, b.location!.lng]))
    expect(result.current.pins[0].label).toMatch(new RegExp(`^${located[0].rank}위 ${located[0].name}`))
    expect(kakao.load).not.toHaveBeenCalled()
  })

  it('without a Kakao key, leaves address-only buildings without a pin (list only)', () => {
    const { result } = renderHook(() => useBuildingPins(BUILDINGS))
    expect(result.current.pins).toHaveLength(located.length)
    expect([...result.current.missing].sort()).toEqual(unlocated.map((b) => b.building_id).sort())
    expect(kakao.load).not.toHaveBeenCalled()
  })

  it('geocodes the address of buildings without coordinates in the browser and pins the result', async () => {
    kakao.key = 'js-key'
    const { sdk, addressSearch } = fakeSdk(() => [{ x: '126.95', y: '37.48' }])
    kakao.load.mockResolvedValue(sdk)
    const { result } = renderHook(() => useBuildingPins(BUILDINGS))
    await waitFor(() => expect(result.current.pins).toHaveLength(BUILDINGS.length))
    expect(addressSearch.mock.calls.map(([a]) => a).sort()).toEqual(unlocated.map((b) => b.address).sort())
    const geocoded = result.current.pins.find((p) => p.id === unlocated[0].building_id)!
    expect([geocoded.lat, geocoded.lng]).toEqual([37.48, 126.95])
    expect(result.current.missing.size).toBe(0)
  })

  it('drops the pin but keeps the building when geocoding fails or returns junk', async () => {
    kakao.key = 'js-key'
    const answers: Answer[] = ['ZERO_RESULT', 'ERROR', [{ x: 'abc', y: '37.4' }], [{ x: '126.9', y: '37.5' }]]
    const { sdk } = fakeSdk(() => answers.shift() ?? 'ZERO_RESULT')
    kakao.load.mockResolvedValue(sdk)
    const { result } = renderHook(() => useBuildingPins(BUILDINGS))
    await waitFor(() => expect(result.current.missing.size + result.current.pins.length).toBe(BUILDINGS.length))
    expect(result.current.pins).toHaveLength(located.length + 1)
    expect(result.current.missing.size).toBe(unlocated.length - 1)
  })

  it('retries an address after a transient geocoder ERROR, but not after ZERO_RESULT', async () => {
    kakao.key = 'js-key'
    const first = unlocated[0]
    const second = unlocated[1]
    const answers = new Map<string, Answer[]>([
      [first.address, ['ERROR', [{ x: '126.95', y: '37.48' }]]],
      [second.address, ['ZERO_RESULT', [{ x: '126.95', y: '37.48' }]]],
    ])
    const { sdk, addressSearch } = fakeSdk((a) => answers.get(a)?.shift() ?? 'ZERO_RESULT')
    kakao.load.mockResolvedValue(sdk)
    const { result, rerender } = renderHook((props: { list: Building[] }) => useBuildingPins(props.list), { initialProps: { list: [first, second] } })
    await waitFor(() => expect(result.current.missing).toEqual(new Set([first.building_id, second.building_id])))
    // 다른 동을 열었다가 돌아오면 일시 오류였던 주소만 다시 묻는다.
    rerender({ list: [] })
    rerender({ list: [first, second] })
    await waitFor(() => expect(result.current.pins.map((p) => p.id)).toEqual([first.building_id]))
    expect(addressSearch.mock.calls.filter(([a]) => a === second.address)).toHaveLength(1)
    expect(addressSearch.mock.calls.filter(([a]) => a === first.address)).toHaveLength(2)
  })

  it('keeps a geocode that lands after the dong switched and does not ask again (리뷰 React MEDIUM 5)', async () => {
    kakao.key = 'js-key'
    let reply!: () => void
    const addressSearch = vi.fn((_a: string, cb: (r: unknown[], s: string) => void) => {
      reply = () => cb([{ x: '126.95', y: '37.48' }], 'OK')
    })
    kakao.load.mockResolvedValue({ maps: { services: { Geocoder: function Geocoder() { return { addressSearch } }, Status: { OK: 'OK', ZERO_RESULT: 'ZERO_RESULT', ERROR: 'ERROR' } } } })
    const b = unlocated[0]
    const { result, rerender } = renderHook((props: { list: Building[] }) => useBuildingPins(props.list), { initialProps: { list: [b] } })
    await waitFor(() => expect(addressSearch).toHaveBeenCalledTimes(1))
    rerender({ list: [] })
    await act(async () => reply())
    rerender({ list: [b] })
    expect(result.current.pins.map((p) => p.id)).toEqual([b.building_id])
    expect(addressSearch).toHaveBeenCalledTimes(1)
  })

  // 답을 손으로 보낸다. 동시에 몇 개를 묻고 있는지(peak)를 센다.
  function heldGeocoder() {
    const pending: (() => void)[] = []
    let open = 0
    let peak = 0
    const addressSearch = vi.fn((_a: string, cb: (r: unknown[], s: string) => void) => {
      peak = Math.max(peak, ++open)
      pending.push(() => {
        open--
        cb([{ x: '126.95', y: '37.48' }], 'OK')
      })
    })
    kakao.load.mockResolvedValue({ maps: { services: { Geocoder: function Geocoder() { return { addressSearch } }, Status: { OK: 'OK', ZERO_RESULT: 'ZERO_RESULT', ERROR: 'ERROR' } } } })
    // 걸린 질문에 모두 답하고 다음 질문이 걸릴 때까지 기다린다. 끝나면 멈춘다(최대 20번).
    const answerUntil = async (done: () => boolean) => {
      for (let i = 0; i < 20 && !done(); i++) await act(async () => {
        pending.splice(0).forEach((reply) => reply())
        await new Promise((r) => setTimeout(r, 0))
      })
    }
    return { addressSearch, answerUntil, peak: () => peak }
  }
  const askedPerAddress = (search: ReturnType<typeof vi.fn>, list: Building[]) => list.map((b) => search.mock.calls.filter(([a]) => a === b.address).length)

  it('does not ask the same address twice at once when the dong switches away and back mid-geocode', async () => {
    kakao.key = 'js-key'
    const { addressSearch, answerUntil, peak } = heldGeocoder()
    const a = unlocated.slice(0, 2)
    const { result, rerender } = renderHook((props: { list: Building[] }) => useBuildingPins(props.list), { initialProps: { list: a } })
    await waitFor(() => expect(addressSearch).toHaveBeenCalledTimes(1))
    rerender({ list: [] })
    rerender({ list: a })
    await answerUntil(() => result.current.pins.length === a.length)
    expect(result.current.pins).toHaveLength(a.length)
    expect(askedPerAddress(addressSearch, a)).toEqual([1, 1])
    expect(peak()).toBe(1)
  })

  it('asks one address at a time across dongs, also when the dong in between has addresses to find', async () => {
    kakao.key = 'js-key'
    const { addressSearch, answerUntil, peak } = heldGeocoder()
    const a = unlocated.slice(0, 2)
    const b = unlocated.slice(2, 4)
    expect(b).toHaveLength(2)
    const { result, rerender } = renderHook((props: { list: Building[] }) => useBuildingPins(props.list), { initialProps: { list: a } })
    await waitFor(() => expect(addressSearch).toHaveBeenCalledTimes(1))
    rerender({ list: b })
    await act(async () => new Promise((r) => setTimeout(r, 0)))
    rerender({ list: a })
    await answerUntil(() => result.current.pins.length === a.length)
    expect(result.current.pins).toHaveLength(a.length)
    expect(askedPerAddress(addressSearch, a)).toEqual([1, 1])
    expect(peak()).toBe(1)
  })

  it('keeps geocoding after addressSearch throws once (주소 하나의 일시 실패로 본다)', async () => {
    kakao.key = 'js-key'
    const [first] = unlocated
    let calls = 0
    const { sdk, addressSearch } = fakeSdk(() => {
      calls += 1
      if (calls === 1) throw new Error('SDK 내부 오류')
      return [{ x: '126.95', y: '37.48' }]
    })
    kakao.load.mockResolvedValue(sdk)
    const { result, rerender } = renderHook((props: { list: Building[] }) => useBuildingPins(props.list), { initialProps: { list: [first] } })
    await waitFor(() => expect(result.current.missing).toEqual(new Set([first.building_id])))
    // 다른 동을 열었다가 돌아오면 그 주소를 다시 묻는다.
    rerender({ list: [] })
    rerender({ list: [first] })
    await waitFor(() => expect(result.current.pins.map((p) => p.id)).toEqual([first.building_id]))
    expect(addressSearch).toHaveBeenCalledTimes(2)
  })

  it('moves on to the next address when a geocoder reply cannot be read', async () => {
    kakao.key = 'js-key'
    const [first, second] = unlocated
    // OK인데 결과 배열이 없는 답: 읽다가 예외가 난다.
    const addressSearch = vi.fn((address: string, cb: (r: unknown, s: string) => void) =>
      queueMicrotask(() => (address === first.address ? cb(undefined, 'OK') : cb([{ x: '126.95', y: '37.48' }], 'OK'))),
    )
    kakao.load.mockResolvedValue({ maps: { services: { Geocoder: function Geocoder() { return { addressSearch } }, Status: { OK: 'OK', ZERO_RESULT: 'ZERO_RESULT', ERROR: 'ERROR' } } } })
    const { result } = renderHook(() => useBuildingPins([first, second]))
    await waitFor(() => expect(result.current.pins.map((p) => p.id)).toEqual([second.building_id]))
    expect(result.current.missing).toEqual(new Set([first.building_id]))
  })

  it('gives up on an address whose geocoder callback never comes', async () => {
    vi.useFakeTimers()
    try {
      kakao.key = 'js-key'
      const addressSearch = vi.fn()
      kakao.load.mockResolvedValue({ maps: { services: { Geocoder: function Geocoder() { return { addressSearch } }, Status: { OK: 'OK', ZERO_RESULT: 'ZERO_RESULT', ERROR: 'ERROR' } } } })
      const { result } = renderHook(() => useBuildingPins([unlocated[0]]))
      // SDK 불러오기(마이크로태스크)가 끝나 지오코딩 타이머가 걸린 뒤에 시간을 보낸다.
      await act(async () => {
        await vi.advanceTimersByTimeAsync(0)
        await vi.advanceTimersByTimeAsync(GEOCODE_TIMEOUT_MS)
      })
      expect(addressSearch).toHaveBeenCalledTimes(1)
      expect(result.current.missing).toEqual(new Set([unlocated[0].building_id]))
    } finally {
      vi.useRealTimers()
    }
  })

  it('does not pin a stored location outside Seoul', () => {
    const odd = { ...located[0], location: { lat: 35.1, lng: 129.0 } }
    const { result } = renderHook(() => useBuildingPins([odd]))
    expect(result.current.pins).toHaveLength(0)
    expect(result.current.missing).toEqual(new Set([odd.building_id]))
  })

  it('treats an SDK that fails to load like no SDK', async () => {
    kakao.key = 'js-key'
    kakao.load.mockRejectedValue(new Error('load failed'))
    const { result } = renderHook(() => useBuildingPins(BUILDINGS))
    await waitFor(() => expect(result.current.missing.size).toBe(unlocated.length))
    expect(result.current.pins).toHaveLength(located.length)
  })

  it('stops geocoding when unmounted', async () => {
    kakao.key = 'js-key'
    const { sdk, addressSearch } = fakeSdk(() => [{ x: '126.95', y: '37.48' }])
    let release!: (v: unknown) => void
    kakao.load.mockReturnValue(new Promise((r) => (release = r)))
    const { unmount } = renderHook(() => useBuildingPins(BUILDINGS))
    unmount()
    release(sdk)
    await new Promise((r) => setTimeout(r, 0))
    expect(addressSearch).not.toHaveBeenCalled()
  })
})
