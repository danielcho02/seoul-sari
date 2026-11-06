// 사진 파일과 사진 출처(src/media/credits.json)가 서로 맞는지 확인한다. `npm run check:credits`(CI frontend 단계).
// 1) public/media/{gu,dong}의 파일마다 downloaded 항목이 있고, 항목마다 파일(사진·작은 사진)이 있다.
// 2) 받은 항목은 저작자·라이선스(허용 목록, 주소가 이름과 맞음)·원본·손질 내역·확인 날짜(실제 날짜)가 있다.
//    동은 행정동 코드·이름·판·확인한 이, 사진 파일 sha1도. 같은 파일을 두 항목이 가리키지 않는다.
// 3) 파일 크기(픽셀)가 정한 크기이고, 동 사진은 파일 sha1이 항목과 같다. 어긋나면 이름을 출력하고 exit 1.
import { createHash } from 'node:crypto'
import { existsSync, readdirSync, readFileSync } from 'node:fs'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { licenceUrlOf, licenceVerdict } from './photos/license.mjs'

const frontend = join(dirname(fileURLToPath(import.meta.url)), '..')
const media = join(frontend, 'public', 'media')
const { slots } = JSON.parse(readFileSync(join(frontend, 'src', 'media', 'credits.json'), 'utf8'))
const DONGS = new Map(
  JSON.parse(readFileSync(join(frontend, 'public', 'data', 'adm_dong_20260701.geojson'), 'utf8')).features.map((f) => [
    f.properties.adm_cd10,
    f.properties.name,
  ]),
)
const SIZES = { gu: { hero: [1200, 750], thumb: [240, 150] }, dong: { hero: [960, 600], thumb: [240, 150] } }
const DATE = /^\d{4}-\d{2}-\d{2}$/

// WebP 머리(RIFF)에서 가로·세로를 읽는다. VP8(손실)·VP8L(무손실)·VP8X(확장).
function webpSize(buf) {
  if (buf.toString('latin1', 0, 4) !== 'RIFF' || buf.toString('latin1', 8, 12) !== 'WEBP') return null
  const chunk = buf.toString('latin1', 12, 16)
  if (chunk === 'VP8 ') return [buf.readUInt16LE(26) & 0x3fff, buf.readUInt16LE(28) & 0x3fff]
  if (chunk === 'VP8L') {
    const bits = buf.readUInt32LE(21)
    return [(bits & 0x3fff) + 1, ((bits >> 14) & 0x3fff) + 1]
  }
  if (chunk === 'VP8X') return [buf.readUIntLE(24, 3) + 1, buf.readUIntLE(27, 3) + 1]
  return null
}

const problems = []
const expected = new Map() // 'gu/11110.webp' → { slot, size, sha1(동만) }
const seen = new Map() // 'gu/11110' → 슬롯(같은 파일을 두 항목이 가리키지 않게)
const sha1 = (buf) => createHash('sha1').update(buf).digest('hex')
const realDate = (s) => {
  const d = new Date(`${s}T00:00:00Z`)
  return DATE.test(s ?? '') && !Number.isNaN(d.getTime()) && d.toISOString().slice(0, 10) === s
}
// http/https, 끝의 /, /deed.ko 같은 꼬리 차이는 같은 주소로 본다.
const sameUrl = (a, b) => {
  const norm = (u) => u.replace(/^http:/i, 'https:').replace(/\/deed\.[a-z-]+$/i, '').replace(/\/$/, '').toLowerCase()
  return norm(a) === norm(b)
}

