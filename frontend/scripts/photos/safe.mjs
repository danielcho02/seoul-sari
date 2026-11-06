// 내려받기 주소 제한과 검수표 HTML 글자 처리(파일·네트워크를 쓰지 않는 순수 함수).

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
