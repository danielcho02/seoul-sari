/// <reference types="vite/client" />

interface ImportMetaEnv {
  readonly VITE_API_BASE_URL?: string
  // 카카오 JS 키(공개, 도메인 등록). 비어 있으면 지도 없이 목록과 주요 역 선택으로 동작한다.
  readonly KAKAO_JS_KEY?: string
}

interface ImportMeta {
  readonly env: ImportMetaEnv
}
