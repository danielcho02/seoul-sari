// tsconfig에 resolveJsonModule이 없어 ?raw로 읽는다(빌드 때 문자열로 들어간다).
import creditsRaw from './credits.json?raw'

// 사진·영상 자리. credits.json의 downloaded가 true인 슬롯만 파일을 부르고, 나머지는 같은 비율의 회색 자리로 둔다.
// 파일 위치: public/media/<slot>-<너비>.<avif|webp|jpg>, 영상은 public/media/<slot>.<webm|mp4> + -poster.jpg

export interface MediaCredit {
  label: string
  downloaded: boolean
  source_page: string | null
  author: string | null
  license: string | null
  license_url: string | null
}

const SLOTS = (JSON.parse(creditsRaw) as { slots: Record<string, MediaCredit> }).slots

export const guSlot = (admCd10: string) => `gu/${admCd10.slice(0, 4)}`
export const VIDEO_SLOT = 'video/seoul-loop'
export const mediaUrl = (path: string) => `${import.meta.env.BASE_URL}media/${path}`

export const mediaCredit = (slot: string): MediaCredit | undefined => SLOTS[slot]

// 바닥글 "사진 출처"에 보여 줄 항목(실제로 쓰는 파일만).
export const usedCredits = (): [string, MediaCredit][] =>
  Object.entries(SLOTS).filter(([, c]) => c.downloaded && c.source_page)
