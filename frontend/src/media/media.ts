// 사진이 있는 구·동 코드(빌드 때 credits.json에서 만든다, vite.config.ts의 photo-index).
// 저작자·라이선스는 앱에 싣지 않고 사진 출처 페이지(credits.html)에 둔다.
import { dong, gu } from 'virtual:photo-index'
import type { PhotoKind } from './photoIndex'

const DONG = new Set(dong)

// 동 사진: public/media/dong/<adm_cd10>.webp(960×600). 구 사진: public/media/gu/<sgg_cd5>.webp(1200×750).
// 목록용 작은 사진은 <코드>-thumb.webp(240×150, 사진 출처 페이지).
export const photoUrl = (kind: PhotoKind, code: string, variant: 'hero' | 'thumb' = 'hero') =>
  `${import.meta.env.BASE_URL}media/${kind}/${code}${variant === 'thumb' ? '-thumb' : ''}.webp`

export const hasDongPhoto = (admCd10: string) => DONG.has(admCd10)

// 사진이 있는 구 목록(첫 화면 슬라이드쇼).
export const guWithPhotos = (): { sgg5: string }[] => gu.map((sgg5) => ({ sgg5 }))

export const CREDITS_PAGE = `${import.meta.env.BASE_URL}credits.html`
