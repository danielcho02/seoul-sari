// credits.json 슬롯 → 사진 파일 코드. 구는 5자리 시군구 코드(sgg_cd5), 동은 10자리 행정동 코드(adm_cd10).
// 브라우저 코드와 vite.config.ts(앱용 코드 목록 생성)가 같이 쓰므로 다른 모듈을 가져오지 않는다.
export type PhotoKind = 'gu' | 'dong'

export interface SlotLike {
  downloaded: boolean
  sgg_cd5?: string
}

// 구 슬롯 이름은 gu/<4자리>라 sgg_cd5를 쓴다(없으면 0을 붙인다). 영상 등 다른 슬롯은 null.
export function slotCode(slot: string, c: SlotLike): { kind: PhotoKind; code: string } | null {
  if (slot.startsWith('gu/')) return { kind: 'gu', code: c.sgg_cd5 ?? slot.slice(3).padEnd(5, '0') }
  if (slot.startsWith('dong/')) return { kind: 'dong', code: slot.slice(5) }
  return null
}

// 받은 사진이 있는 구·동 코드(정렬). 앱은 출처 전체 대신 이것만 받는다.
export function photoIndex(slots: Record<string, SlotLike>): Record<PhotoKind, string[]> {
  const codes = Object.entries(slots)
    .filter(([, c]) => c.downloaded)
    .flatMap(([slot, c]) => slotCode(slot, c) ?? [])
  const of = (kind: PhotoKind) => codes.filter((s) => s.kind === kind).map((s) => s.code).sort()
  return { gu: of('gu'), dong: of('dong') }
}
