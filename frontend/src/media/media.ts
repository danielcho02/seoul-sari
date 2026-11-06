// tsconfig에 resolveJsonModule이 없어 ?raw로 읽는다(빌드 때 문자열로 들어간다).
import creditsRaw from './credits.json?raw'
import type { PhotoKind } from './photoIndex'

// 구별 대표 사진. 파일: public/media/gu/<sgg_cd5>.webp(1200×750), <sgg_cd5>-thumb.webp(240×150).
// credits.json에서 downloaded가 true인 구만 파일을 부르고, 나머지(또는 불러오기 실패)는 회색 자리로 둔다.

export interface MediaCredit {
  label: string
  downloaded: boolean
  source_page: string | null
  author: string | null
  license: string | null
  license_url: string | null
  sgg_cd5?: string
  // 자르기·변환 같은 손질 내역(CC BY-SA 등은 밝혀야 한다).
  edited?: string
}

const SLOTS = (JSON.parse(creditsRaw) as { slots: Record<string, MediaCredit> }).slots

// 슬롯 이름은 gu/<4자리>지만 파일과 찾기는 5자리 시군구 코드(sgg_cd5)를 쓴다.
const BY_SGG = new Map(
  Object.entries(SLOTS)
    .filter(([slot]) => slot.startsWith('gu/'))
    .map(([slot, c]) => [c.sgg_cd5 ?? slot.slice(3).padEnd(5, '0'), c] as const),
)

export const sggOf = (admCd10: string) => admCd10.slice(0, 5)

export const guCredit = (sgg5: string): MediaCredit | undefined => BY_SGG.get(sgg5)

export const hasGuPhoto = (sgg5: string) => !!guCredit(sgg5)?.downloaded

// public/media/<gu|dong>/<코드>.webp, 목록용 작은 사진은 <코드>-thumb.webp.
export const photoUrl = (kind: PhotoKind, code: string, variant: 'hero' | 'thumb' = 'hero') =>
  `${import.meta.env.BASE_URL}media/${kind}/${code}${variant === 'thumb' ? '-thumb' : ''}.webp`

export const guPhotoUrl = (sgg5: string, variant: 'hero' | 'thumb') => photoUrl('gu', sgg5, variant)

// 사진이 있는 구 목록(첫 화면 슬라이드쇼).
export const guWithPhotos = (): { sgg5: string; credit: MediaCredit }[] =>
  [...BY_SGG].filter(([, c]) => c.downloaded).map(([sgg5, credit]) => ({ sgg5, credit }))
