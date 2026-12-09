/// <reference types="vite/client" />

interface ImportMetaEnv {
  // 배포본의 API 주소. 비어 있으면 같은 출처(로컬 Vite 프록시).
  readonly VITE_API_BASE_URL?: string
  // live면 실제 API, 그 밖은 목업(src/api/config.ts).
  readonly VITE_API_MODE?: string
  // 결과 지도 종류. 기본은 svg이며 kakao를 명시하면 카카오 지도를 사용한다.
  readonly VITE_MAP_PROVIDER?: string
  // 카카오 JS 키(공개, 도메인 등록). 장소 검색과 건물 지오코딩에 사용한다.
  readonly KAKAO_JS_KEY?: string
}

interface ImportMeta {
  readonly env: ImportMetaEnv
}

// vite.config.ts의 photo-index: credits.json에서 받은 사진이 있는 구(5자리)·동(10자리) 코드.
declare module 'virtual:photo-index' {
  export const gu: string[]
  export const dong: string[]
}