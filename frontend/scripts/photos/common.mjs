// 사진 수집 도구가 같이 쓰는 것: Commons·Wikidata API, 저장소 밖 폴더 확인, 경계 파일.
import { readFileSync } from 'node:fs'
import { dirname, isAbsolute, join, relative, resolve, sep } from 'node:path'
import { fileURLToPath } from 'node:url'

export const FRONTEND = join(dirname(fileURLToPath(import.meta.url)), '..', '..')
export const REPO = join(FRONTEND, '..')
export const CREDITS = join(FRONTEND, 'src', 'media', 'credits.json')
export const DONG_DIR = join(FRONTEND, 'public', 'media', 'dong')
export const UA = 'seoul-sari-photo-collect/0.1 (https://github.com/danielcho02/seoul-sari)'
export const COMMONS_API = 'https://commons.wikimedia.org/w/api.php'
export const ADM = /^\d{10}$/
export const TIMEOUT_MS = 60_000

export const sleep = (ms) => new Promise((r) => setTimeout(r, ms))

// collect가 파일 정보(라이선스·저작자·크기·판·좌표)를 묻는 매개변수(시험: review-r4.test.mjs).
// colimit 기본값은 10이라 50개를 물으면 앞 10개만 좌표가 온다. 파일마다 대표 좌표 하나라 max(500)면 50개가 다 온다.
export const fileInfoQuery = (titles) => ({
  action: 'query',
  titles: titles.join('|'),
  // 이름이 바뀐 파일(넘겨주기)은 새 이름으로 받고, 처음 물은 제목으로 출처를 이어 둔다.
  redirects: '1',
  prop: 'imageinfo|info|coordinates',
  colimit: 'max',
  iiprop: 'url|size|mime|sha1|extmetadata',
  iiurlwidth: '480',
  iiextmetadatafilter: 'LicenseShortName|License|LicenseUrl|UsageTerms|Artist|Attribution|Credit|Restrictions|DateTimeOriginal',
})

// 내려받은 파일·후보는 저장소 밖에만 둔다(실수로 커밋하지 않게).
export function outsideRepo(dir) {
  if (!dir) throw new Error('작업 폴더(--out)를 주세요. 저장소 밖이어야 합니다.')
  const abs = resolve(dir)
  const rel = relative(REPO, abs)
  const outside = rel === '..' || rel.startsWith(`..${sep}`) || isAbsolute(rel)
  if (!outside) throw new Error(`작업 폴더가 저장소 안입니다: ${abs}`)
  return abs
}

export function dongs() {
  const geo = JSON.parse(readFileSync(join(FRONTEND, 'public', 'data', 'adm_dong_20260701.geojson'), 'utf8'))
  return geo.features.map((f) => ({ adm_cd10: f.properties.adm_cd10, name: f.properties.name, geometry: f.geometry }))
}

// 재시도도 같은 시작 시각을 공유한다. 동시에 대기하던 호출은 깨어난 뒤 간격을 다시 확인한다.
const COMMONS_INTERVAL_MS = 1000
let lastCommonsStart = -Infinity

// 긴 파일 이름 목록은 GET 주소 한도를 넘는다. POST로 보낸다. 서버가 바쁘면(maxlag) 기다렸다 다시.
export async function commons(params) {
  const body = new URLSearchParams({ format: 'json', formatversion: '2', maxlag: '5', ...params })
  for (let attempt = 1; attempt <= 5; attempt++) {
    let remaining
    while ((remaining = lastCommonsStart + COMMONS_INTERVAL_MS - performance.now()) > 0) {
      await sleep(Math.ceil(remaining))
    }
    lastCommonsStart = performance.now()
    const res = await fetch(COMMONS_API, { method: 'POST', body, headers: { 'User-Agent': UA }, signal: AbortSignal.timeout(TIMEOUT_MS) }).catch(() => null)
    const json = res?.ok ? await res.json() : null
    if (json && !json.error) return json
    await sleep(1500 * attempt)
  }
  throw new Error(`Commons API 실패: ${params.action} ${params.list ?? params.prop ?? ''}`)
}

export async function sparql(query) {
  const res = await fetch(`https://query.wikidata.org/sparql?query=${encodeURIComponent(query)}`, {
    headers: { 'User-Agent': UA, Accept: 'application/sparql-results+json' },
    signal: AbortSignal.timeout(2 * TIMEOUT_MS),
  })
  if (!res.ok) throw new Error(`Wikidata SPARQL 실패: ${res.status}`)
  return (await res.json()).results.bindings
}

// 저작자 글자 처리는 순수 함수라 safe.mjs에 두고 시험한다.
export { plainText } from './safe.mjs'

// 같은 동 이름인지: 띄어쓰기·가운뎃점 표기 차이만 없앤다(추측해서 비슷한 이름을 맞추지 않는다).
export const sameName = (a, b) => a.replace(/[\s·ㆍ‧.,]/g, '') === b.replace(/[\s·ㆍ‧.,]/g, '')

export function arg(name, fallback) {
  const i = process.argv.indexOf(`--${name}`)
  return i > 0 ? process.argv[i + 1] : fallback
}
