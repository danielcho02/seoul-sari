/// <reference types="vite/client" />

interface ImportMetaEnv {
  // 배포본의 API 주소. 비어 있으면 같은 출처(로컬 Vite 프록시).
  readonly VITE_API_BASE_URL?: string
  // live면 실제 API, 그 밖은 목업(src/api/config.ts).
  readonly VITE_API_MODE?: string
  // 카카오 JS 키(공개, 도메인 등록). 비어 있으면 지도 없이 목록과 주요 역 선택으로 동작한다.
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
