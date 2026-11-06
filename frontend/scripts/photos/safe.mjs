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
    .replace(/<[^>]*>/g, '')
    .replace(/&(amp|lt|gt|quot|#39|nbsp);/g, (m) => ENTITIES[m])
    .replace(/\s+/g, ' ')
    .trim()

// 라이선스가 정한 저작자 표시(Commons extmetadata Attribution)가 있으면 그것을, 없으면 Artist를 쓴다.
export const authorOf = (meta) => plainText(meta.Attribution) || plainText(meta.Artist)

// Commons 틀이 비워 둔 칸("(Photographer name)")이 그대로 남은 저작자 표시. 사람이 채워야 한다.
export const authorPlaceholder = (author) => /\(\s*photographer(?:'s)? name\s*\)/i.test(author ?? '')