for (const [slot, c] of Object.entries(slots)) {
  const [kind] = slot.split('/')
  if (!(kind in SIZES) || !c.downloaded) continue
  const code = kind === 'gu' ? (c.sgg_cd5 ?? slot.slice(3).padEnd(5, '0')) : slot.slice(5)
  const need = (ok, what) => ok || problems.push(`${slot}: ${what}`)
  need(!seen.has(`${kind}/${code}`), `${seen.get(`${kind}/${code}`)}와 같은 파일(${kind}/${code})을 가리킴`)
  seen.set(`${kind}/${code}`, slot)
  need(c.label, 'label 없음')
  need(/^https:\/\//.test(c.source_page ?? ''), '원본 주소(source_page) 없음')
  need(c.author, '저작자(author) 없음')
  const verdict = licenceVerdict({ shortName: c.license })
  need(verdict.ok, `쓸 수 없는 라이선스: ${c.license} (${verdict.reason})`)
  // 퍼블릭 도메인 말고는 라이선스 주소가 있어야 하고, 라이선스 이름과 맞아야 한다.
  need(/^(public domain|pd\b|pd-)/i.test(c.license ?? '') || c.license_url, '라이선스 주소(license_url) 없음')
  const expectUrl = licenceUrlOf(c.license ?? '')
  need(!expectUrl || !c.license_url || sameUrl(c.license_url, expectUrl), `라이선스 주소(${c.license_url})가 ${c.license}와 맞지 않음`)
  need(c.edited, '손질 내역(edited) 없음')
  need(realDate(c.checked_at), `확인 날짜(checked_at)가 날짜가 아님: ${c.checked_at}`)
  if (kind === 'dong') {
    need(c.adm_cd10 === code, `adm_cd10(${c.adm_cd10})이 슬롯 코드와 다름`)
    need(DONGS.has(code), '행정동 경계 파일에 없는 코드')
    need(!DONGS.has(code) || c.label === DONGS.get(code), `이름이 경계 파일(${DONGS.get(code)})과 다름`)
    // 판 번호는 Commons에만 있다. 공공누리(기관 누리집) 사진은 원본 주소와 확인 날짜로 남긴다.
    need(!/^https:\/\/commons\.wikimedia\.org\//.test(c.source_page ?? '') || c.revision_id, '원본 판(revision_id) 없음')
    need(c.reviewer, '확인한 이(reviewer) 없음')
    // 사진 파일의 sha1: 출처를 적은 그 파일이 저장소에 있는지(다른 사진으로 바뀌면 걸린다).
    need(/^[0-9a-f]{40}$/.test(c.webp_sha1 ?? '') && /^[0-9a-f]{40}$/.test(c.thumb_sha1 ?? ''), '사진 파일 sha1(webp_sha1·thumb_sha1) 없음')
  }
  expected.set(`${kind}/${code}.webp`, { slot, size: SIZES[kind].hero, sha1: kind === 'dong' ? c.webp_sha1 : null })
  expected.set(`${kind}/${code}-thumb.webp`, { slot, size: SIZES[kind].thumb, sha1: kind === 'dong' ? c.thumb_sha1 : null })
}

for (const kind of Object.keys(SIZES)) {
  const dir = join(media, kind)
  if (!existsSync(dir)) continue
  for (const name of readdirSync(dir)) {
    const file = `${kind}/${name}`
    const want = expected.get(file)
    if (!want) {
      problems.push(`${file}: 받은 사진 항목(downloaded)이 없는 파일`)
      continue
    }
    expected.delete(file)
    const buf = readFileSync(join(dir, name))
    let size = null
    try {
      size = webpSize(buf)
    } catch {
      // 잘린 파일은 머리를 읽다 범위를 넘는다. 아래에서 "WebP 아님"으로 알린다.
    }
    if (!size || size[0] !== want.size[0] || size[1] !== want.size[1])
      problems.push(`${file}: 크기 ${size ? size.join('×') : 'WebP 아님'}, ${want.size.join('×')}이어야 함`)
    if (want.sha1 && sha1(buf) !== want.sha1) problems.push(`${file}: 파일이 ${want.slot} 항목의 sha1과 다름(다른 사진으로 바뀜)`)
  }
}
for (const [file, { slot }] of expected) problems.push(`${slot}: 파일 없음(public/media/${file})`)

if (problems.length) {
  console.error(`check:credits 실패 ${problems.length}건:\n- ${problems.join('\n- ')}`)
  process.exit(1)
}
const count = (kind) => Object.entries(slots).filter(([s, c]) => s.startsWith(`${kind}/`) && c.downloaded).length
console.log(`check:credits 통과 — 구 사진 ${count('gu')}장, 동 사진 ${count('dong')}장, 파일과 출처가 맞음`)
