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
  // 사용자가 직접 준 사진(출처·라이선스 미확인, check:credits가 license 문구와 함께 검사).
  provided_by_user?: boolean
  // Commons가 아닌 출처(공공누리)의 작품 제목.
  subject?: string
  // 라이선스 제공자가 붙인 제목(예: Flickr에서 옮긴 사진의 Flickr 제목). 있으면 이것을 작품 제목으로 보인다.
  work_title?: string
}

export type Slots = Record<string, MediaCredit>

export const SLOTS = (JSON.parse(creditsRaw) as { slots: Slots }).slots

// 작품 제목: 라이선스 제공자가 붙인 제목(work_title)이 있으면 그것, Commons면 원본 파일 이름, 아니면 subject, 없으면 "원본".
export function workTitle(c: MediaCredit): string {
  if (c.work_title) return c.work_title
  const file = c.source_page?.match(/^https:\/\/commons\.wikimedia\.org\/wiki\/File:([^?#]+)/)?.[1]
  if (file) {
    // 주소의 %가 깨져 있어도 페이지 전체가 멈추지 않게 원문을 쓴다.
    let name = file
    try {
      name = decodeURIComponent(file)
    } catch {
      // URIError: 그대로 둔다
    }
    return name.replace(/_/g, ' ')
  }
  return c.subject ?? '원본'
}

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
