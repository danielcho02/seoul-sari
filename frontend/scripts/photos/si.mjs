// 서울연구원(data.si.re.kr) 서울경관기록화 사진 도구: 검색 요청·응답 읽기, 엄격 위치 판정, 촬영 연도, 출처 항목.
// 파일·네트워크를 쓰지 않는 순수 함수만 둔다(시험: si.test.mjs). 요청을 실제로 보내는 것은 si-search.mjs.
// robots.txt(2026-11-20): /search/ 와 /search? 만 막혀 있고 /search_api.php 는 막혀 있지 않다. 요청은 10초 이상 띄운다.
import { ADM } from './common.mjs'
import { inside } from './geo.mjs'
import { licenceUrlOf } from './license.mjs'
import { plainText } from './safe.mjs'

export const SEARCH_URL = 'https://data.si.re.kr/search_api.php'
// 검색 화면(/photo/search)의 스크립트가 보내는 것과 같다: POST {uri, json_data}. 색인 이름은 그 페이지의 drupalSettings.esIndices.photo.
// uri는 호출하는 쪽에서 받지 않는다(다른 색인·경로를 묻지 못하게).
const INDEX_URI = '/elasticsearch_index_datasi_photo/_search'
const PAGE_MAX = 100
const WINDOW_MAX = 10_000 // Elasticsearch 기본: from + size 상한

// 검색 화면의 구 선택지(photo_area)에서 읽은 글자(2026-11-20). 사진 번호의 세 번째 글자도 같은 글자다. sgg는 행정구역 시군구 5자리.
export const GU = {
  A: { name: '강남구', sgg: '11680' },
  B: { name: '강동구', sgg: '11740' },
  C: { name: '강북구', sgg: '11305' },
  D: { name: '강서구', sgg: '11500' },
  E: { name: '관악구', sgg: '11620' },
  F: { name: '광진구', sgg: '11215' },
  G: { name: '구로구', sgg: '11530' },
  H: { name: '금천구', sgg: '11545' },
  I: { name: '노원구', sgg: '11350' },
  J: { name: '도봉구', sgg: '11320' },
  K: { name: '동대문구', sgg: '11230' },
  L: { name: '동작구', sgg: '11590' },
  M: { name: '마포구', sgg: '11440' },
  N: { name: '서대문구', sgg: '11410' },
  O: { name: '서초구', sgg: '11650' },
  P: { name: '성동구', sgg: '11200' },
  Q: { name: '성북구', sgg: '11290' },
  R: { name: '송파구', sgg: '11710' },
  S: { name: '양천구', sgg: '11470' },
  T: { name: '영등포구', sgg: '11560' },
  U: { name: '용산구', sgg: '11170' },
  V: { name: '은평구', sgg: '11380' },
  W: { name: '종로구', sgg: '11110' },
  X: { name: '중구', sgg: '11140' },
  Y: { name: '중랑구', sgg: '11260' },
}

export function guLetterOf(adm) {
  const sgg = String(adm).slice(0, 5)
  const letter = Object.keys(GU).find((l) => GU[l].sgg === sgg)
  if (!letter) throw new Error(`서울 구 코드가 아닙니다: ${adm}`)
  return letter
}

// 회차(사진 번호 앞 두 자리). 1~6차 연도는 /node/65064(경관기록사진 일러두기)의 표, 02는 기존 항목(02R00717Da2000)으로도 확인.
// film: 필름으로 찍어 좌표가 나중에 V-World 이름 검색으로 붙은 회차. 3차 응답에는 원 좌표(field_*_x)가 없고 *_x_t만 있다.
// 4차부터는 촬영 지점 원 좌표가 있다(2026-11-20 실제 응답). 7차(2024~2025)는 검색 화면 선택지에만 있고 사진이 0장이라 넣지 않는다.
const ROUNDS = {
  '01': { start: 1995, end: 1996, film: true },
  '02': { start: 1999, end: 2000, film: true },
  '03': { start: 2004, end: 2005, film: true },
  '04': { start: 2009, end: 2010, film: false },
  '05': { start: 2014, end: 2015, film: false },
  '06': { start: 2019, end: 2020, film: false },
}
// 사진 번호: 회차 2 + 구 글자 1 + 일련 5 + 분류 2 + 4~5자리(5차는 14자, 6차는 15자).
const CODE = /^\d{2}[A-Z]\d{5}[A-Za-z]{2}\d{4,5}$/

