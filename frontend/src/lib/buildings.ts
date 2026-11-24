import type { Basis, Building, BuildingType, ExpectedSource, Funnel, RentModelStatus, ShortageReason } from '../api/types'

// S6b 건물 후보 화면 문구. 계약 값(영문 코드)을 화면 말로 바꾼다.

export const BUILDING_TYPE_LABELS: Record<BuildingType, string> = {
  apartment: '아파트',
  officetel: '오피스텔',
  rowhouse: '연립·다세대',
}

// expected.source: S7a 내보내기의 모델 예측(model)·기준선(baseline), 없으면 최근 12개월 중앙값(recent_median).
export const EXPECTED_SOURCE_LABELS: Record<ExpectedSource, string> = {
  model: '학습 모델',
  baseline: '기준선',
  recent_median: '최근 중앙값',
}

// basis = dong: 좌표가 저장되지 않아 동 대표점 값을 쓴 칸(D1). 색이 아니라 글로 밝힌다.
export const DONG_BASIS_LABEL = '동 기준'
export const isDongBasis = (basis: Basis) => basis === 'dong'

export const FUNNEL_LABELS: Record<keyof Funnel, string> = {
  buildings: '후보 건물',
  area_band: '선호 면적',
  budget: '예산',
  build_year: '건축연도',
  commute: '통근',
}

// 처음으로 5개 밑이 된 퍼널 단계와 그 까닭(shortage_reason).
export const SHORTAGE: Record<ShortageReason, { step: keyof Funnel | null; text: string }> = {
  NO_BUILDING_TYPE: { step: null, text: '단독·다가구는 지번이 없어 건물 후보 없이 동 시세만 제공해요.' },
  FEW_BUILDINGS: { step: 'buildings', text: '이 동은 최근 거래가 3건 이상인 후보 건물이 원래 적어요.' },
  FEW_IN_AREA_BAND: { step: 'area_band', text: '선호 면적 구간에서 거래된 건물이 적어요.' },
  FEW_IN_BUDGET: { step: 'budget', text: '예산 안 건물이 적어요. 예산을 넓히면 늘어날 수 있어요.' },
  FEW_IN_BUILD_YEAR: { step: 'build_year', text: '건축연도 조건을 넘는 건물이 적어요. 연도를 낮추거나 비워 보세요.' },
  FEW_IN_COMMUTE: { step: 'commute', text: '통근시간 안 건물이 적어요.' },
}

export const RENT_MODEL_NOTES: Partial<Record<RentModelStatus, string>> = {
  unavailable: '예상 월세 모델을 읽지 못해 모든 예상 월세를 최근 중앙값으로 보여요.',
}

// 예상 월세는 이유 문장(recommend_buildings.reason_text)과 같은 단계를 보인다: 보증금 상한 이하에서 가장 높은 단계.
// 같은 보증금이면 응답의 마지막 단계, 상한 이하 단계가 없으면 undefined.
export function expectedStep(b: Pick<Building, 'expected'>, maxDeposit: number): Building['expected']['steps'][number] | undefined {
  return b.expected.steps.reduce<Building['expected']['steps'][number] | undefined>(
    (best, s) => (s.deposit <= maxDeposit && (!best || s.deposit >= best.deposit) ? s : best),
    undefined,
  )
}

export const won = (n: number, maximumFractionDigits?: number) =>
  `${n.toLocaleString('ko-KR', { maximumFractionDigits })}만`

// 지도에 찍을 건물 핀. 좌표는 저장된 OA-15818 좌표이거나 브라우저 지오코딩 결과(메모리에만, 데이터 규칙 1)다.
export interface BuildingPin {
  id: string
  rank: number
  // "1위 관악 청솔" — 핀 버튼의 접근 가능한 이름
  label: string
  lat: number
  lng: number
}
