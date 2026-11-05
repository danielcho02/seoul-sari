import { useEffect, useRef, useState } from 'react'
import type { Building, LatLng } from '../api/types'
import type { BuildingPin } from '../lib/buildings'
import { kakaoJsKey, loadKakao, type KakaoSdk } from '../lib/kakao'
import { inSeoul } from '../lib/seoul'

type Geocoder = InstanceType<KakaoSdk['maps']['services']['Geocoder']>

// 지오코더가 이 시간 안에 답하지 않으면 그 주소는 일시 실패로 보고 다음 주소로 넘어간다.
export const GEOCODE_TIMEOUT_MS = 5_000

// 찾음(자리) · 없음(null, ZERO_RESULT·서울 밖·숫자 아님: 다시 묻지 않는다) · 'error'(일시 실패·응답 없음: 다음에 다시 묻는다).
type Answer = LatLng | null | 'error'

const usable = (at: LatLng) => Number.isFinite(at.lat) && Number.isFinite(at.lng) && inSeoul(at)

function geocode(sdk: KakaoSdk, geocoder: Geocoder, address: string): Promise<Answer> {
  return new Promise((resolve) => {
    const timer = setTimeout(() => resolve('error'), GEOCODE_TIMEOUT_MS)
    // SDK가 던지거나 답을 읽지 못해도 그 주소의 일시 실패로 끝낸다: 다음 질문이 이 답을 기다린다(늘 끝나야 한다).
    const fail = () => {
      clearTimeout(timer)
      resolve('error')
    }
    try {
      geocoder.addressSearch(address, (result, status) => {
        try {
          clearTimeout(timer)
          const { Status } = sdk.maps.services
          if (status === Status.ERROR) return resolve('error')
          const first = status === Status.OK ? result[0] : undefined
          const at = first ? { lat: Number(first.y), lng: Number(first.x) } : null
          resolve(at && usable(at) ? at : null)
        } catch {
          fail()
        }
      })
    } catch {
      fail()
    }
  })
}

// 동 상세 건물의 지도 핀(S6b 요구 5).
// 저장 좌표(location, D1: OA-15818 아파트)가 있으면 그 자리, 없으면 지번 주소(우리 데이터)를 브라우저에서 카카오 Geocoder로 찾는다.
// 지오코딩 결과는 이 훅의 메모리에만 있다. 저장소·URL·로그·요청 본문 어디에도 넣지 않는다(데이터 규칙 1, privacy.test.tsx).
// 키가 없거나 SDK·지오코딩이 실패하면 핀 없이 목록에만 둔다(missing).
export function useBuildingPins(buildings: readonly Building[] | null) {
  const key = kakaoJsKey()
  // 건물 id → 찾은 자리(null = 없음). 같은 건물은 다시 묻지 않는다. 일시 실패(failed)는 기억하지 않아 다음에 다시 묻는다.
  const cache = useRef(new Map<string, LatLng | null>())
  const [found, setFound] = useState<ReadonlyMap<string, LatLng | null>>(() => new Map())
  const [failed, setFailed] = useState<ReadonlySet<string>>(() => new Set())
  // 마지막으로 던진 질문. geocode는 거절하지 않고 늦어도 GEOCODE_TIMEOUT_MS 안에 끝나므로 기다려도 막히지 않는다.
  const inflight = useRef<Promise<unknown>>(Promise.resolve())
  const todo = (buildings ?? []).filter((b) => !b.location).map((b) => [b.building_id, b.address] as const)
  const todoKey = JSON.stringify(todo)

  useEffect(() => {
    const items = (JSON.parse(todoKey) as [string, string][]).filter(([id]) => !cache.current.has(id))
    if (!key || !items.length) return
    let stopped = false
    const mark = (id: string, isFailed: boolean) =>
      setFailed((s) => (s.has(id) === isFailed ? s : isFailed ? new Set([...s, id]) : new Set([...s].filter((x) => x !== id))))
    // SDK를 못 불러오면 이번에는 모두 핀 없이 둔다(일시 실패라 다음에 다시 시도한다).
    const giveUp = () => items.forEach(([id]) => mark(id, true))
    loadKakao(key)
      .then(async (sdk) => {
        const geocoder = new sdk.maps.services.Geocoder()
        // 한 번에 하나씩 묻는다(카카오 호출 한도). 상세를 닫거나 동을 바꾸면 남은 주소는 묻지 않는다.
        for (const [id, address] of items) {
          // 동을 바꿔도 앞 실행의 질문이 끝난 뒤에 묻는다(한 번에 하나).
          await inflight.current
          if (stopped) return
          // 앞 실행이 이미 찾았다.
          if (cache.current.has(id)) continue
          const asking = geocode(sdk, geocoder, address)
          inflight.current = asking
          const at = await asking
          // 동을 바꾼 사이에 온 답도 맞는 답이라 기억하고 화면 상태에 올린다(돌아오면 다시 묻지 않는다).
          if (at !== 'error') {
            cache.current.set(id, at)
            setFound(new Map(cache.current))
          }
          if (stopped) return
          mark(id, at === 'error')
        }
      })
      .catch(() => !stopped && giveUp())
    return () => {
      stopped = true
    }
  }, [key, todoKey])

  return placePins(buildings ?? [], found, failed, !!key)
}

// 저장 좌표(서울 안 숫자 쌍일 때만) 또는 찾은 자리로 핀을 만들고, 핀 없이 목록에만 둘 건물을 고른다.
function placePins(all: readonly Building[], found: ReadonlyMap<string, LatLng | null>, failed: ReadonlySet<string>, hasKey: boolean) {
  const placeOf = (b: Building) => (b.location ? (usable(b.location) ? b.location : null) : found.get(b.building_id))
  const pins: BuildingPin[] = all.flatMap((b) => {
    const at = placeOf(b)
    return at ? [{ id: b.building_id, rank: b.rank, label: `${b.rank}위 ${b.name}`, lat: at.lat, lng: at.lng }] : []
  })
  const isMissing = (b: Building) =>
    b.location ? placeOf(b) === null : !hasKey || found.get(b.building_id) === null || (failed.has(b.building_id) && !found.has(b.building_id))
  return { pins, missing: new Set(all.filter(isMissing).map((b) => b.building_id)) }
}
