import type { ApiErrorKind } from '../api/types'

// API 오류를 화면 문구로 바꾸는 표. 지역 결과(Stage)와 건물 후보(BuildingList)의 오류 줄이 같이 쓴다.

// API 오류의 fields 경로를 화면 이름으로 바꾼다.
const API_FIELD_LABELS: Record<string, string> = {
  destination: '목적지',
  'budget.max_deposit': '보증금',
  'budget.max_rent': '월세',
  max_commute_min: '통근',
  weights: '중요도',
  area_band: '면적',
  mode: '교통',
  housing_types: '주거유형',
  limit: '결과 수',
  body: '요청 본문',
  adm_cd10s: '대상 동',
  min_build_year: '건축연도',
}

// 오류 줄 앞의 짧은 이름. 무엇이 실패했는지 먼저 말하고, 뒤에 API·클라이언트 문장이 온다.
export const ERROR_LABEL: Record<ApiErrorKind, (status: number | null) => string> = {
  validation: () => '조건 확인',
  server: (status) => (status ? `서버 오류(${status})` : '서버 오류'),
  timeout: () => '응답 지연',
  network: () => '연결 실패',
}

// 'destination.lat' → '목적지', 'adm_cd10s.3' → '대상 동'. 모르는 경로는 그대로 둔다(계약에 새 필드가 생겨도 무엇인지는 보이게).
export const apiFieldLabel = (path: string) => API_FIELD_LABELS[path] ?? API_FIELD_LABELS[path.split('.')[0]] ?? path
