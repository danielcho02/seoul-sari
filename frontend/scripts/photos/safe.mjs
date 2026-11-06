// 내려받기 주소 제한, 검수표 HTML 글자 처리, Commons 저작자 글자(파일·네트워크를 쓰지 않는 순수 함수).

// Commons 원본(upload)과 작은 사진(thumb), https만.
const HOSTS = new Set(['upload.wikimedia.org', 'thumb.wikimedia.org'])

export function allowedDownload(url) {
  try {
    const u = new URL(url)
    return u.protocol === 'https:' && HOSTS.has(u.hostname)
  } catch {
    return false
  }
}

export const escapeHtml = (s) => String(s ?? '').replace(/[&<>"']/g, (ch) => `&#${ch.charCodeAt(0)};`)

const ENTITIES = { '&amp;': '&', '&lt;': '<', '&gt;': '>', '&quot;': '"', '&#39;': "'", '&nbsp;': ' ' }
export const plainText = (html) =>
  (html ?? '')
    // 태그가 있던 자리는 빈칸으로 둔다(<br>·</span><span> 사이 낱말이 붙지 않게). 숫자 엔티티(&#91; &#x41;)도 푼다.
    .replace(/<[^>]*>/g, ' ')
    .replace(/&(amp|lt|gt|quot|#39|nbsp);/g, (m) => ENTITIES[m])
    .replace(/&#(x[0-9a-f]+|\d+);/gi, (_, n) => String.fromCodePoint(n[0].toLowerCase() === 'x' ? parseInt(n.slice(1), 16) : Number(n)))
    .replace(/\s+/g, ' ')
    .trim()

// 라이선스가 정한 저작자 표시(Commons extmetadata Attribution)가 있으면 그것을, 없으면 Artist를 쓴다.
// Artist 칸 뒤에 붙는 상자(<div>·<table>, 예: "This photo was taken with …")는 저작자가 아니라서 잘라 낸다.
const beforeBoxes = (html) => (html ?? '').split(/<(?:div|table)\b/i)[0]
export const authorOf = (meta) => plainText(beforeBoxes(meta.Attribution)) || plainText(beforeBoxes(meta.Artist))

// Commons 파일 제목으로 맞춘다: File: 접두, 밑줄→공백, 첫 글자 대문자(API가 돌려주는 꼴).
export function fileTitle(raw) {
  const name = String(raw ?? '').trim().replace(/^file:/i, '').replace(/_/g, ' ').trim()
  return 'File:' + name.charAt(0).toUpperCase() + name.slice(1)
}

// 확인 날짜는 서울 날짜(YYYY-MM-DD)로 적고 비교한다(PC·CI 시간대와 상관없이).
export const seoulDate = (date = new Date()) => date.toLocaleDateString('sv-SE', { timeZone: 'Asia/Seoul' })

// Commons 틀이 비워 둔 칸("(Photographer name)")이 그대로 남은 저작자 표시. 사람이 채워야 한다.
export const authorPlaceholder = (author) => /\(\s*photographer(?:'s)? name\s*\)/i.test(author ?? '')
