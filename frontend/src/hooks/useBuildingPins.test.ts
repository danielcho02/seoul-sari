import { renderHook, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { recommendBuildingsNow } from '../api/mockClient'
import type { Building } from '../api/types'
import { INITIAL_FORM, PRESET_DESTINATIONS, toBuildingRequest, toRequest } from '../lib/form'
import { useBuildingPins } from './useBuildingPins'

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
