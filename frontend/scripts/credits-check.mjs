// check:credits의 판정. 파일을 읽지 않는 순수 함수라 테스트한다(credits-check.test.mjs). 파일 읽기는 check-credits.mjs.
// 1) public/media/{gu,dong}의 파일마다 downloaded 항목이 있고, 항목마다 파일(사진·작은 사진)이 있다.
// 2) 받은 항목은 저작자·라이선스(허용 목록, 주소가 이름과 맞음)·원본·손질 내역·확인 날짜(실제 날짜, 미래 아님)가 있다.
//    라이선스 주소는 https, 저작자에 빈칸 없음, Commons가 아닌 출처는 작품 제목(subject), 사진 파일 sha1(구·동 모두).
//    동은 행정동 코드·이름·판(Commons만)·확인한 이도. 같은 파일을 두 항목이 가리키지 않고, 한 Commons 원본을 두 동이 쓰지 않는다.
//    Commons 주소는 https://commons.wikimedia.org/wiki/File:<이름> 꼴만 받는다.
// 3) 파일 크기(픽셀)가 정한 크기이고, 파일 sha1이 항목과 같다.
import { licenceUrlOf, licenceVerdict } from './photos/license.mjs'
import { authorPlaceholder } from './photos/safe.mjs'

export const SIZES = { gu: { hero: [1200, 750], thumb: [240, 150] }, dong: { hero: [960, 600], thumb: [240, 150] } }
const DATE = /^\d{4}-\d{2}-\d{2}$/
const SHA1 = /^[0-9a-f]{40}$/
// commons.m(모바일)·/w/index.php 주소도 Commons로 본다. 받는 꼴은 /wiki/File:<이름> 하나뿐이다(R4-03).
export const USER_PROVIDED = '사용자 제공(라이선스 미확인)'
const COMMONS_ANY = /^https?:\/\/commons(\.m)?\.wikimedia\.org\//i
const COMMONS_FILE = /^https:\/\/commons\.wikimedia\.org\/wiki\/File:([^?#]+)/

function realDate(s) {
  const d = new Date(`${s}T00:00:00Z`)
  return DATE.test(s ?? '') && !Number.isNaN(d.getTime()) && d.toISOString().slice(0, 10) === s
}

// http/https, 끝의 /, /deed.ko 같은 꼬리 차이는 같은 주소로 본다.
const norm = (u) => u.replace(/^http:/i, 'https:').replace(/\/deed\.[a-z-]+$/i, '').replace(/\/$/, '').toLowerCase()

// slots: credits.json의 slots, dongNames: adm_cd10 → 이름, files: [{ path: 'gu/11110.webp', size: [w, h] | null, sha1 }],
// today: 'YYYY-MM-DD'. 문제 목록(문자열)을 돌려준다. 비어 있으면 통과.
export function checkCredits({ slots, dongNames, files, today }) {
  const problems = []
  const expected = new Map() // 'gu/11110.webp' → { slot, size, sha1(동만) }
  const seen = new Map()
  const originals = new Map() // 동 사진의 Commons 원본(파일 이름·sha1) → 슬롯

  for (const [slot, c] of Object.entries(slots)) {
    const [kind] = slot.split('/')
    if (!(kind in SIZES) || !c.downloaded) continue
    const code = kind === 'gu' ? (c.sgg_cd5 ?? slot.slice(3).padEnd(5, '0')) : slot.slice(5)
    const need = (ok, what) => ok || problems.push(`${slot}: ${what}`)
    need(!seen.has(`${kind}/${code}`), `${seen.get(`${kind}/${code}`)}와 같은 파일(${kind}/${code})을 가리킴`)
    seen.set(`${kind}/${code}`, slot)
    need(c.label, 'label 없음')
    // 사용자가 직접 준 사진: 출처·라이선스를 확인하지 않기로 한 사용자 결정(2026-11-10). 라이선스를 지어내지 않고 이 표시로만 통과시킨다.
    const userProvided = c.provided_by_user === true
    need(!userProvided || c.license === USER_PROVIDED, `사용자 제공 사진의 라이선스는 '${USER_PROVIDED}'로만 적는다: ${c.license}`)
    need(userProvided || /^https:\/\//.test(c.source_page ?? ''), '원본 주소(source_page) 없음')
    need(c.author, '저작자(author) 없음')
    need(!authorPlaceholder(c.author), `저작자 표시에 빈칸이 남아 있음: ${c.author}`)
    const verdict = userProvided ? { ok: true } : licenceVerdict({ shortName: c.license })
    need(verdict.ok, `쓸 수 없는 라이선스: ${c.license} (${verdict.reason})`)
    // 퍼블릭 도메인 말고는 라이선스 주소가 있어야 하고, 라이선스 이름과 맞아야 한다.
    need(userProvided || /^(public domain|pd\b|pd-)/i.test(c.license ?? '') || c.license_url, '라이선스 주소(license_url) 없음')
    // 출처 페이지가 href로 쓴다. https만 받는다.
    need(!c.license_url || /^https:\/\//.test(c.license_url), `라이선스 주소는 https여야 함: ${c.license_url}`)
    // Commons가 아닌 출처(공공누리 등)는 파일 이름에서 작품 제목을 얻을 수 없으니 subject가 있어야 한다.
    need(COMMONS_ANY.test(c.source_page ?? '') || c.subject, '작품 제목(subject) 없음(Commons가 아닌 출처)')
    need(!COMMONS_ANY.test(c.source_page ?? '') || COMMONS_FILE.test(c.source_page), `Commons 원본 주소는 https://commons.wikimedia.org/wiki/File:<이름> 꼴이어야 함: ${c.source_page}`)
    // 사진 파일의 sha1: 출처를 적은 그 파일이 저장소에 있는지(다른 사진으로 바뀌면 걸린다). 구·동 모두.
    need(SHA1.test(c.webp_sha1 ?? '') && SHA1.test(c.thumb_sha1 ?? ''), '사진 파일 sha1(webp_sha1·thumb_sha1) 없음')
    const expectUrl = licenceUrlOf(c.license ?? '')
    need(!expectUrl || !c.license_url || norm(c.license_url) === norm(expectUrl), `라이선스 주소(${c.license_url})가 ${c.license}와 맞지 않음`)
    need(c.edited, '손질 내역(edited) 없음')
    if (!realDate(c.checked_at)) need(false, `확인 날짜(checked_at)가 날짜가 아님: ${c.checked_at}`)
    else need(c.checked_at <= today, `확인 날짜(checked_at)가 미래: ${c.checked_at}`)
    if (kind === 'dong') {
      need(c.adm_cd10 === code, `adm_cd10(${c.adm_cd10})이 슬롯 코드와 다름`)
      need(dongNames.has(code), '행정동 경계 파일에 없는 코드')
      need(!dongNames.has(code) || c.label === dongNames.get(code), `이름이 경계 파일(${dongNames.get(code)})과 다름`)
      // 판 번호는 Commons에만 있다. 공공누리(기관 누리집) 사진은 원본 주소와 확인 날짜로 남긴다.
      need(!COMMONS_ANY.test(c.source_page ?? '') || c.revision_id, '원본 판(revision_id) 없음')
      need(c.reviewer, '확인한 이(reviewer) 없음')
      // Commons 동 항목: 원본 페이지·파일 주소(file_url)·작품 제목이 같은 파일 이름을 가리켜야 한다.
      // 원본 sha1(file_sha1)은 원본 파일이 저장소에 없어 대조할 수 없으므로 형식만 본다(대조는 apply가 받을 때 한다).
      const commonsFile = c.source_page?.match(COMMONS_FILE)?.[1]
      if (commonsFile) {
        let name = commonsFile
        try {
          name = decodeURIComponent(commonsFile)
        } catch {
          // 깨진 %는 그대로 비교한다
        }
        need(SHA1.test(c.file_sha1 ?? ''), '원본 sha1(file_sha1) 없음')
        need(/^https:\/\/upload\.wikimedia\.org\//.test(c.file_url ?? ''), `file_url이 Commons 원본 주소가 아님: ${c.file_url}`)
        need(c.subject === name.replace(/_/g, ' '), `작품 제목(${c.subject})이 원본 페이지의 파일(${name.replace(/_/g, ' ')})과 다름`)
        let urlName = (c.file_url ?? '').split('?')[0].split('/').pop() ?? ''
        try {
          urlName = decodeURIComponent(urlName)
        } catch {
          // 깨진 %는 그대로 비교한다
        }
        need(urlName.replace(/_/g, ' ') === name.replace(/_/g, ' '), `file_url의 파일(${urlName})이 원본 페이지의 파일(${name})과 다름`)
        // 한 원본을 두 동의 사진으로 쓰지 않는다(파일 이름이나 원본 sha1이 겹치면 실패).
        const keys = [`파일 ${name.replace(/_/g, ' ')}`, SHA1.test(c.file_sha1 ?? '') && `sha1 ${c.file_sha1}`].filter(Boolean)
        const dup = keys.map((k) => originals.get(k)).find(Boolean)
        need(!dup, `${dup}와 같은 원본을 씀`)
        for (const k of keys) originals.set(k, slot)
      }
    }
    expected.set(`${kind}/${code}.webp`, { slot, size: SIZES[kind].hero, sha1: c.webp_sha1 })
    expected.set(`${kind}/${code}-thumb.webp`, { slot, size: SIZES[kind].thumb, sha1: c.thumb_sha1 })
  }

  for (const f of files) {
    const want = expected.get(f.path)
    if (!want) {
      problems.push(`${f.path}: 받은 사진 항목(downloaded)이 없는 파일`)
      continue
    }
    expected.delete(f.path)
    if (!f.size || f.size[0] !== want.size[0] || f.size[1] !== want.size[1])
      problems.push(`${f.path}: 크기 ${f.size ? f.size.join('×') : 'WebP 아님'}, ${want.size.join('×')}이어야 함`)
    if (f.sha1 !== want.sha1) problems.push(`${f.path}: 파일이 ${want.slot} 항목의 sha1과 다름(다른 사진으로 바뀜)`)
  }
  for (const [path, { slot }] of expected) problems.push(`${slot}: 파일 없음(public/media/${path})`)
  return problems
}
