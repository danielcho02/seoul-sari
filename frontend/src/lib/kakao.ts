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

// Geocoder.addressSearch 결과 한 건. x = 경도, y = 위도(문자열). 표시에만 쓰고 저장하지 않는다(데이터 규칙 1).
export interface KakaoAddress {
  x: string
  y: string
  address_name: string
}

// 지도 위 HTML 오버레이(건물 핀). content는 우리가 만든 버튼이라 이름·누름 상태를 직접 단다.
export interface KakaoCustomOverlayOptions {
  map?: unknown
  position: KakaoLatLng
  content: HTMLElement
  // true면 오버레이를 누르거나 끌어도 지도가 움직이거나 눌리지 않는다.
  clickable?: boolean
}

export interface KakaoLatLngBounds {
  extend(latlng: KakaoLatLng): void
}

export interface KakaoMap {
  setBounds(bounds: KakaoLatLngBounds): void
  setCenter(latlng: KakaoLatLng): void
  panTo(latlng: KakaoLatLng): void
}

export interface KakaoCustomOverlay {
  setMap(map: unknown | null): void
}

export interface KakaoSdk {
  maps: {
    load(callback: () => void): void
    LatLng: new (lat: number, lng: number) => KakaoLatLng
    Map: new (container: HTMLElement, options: { center: KakaoLatLng; level: number }) => KakaoMap
    LatLngBounds: new () => KakaoLatLngBounds
    Polygon: new (options: KakaoPolygonOptions) => KakaoPolygon
    CustomOverlay: new (options: KakaoCustomOverlayOptions) => KakaoCustomOverlay
    event: { addListener(target: unknown, type: string, handler: () => void): void }
    services: {
      Places: new () => {
        keywordSearch(query: string, callback: (data: KakaoPlace[], status: KakaoSearchStatus) => void): void
      }
      Geocoder: new () => {
        addressSearch(address: string, callback: (result: KakaoAddress[], status: KakaoSearchStatus) => void): void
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