// 사진 번호의 회차. 모르는 회차는 짐작하지 않고 던진다.
export function roundOf(code) {
  if (typeof code !== 'string' || !CODE.test(code)) throw new Error(`사진 번호 모양이 아닙니다: ${String(code).slice(0, 40)}`)
  const turn = code.slice(0, 2)
  const r = ROUNDS[turn]
  if (!r) throw new Error(`알 수 없는 회차(${turn}차): 출처 표기를 짐작하지 않습니다`)
  return { turn, ...r, author: `서울경관기록화 사업 ${r.start}/${r.end}, 서울특별시` }
}

const isInt = (n) => Number.isSafeInteger(n)

// 검색 요청(POST). gu: 구 글자, turn: '01'~'06', from·size: 쪽 넘기기. 정렬은 촬영 연도 → 사진 번호로 정해 두어 쪽이 겹치거나 빠지지 않게 한다.
export function searchRequest({ gu, turn, from = 0, size = 60 } = {}) {
  if (gu === undefined && turn === undefined) throw new Error('gu 또는 turn이 필요합니다')
  if (gu !== undefined && !(typeof gu === 'string' && Object.hasOwn(GU, gu))) throw new Error(`알 수 없는 gu: ${String(gu).slice(0, 10)}`)
  if (turn !== undefined && !(typeof turn === 'string' && Object.hasOwn(ROUNDS, turn))) throw new Error(`알 수 없는 turn: ${String(turn).slice(0, 10)}`)
  if (!isInt(size) || size < 1 || size > PAGE_MAX) throw new Error(`size는 1~${PAGE_MAX} 정수여야 합니다`)
  if (!isInt(from) || from < 0 || from + size > WINDOW_MAX) throw new Error(`from은 0 이상이고 from+size가 ${WINDOW_MAX} 이하여야 합니다`)
  const filter = [gu && { terms: { 'field_gu.keyword': [gu] } }, turn && { terms: { 'field_turn.keyword': [turn] } }].filter(Boolean)
  const json_data = {
    track_total_hits: true,
    query: { bool: { filter } },
    sort: [{ 'field_shooting_year.keyword': { order: 'desc' } }, { 'field_integrated_code_number.keyword': { order: 'asc' } }],
    from,
    size,
  }
  return { url: SEARCH_URL, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ uri: INDEX_URI, json_data }) }
}

const robotsPattern = (p) => new RegExp('^' + p.split('*').map((s) => s.replace(/[.+?^${}()|[\]\\]/g, '\\$&')).join('.*').replace(/\\\$$/, '$'))

