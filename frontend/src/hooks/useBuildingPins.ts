import { useEffect, useRef, useState } from 'react'
import { SEOUL_BBOX } from '../api/mockClient'
import type { Building, LatLng } from '../api/types'
import type { BuildingPin } from '../lib/buildings'
import { kakaoJsKey, loadKakao, type KakaoSdk } from '../lib/kakao'

type Geocoder = InstanceType<KakaoSdk['maps']['services']['Geocoder']>

// 서울 밖으로 찍힌 결과(동명 지번 등)는 핀으로 쓰지 않는다.
const inSeoul = ({ lat, lng }: LatLng) => lat >= SEOUL_BBOX[0] && lat <= SEOUL_BBOX[1] && lng >= SEOUL_BBOX[2] && lng <= SEOUL_BBOX[3]

function geocode(sdk: KakaoSdk, geocoder: Geocoder, address: string): Promise<LatLng | null> {
  return new Promise((resolve) =>
    geocoder.addressSearch(address, (result, status) => {
      const first = status === sdk.maps.services.Status.OK ? result[0] : undefined
      const at = first ? { lat: Number(first.y), lng: Number(first.x) } : null
      resolve(at && Number.isFinite(at.lat) && Number.isFinite(at.lng) && inSeoul(at) ? at : null)
    }),
  )
}

// 동 상세 건물의 지도 핀(S6b 요구 5).
// 저장 좌표(location, D1: OA-15818 아파트)가 있으면 그 자리, 없으면 지번 주소(우리 데이터)를 브라우저에서 카카오 Geocoder로 찾는다.
// 지오코딩 결과는 이 훅의 메모리에만 있다. 저장소·URL·로그·요청 본문 어디에도 넣지 않는다(데이터 규칙 1, privacy.test.tsx).
// 키가 없거나 SDK·지오코딩이 실패하면 핀 없이 목록에만 둔다(missing).
export function useBuildingPins(buildings: readonly Building[] | null) {
  const key = kakaoJsKey()
  // 건물 id → 찾은 자리(null = 찾지 못함). 같은 건물은 다시 묻지 않는다.
  const cache = useRef(new Map<string, LatLng | null>())
  const [found, setFound] = useState<ReadonlyMap<string, LatLng | null>>(() => new Map())
  const todo = (buildings ?? []).filter((b) => !b.location).map((b) => [b.building_id, b.address] as const)
  const todoKey = JSON.stringify(todo)

  useEffect(() => {
    const items = (JSON.parse(todoKey) as [string, string][]).filter(([id]) => !cache.current.has(id))
    if (!key || !items.length) return
    let stopped = false
    const publish = () => !stopped && setFound(new Map(cache.current))
    const giveUp = () => {
      for (const [id] of items) if (!cache.current.has(id)) cache.current.set(id, null)
      publish()
    }
    loadKakao(key)
      .then(async (sdk) => {
        const geocoder = new sdk.maps.services.Geocoder()
        // 한 번에 하나씩 묻는다(카카오 호출 한도). 상세를 닫거나 동을 바꾸면 남은 주소는 묻지 않는다.
        for (const [id, address] of items) {
          if (stopped) return
          const at = await geocode(sdk, geocoder, address)
          if (stopped) return
          cache.current.set(id, at)
          publish()
        }
      })
      .catch(() => !stopped && giveUp())
    return () => {
      stopped = true
    }
  }, [key, todoKey])

  const all = buildings ?? []
  const pins: BuildingPin[] = all.flatMap((b) => {
    const at = b.location ?? found.get(b.building_id)
    return at ? [{ id: b.building_id, rank: b.rank, label: `${b.rank}위 ${b.name}`, lat: at.lat, lng: at.lng }] : []
  })
  const missing = new Set(all.filter((b) => !b.location && (!key || found.get(b.building_id) === null)).map((b) => b.building_id))
  return { pins, missing }
}
