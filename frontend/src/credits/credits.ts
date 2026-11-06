// 사진 출처 페이지(credits.html)만 credits.json 전체를 읽는다. 앱은 코드 목록만 받는다(vite.config.ts의 photo-index).
import creditsRaw from '../media/credits.json?raw'
import { photoUrl } from '../media/media'
import { slotCode } from '../media/photoIndex'

export interface MediaCredit {
  label: string
  downloaded: boolean
  source_page: string | null
  author: string | null
  license: string | null
  license_url: string | null
  sgg_cd5?: string
  adm_cd10?: string
  // 자르기·변환 같은 손질 내역(CC BY-SA는 변경 표시가 필요하다).
  edited?: string
  // 확인한 원본 파일 판·날짜·확인한 이. 원본이 바뀌거나 지워져도 무엇을 확인했는지 남긴다.
  revision_id?: string
  checked_at?: string
  reviewer?: string
}

export type Slots = Record<string, MediaCredit>

export const SLOTS = (JSON.parse(creditsRaw) as { slots: Slots }).slots

export interface CreditItem {
  slot: string
  credit: MediaCredit
  thumb: string
}

export interface CreditGroup {
  sgg5: string
  name: string
  items: CreditItem[]
}

// 받은 사진만 구마다 묶는다. 코드 순이라 구 사진(5자리)이 그 구의 동 사진(10자리)보다 먼저 온다.
export function creditGroups(slots: Slots): CreditGroup[] {
  const rows = Object.entries(slots)
    .flatMap(([slot, credit]) => {
      const at = credit.downloaded ? slotCode(slot, credit) : null
      return at ? [{ slot, credit, ...at }] : []
    })
    .sort((a, b) => (a.code < b.code ? -1 : 1))
  const groups = new Map<string, CreditGroup>()
  for (const r of rows) {
    const sgg5 = r.code.slice(0, 5)
    const group = groups.get(sgg5) ?? { sgg5, name: r.credit.label.split(' ')[0], items: [] }
    groups.set(sgg5, { ...group, items: [...group.items, { slot: r.slot, credit: r.credit, thumb: photoUrl(r.kind, r.code, 'thumb') }] })
  }
  return [...groups.values()]
}