// robots.txt의 User-agent: * 규칙으로 path를 받아도 되는지. 가장 긴 규칙이 이기고 길이가 같으면 Allow가 이긴다. 규칙이 없으면 허용.
// shortcut: 줄 하나씩 읽는 간단한 해석(Crawl-delay·Sitemap은 무시), * 와 끝의 $ 만 풀이한다.
export function robotsAllows(robots, path) {
  let applies = false
  let header = false // 바로 앞 줄도 User-agent였는지(이어진 User-agent 줄은 한 묶음)
  const rules = []
  for (const line of String(robots).split(/\r?\n/)) {
    const m = /^\s*([A-Za-z-]+)\s*:\s*(.*?)\s*(?:#.*)?$/.exec(line)
    if (!m) continue
    const key = m[1].toLowerCase()
    if (key === 'user-agent') {
      applies = (header && applies) || m[2] === '*'
      header = true
      continue
    }
    header = false
    if (!applies || !m[2] || (key !== 'allow' && key !== 'disallow')) continue
    rules.push({ allow: key === 'allow', len: m[2].length, re: robotsPattern(m[2]) })
  }
  const hit = rules.filter((r) => r.re.test(path)).sort((a, b) => b.len - a.len || Number(b.allow) - Number(a.allow))[0]
  return hit ? hit.allow : true
}

// ---- 응답 읽기 (믿지 않는 입력: 모양이 틀린 행은 버리고 이유를 남긴다) ----
const first = (v) => (Array.isArray(v) ? v[0] : undefined)
const TEXT_MAX = 200
// 제어 문자·연속 공백을 정리한 글자. 글자가 아니거나 너무 길면 null.
function text(v) {
  const s = first(v)
  if (typeof s !== 'string') return null
  const t = s.replace(/[\u0000-\u001f\u007f]+/g, ' ').replace(/\s+/g, ' ').trim()
  return t && t.length <= TEXT_MAX ? t : null
}
// "0"과 없는 값은 좌표가 없는 것이다(검색 화면 스크립트와 같다).
function num(v) {
  const s = first(v)
  const x = typeof s === 'number' ? s : typeof s === 'string' && /^-?\d+(\.\d+)?$/.test(s.trim()) ? Number(s) : NaN
  return Number.isFinite(x) && x !== 0 ? x : null
}
// 위도 x, 경도 y(필드 이름은 x·y지만 값은 위도·경도). 한국 범위 밖이거나 한쪽만 있으면 둘 다 없는 것으로 본다.
function point(x, y) {
  const lat = num(x)
  const lng = num(y)
  return lat !== null && lng !== null && lat >= 33 && lat <= 39 && lng >= 124 && lng <= 132 ? [lat, lng] : [null, null]
}
const year = (v) => (/^(?:19|20)\d{2}$/.test(first(v) ?? '') ? Number(first(v)) : null)
const month = (v) => (/^\d{1,2}$/.test(first(v) ?? '') && Number(first(v)) >= 1 && Number(first(v)) <= 12 ? Number(first(v)) : null)

// 사진 한 장: {nid, code, turn, gu, title, subject(대상 설명), place(촬영 장소), year, month,
// plat·plng(대상 좌표), dlat·dlng(촬영 좌표), rawTarget·rawCamera(원 좌표 칸이 있는지: 없으면 *_t만 있는 이름 검색 좌표)} | { reason }
function toRow(h) {
  if (!h || typeof h !== 'object' || !h._source || typeof h._source !== 'object') return { reason: '행이 객체가 아님' }
  const s = h._source
  const nid = /^entity:node\/(\d+):[a-z]{2}$/.exec(typeof h._id === 'string' ? h._id : '')?.[1]
  if (!nid || !isInt(Number(nid)) || Number(nid) <= 0) return { reason: 'nid(_id) 모양이 틀림' }
  const title = text(s.title)
  if (!title) return { reason: 'title이 없거나 글자가 아니거나 너무 김' }
  const code = first(s.field_integrated_code_number)
  if (typeof code !== 'string' || !CODE.test(code)) return { reason: 'code(사진 번호) 모양이 틀림' }
  const turn = code.slice(0, 2)
  if (!ROUNDS[turn]) return { reason: `turn(회차) ${turn}을 모름` }
  if (first(s.field_turn) !== undefined && first(s.field_turn) !== turn) return { reason: 'turn 칸이 사진 번호와 다름' }
  const gu = code[2]
  if (!GU[gu] || (first(s.field_gu) !== undefined && first(s.field_gu) !== gu)) return { reason: 'gu 칸이 사진 번호와 다르거나 모르는 구' }
  const [plat, plng] = point(s.field_target_x_t, s.field_target_y_t)
  const [dlat, dlng] = point(s.field_shooting_x_t, s.field_shooting_y_t)
  return {
    row: {
      nid: Number(nid),
      code,
      turn,
      gu,
      title,
      subject: text(s.field_target_details),
      place: text(s.field_shooting_place),
      year: year(s.field_shooting_year),
      month: month(s.field_shooting_month),
      plat,
      plng,
      dlat,
      dlng,
      rawTarget: num(s.field_target_x) !== null && num(s.field_target_y) !== null,
      rawCamera: num(s.field_shooting_x) !== null && num(s.field_shooting_y) !== null,
    },
  }
}

// → { total, rows, dropped: [{ id, reason }] }. 응답 자체가 틀리면(오류·모양 없음) 던진다.
export function parseSearch(json) {
  if (!json || typeof json !== 'object' || Array.isArray(json)) throw new Error('서울연구원 응답이 객체가 아님')
  if (json.error) throw new Error(`서울연구원 응답 오류: ${String(json.error?.type ?? 'unknown').slice(0, 60)}`)
  const hits = json.hits?.hits
  if (!Array.isArray(hits)) throw new Error('서울연구원 응답에 hits.hits가 없음')
  const rows = []
  const dropped = []
  for (const h of hits) {
    const { row, reason } = toRow(h)
    if (row) rows.push(row)
    else dropped.push({ id: typeof h?._id === 'string' ? h._id.slice(0, 80) : null, reason })
  }
  const total = json.hits.total?.value
  return { total: isInt(total) ? total : hits.length, rows, dropped }
}

// ---- 엄격 위치 판정 ----
// 촬영 대상 좌표 → 동 안이어야 한다. 대상 좌표가 없으면 촬영 위치가 동 안이고 제목·대상에 다른 동 이름이 없어야 한다.
// 다른 동 이름 검사는 촬영 위치 기준일 때만 한다(대상 좌표가 안이면 이름을 보지 않는다).
// 이름 맞추기: 구·로·길·역으로 끝나는 낱말은 지우고(신당역, 한남대로, 다산로28길), 아파트 상표는 지운다(삼성래미안).
export const BRANDS = ['삼성래미안', '래미안', '푸르지오', '힐스테이트', '롯데캐슬', '아이파크']

// "종로구 창신2동" → "창신", "종로구 종로1·2·3·4가동" → "종로", "가락본동" → "가락". 한 글자가 되면 "명동"처럼 동 이름 전체.
function baseOf(name) {
  const short = name.replace(/^\S+구\s+/, '')
  const base = short.replace(/동$/, '').replace(/[\d·.,]+가?$/, '').replace(/본$/, '')
  return base.length >= 2 ? base : short
}

// "창신2동" → {2}, "상계3·4동" → {3,4}, "종로5·6가동" → {5,6}, 번호 없는 동 → 빈 집합.
const numbersOf = (s) => new Set((s.match(/([\d·]+)가?동$/)?.[1] ?? '').split('·').filter(Boolean))

function otherDong(texts, dong, allDongNames, brands) {
  const own = baseOf(dong.name)
  // 같은 이름에 번호가 붙은 다른 동(창신2동 사진 제목의 "창신1동")은 사전 검사에서 자기 이름으로 읽히므로 먼저 거른다.
  // 적힌 번호가 모두 자기 번호 안에 있으면(상계3·4동의 "상계4동") 자기 동이다.
  const ownNumbers = numbersOf(dong.name.replace(/^\S+구\s+/, ''))
  const numbered = new RegExp(`${own.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')}([\\d·]+)가?동`, 'g')
  for (const m of texts.filter(Boolean).join(' ').matchAll(numbered)) {
    if (![...numbersOf(m[0])].every((n) => ownNumbers.has(n))) return m[0]
  }
  let body = texts.filter(Boolean).join(' ')
  for (const b of [...brands].sort((a, c) => c.length - a.length)) body = body.split(b).join(' ')
  // 독립된 하천명 ‘우이천’의 ‘우이’를 우이동으로 읽지 않는다. 이웃 낱말은 그대로 검사한다.
  const words = body.split(/[\s,()[\]—–/~-]+/).filter((w) => w && w !== '우이천' && !/[구로길역]$/.test(w))
  const haystack = words.join(' ')
  // 동 이름 사전으로 왼쪽부터 가장 긴 이름을 읽는다. 자기 동 이름 안에 든 다른 동 이름(북아현동의 "아현", 신길동의 "길동")은
  // 자기 이름이 먼저 읽혀서 건너뛰고, 다른 동 이름 안에 자기 이름이 든 경우(신대방동의 "대방")는 긴 쪽(신대방)이 읽혀 다른 동이 된다.
  const names = new Map(allDongNames.map((n) => [baseOf(n), n]))
  names.set(own, dong.name)
  const keys = [...names.keys()].sort((x, y) => y.length - x.length)
  for (let i = 0; i < haystack.length; ) {
    const k = keys.find((key) => haystack.startsWith(key, i))
    if (!k) i++
    else if (k === own) i += k.length
    else return names.get(k)
  }
  return undefined
}

// row: parseSearch의 행(code, plat·plng, dlat·dlng, title, subject), dong: { name, geometry }(common.dongs()),
// allDongNames: 서울 모든 동 이름. → { ok, basis: 'subject'|'camera'|'none', estimate, reason }
// estimate: 필름 회차라 좌표가 이름 검색으로 붙은 "위치 추정"이다(실제 위치가 아님). 회차를 모르면 던진다.
export function strictLocation(row, dong, allDongNames, { brands = BRANDS } = {}) {
  const estimate = roundOf(row.code).film
  const within = (lat, lng) => inside([lng, lat], dong.geometry) // geo.inside는 [경도, 위도]
  if (row.plat != null && row.plng != null) {
    const ok = within(row.plat, row.plng)
    return { ok, basis: 'subject', estimate, reason: ok ? '대상 좌표가 동 안' : '대상 좌표가 동 밖' }
  }
  if (row.dlat != null && row.dlng != null) {
    if (!within(row.dlat, row.dlng)) return { ok: false, basis: 'camera', estimate, reason: '대상 좌표가 없고 촬영 위치가 동 밖' }
    const other = otherDong([row.title, row.subject], dong, allDongNames, brands)
    if (other) return { ok: false, basis: 'camera', estimate, reason: `대상 좌표가 없고 제목·대상에 다른 동 이름(${other})` }
    return { ok: true, basis: 'camera', estimate, reason: '대상 좌표가 없고 촬영 위치가 동 안, 다른 동 이름 없음' }
  }
  return { ok: false, basis: 'none', estimate, reason: '좌표 없음' }
}

// ---- 촬영 연도 ----
const YEAR_MIN = 1990
const YEAR_MAX = 2100

// 날짜 칸(촬영 연도)이 있으면 그것, 없으면 회차의 첫 해(그보다 이르게 찍히지는 않는다). 모르면 null.
export function shotYear(row) {
  const y = row?.year
  if (isInt(y) && y >= YEAR_MIN && y <= YEAR_MAX) return y
  try {
    return roundOf(row?.code).start
  } catch {
    return null
  }
}

// 모르면 최근이 아니다.
export function isRecent(row, since = 2019) {
  const y = shotYear(row)
  return y !== null && y >= since
}

// Commons extmetadata의 DateTimeOriginal(Information 틀의 날짜 또는 EXIF 촬영 시각). DateTime은 파일 변경 시각이라 쓰지 않는다.
// 글에 연도가 여럿이면 가장 이른 해(실제보다 최근으로 보이지 않게). 연도가 없거나 올해보다 미래면 null.
export function commonsShotYear(meta) {
  const v = meta?.DateTimeOriginal
  const raw = v !== null && typeof v === 'object' ? v.value : v
  if (typeof raw !== 'string') return null
  const now = new Date().getFullYear()
  const years = [...plainText(raw).matchAll(/(?<!\d)(1[89]\d{2}|20\d{2})(?!\d)/g)].map((m) => Number(m[1])).filter((y) => y <= now)
  return years.length ? Math.min(...years) : null
}

// ---- 출처 항목 ----
const SHA1 = /^[0-9a-f]{40}$/
const realDate = (s) => typeof s === 'string' && /^\d{4}-\d{2}-\d{2}$/.test(s) && new Date(`${s}T00:00:00Z`).toISOString().slice(0, 10) === s
// 출처 종류나 회차로 이용 조건을 추정하지 않는다. 호출자가 해당 사진에서 확인한 표기를 전달한다.
const SI_LICENCES = new Set(['공공누리 제1유형', 'CC BY 4.0'])
const ESTIMATE_NOTE = '(위치 추정)'

// credits.json의 동 항목(dong/<adm_cd10>). 작성자는 사진 번호의 회차로 정한다(촬영 연도가 아니라 사업 연도).
// row: { nid, code, title }, o: { adm, label, license, sha1: { raw, webp, thumb }, edited, checkedAt, reviewer }
// 필름 회차면 reviewer에 "(위치 추정)"을 붙인다. 주소는 nid(숫자)와 사진 번호에서만 만든다.
export function siCredit(row, o) {
  const need = (ok, what) => {
    if (!ok) throw new Error(`서울연구원 출처 항목: ${what}`)
  }
  need(isInt(row?.nid) && row.nid > 0, 'nid가 양의 정수가 아님')
  const round = roundOf(row?.code)
  need(typeof row.title === 'string' && row.title.trim(), 'title이 없음')
  need(ADM.test(o?.adm ?? ''), 'adm이 10자리 숫자가 아님')
  need(typeof o.label === 'string' && o.label.trim(), 'label이 없음')
  need(['raw', 'webp', 'thumb'].every((k) => SHA1.test(o.sha1?.[k] ?? '')), 'sha1(raw·webp·thumb)이 40자리 16진수가 아님')
  need(SI_LICENCES.has(o.license), '사진에서 확인한 라이선스가 필요함')
  need(typeof o.edited === 'string' && o.edited.trim(), 'edited(손질 내역)가 없음')
  need(realDate(o.checkedAt), 'checkedAt이 날짜(YYYY-MM-DD)가 아님')
  need(typeof o.reviewer === 'string' && o.reviewer.trim(), 'reviewer가 없음')
  return {
    label: o.label,
    downloaded: true,
    adm_cd10: o.adm,
    source_page: `https://data.si.re.kr/photo/${row.code.toLowerCase()}`,
    file_url: `https://data.si.re.kr/photo/download/${row.nid}`,
    file_sha1: o.sha1.raw,
    webp_sha1: o.sha1.webp,
    thumb_sha1: o.sha1.thumb,
    author: round.author,
    license: o.license,
    license_url: licenceUrlOf(o.license),
    subject: `${row.title.trim()} (${row.code})`,
    edited: o.edited,
    checked_at: o.checkedAt,
    reviewer: round.film && !o.reviewer.includes('위치 추정') ? `${o.reviewer}${ESTIMATE_NOTE}` : o.reviewer,
  }
}
