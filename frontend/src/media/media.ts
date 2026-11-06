// tsconfig에 resolveJsonModule이 없어 ?raw로 읽는다(빌드 때 문자열로 들어간다).
import creditsRaw from './credits.json?raw'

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

// CC0·퍼블릭 도메인은 저작자를 밝힐 의무가 없다. 나머지(CC BY·BY-SA)는 사진 밑에 저작자를 두고, 라이선스·원본·손질 내역은 사진 출처 목록에 둔다.
export const needsCredit = (c: MediaCredit) => c.license !== 'CC0' && c.license !== 'Public domain'

export const guPhotoUrl = (sgg5: string, variant: 'hero' | 'thumb') =>
  `${import.meta.env.BASE_URL}media/gu/${sgg5}${variant === 'thumb' ? '-thumb' : ''}.webp`

// 사진이 있는 구 목록(첫 화면 슬라이드쇼).
export const guWithPhotos = (): { sgg5: string; credit: MediaCredit }[] =>
  [...BY_SGG].filter(([, c]) => c.downloaded).map(([sgg5, credit]) => ({ sgg5, credit }))

// 사진 출처(실제로 쓰는 파일만).
export const usedCredits = (): [string, MediaCredit][] => [...BY_SGG].filter(([, c]) => c.downloaded && c.source_page)
