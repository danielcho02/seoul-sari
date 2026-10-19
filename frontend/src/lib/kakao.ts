// 카카오 JS SDK는 키가 있을 때만, 필요한 화면에서 처음 쓸 때 불러온다. 테스트에서는 이 모듈을 가짜로 바꾼다.
// JS 키는 도메인이 등록된 공개 키다. REST 키는 envPrefix 밖이라 번들에 들어오지 않는다(check:bundle).

export interface KakaoLatLng {
  getLat(): number
  getLng(): number
}

export interface KakaoPolygonOptions {
  map?: unknown
  path: KakaoLatLng[] | KakaoLatLng[][]
  strokeWeight: number
  strokeColor: string
  strokeOpacity: number
  fillColor: string
  fillOpacity: number
}

export interface KakaoPolygon {
  setOptions(options: Partial<KakaoPolygonOptions>): void
}

export interface KakaoPlace {
  id: string
  place_name: string
  address_name: string
  road_address_name: string
  x: string
  y: string
}

export type KakaoSearchStatus = 'OK' | 'ZERO_RESULT' | 'ERROR'

export interface KakaoSdk {
  maps: {
    load(callback: () => void): void
    LatLng: new (lat: number, lng: number) => KakaoLatLng
    Map: new (container: HTMLElement, options: { center: KakaoLatLng; level: number }) => unknown
    Polygon: new (options: KakaoPolygonOptions) => KakaoPolygon
    event: { addListener(target: unknown, type: string, handler: () => void): void }
    services: {
      Places: new () => {
        keywordSearch(query: string, callback: (data: KakaoPlace[], status: KakaoSearchStatus) => void): void
      }
      Status: Record<KakaoSearchStatus, KakaoSearchStatus>
    }
  }
}

declare global {
  interface Window {
    kakao?: KakaoSdk
  }
}

export function kakaoJsKey(): string {
  return import.meta.env.KAKAO_JS_KEY ?? ''
}

// SDK가 응답하지 않으면 이 시간 뒤 실패로 보고 주요 역 선택·목록만으로 쓰게 한다.
export const KAKAO_LOAD_TIMEOUT_MS = 8_000

let pending: Promise<KakaoSdk> | null = null

export function loadKakao(key: string): Promise<KakaoSdk> {
  if (pending) return pending
  pending = new Promise<KakaoSdk>((resolve, reject) => {
    const script = document.createElement('script')
    const fail = () => {
      clearTimeout(timer)
      script.remove()
      pending = null
      reject(new Error('카카오 지도 SDK를 불러오지 못했습니다.'))
    }
    const timer = setTimeout(fail, KAKAO_LOAD_TIMEOUT_MS)
    script.dataset.kakaoSdk = ''
    script.async = true
    script.src = `https://dapi.kakao.com/v2/maps/sdk.js?appkey=${encodeURIComponent(key)}&libraries=services&autoload=false`
    script.onload = () => {
      const sdk = window.kakao
      if (!sdk) return fail()
      sdk.maps.load(() => {
        clearTimeout(timer)
        resolve(sdk)
      })
    }
    script.onerror = fail
    document.head.append(script)
  })
  return pending
}
