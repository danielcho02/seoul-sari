// 고른 사진을 저장소에 넣고 credits.json에 적는다. 적기 직전에 Commons 파일 페이지를 다시 읽어 위키텍스트의 라이선스 틀까지 판정한다
// (license.mjs의 pageVerdict: NC·ND 틀, PD-US, Korea.net, 찍힌 대상과 사진의 라이선스가 따로 있는 경우, Flickr 검토 통과 여부).
// usage: node scripts/photos/apply.mjs --out <dir> --picks <picks.json> --reviewer "claude 시각 확인" [--date 2026-11-07]
// - 변환 결과는 <out>/converted/에 있다(convert.py). 판정을 모두 통과한 동만 public/media/dong/으로 옮긴다.
//   그래서 거절된 동은 저장소의 사진도 credits.json 항목도 바뀌지 않는다(예전 사진과 예전 출처가 그대로 짝을 이룬다).
// - 옮기기 전에 확인한다: 변환 기록의 title = pick.title, 변환 기록의 원본 sha1 = 지금 Commons 파일의 sha1,
//   변환 파일의 sha1 = 변환 기록. 옮긴 뒤 사진·작은 사진의 sha1을 항목에 적는다(check:credits가 파일과 대조).
// - 읽은 틀과 경고(NoFoP 등)는 <out>/recheck/<adm>.json에 남긴다(검수표에 보인다).
// - reviewer는 사실대로 적는다. 사람 확인 전에는 "claude 시각 확인"처럼 쓴다.
// - 공공누리 사진은 이 스크립트로 적지 않는다. 사람이 원본 페이지에서 받고 credits.json 항목을 직접 쓴다(check:credits가 검사).
import { createHash } from 'node:crypto'
import { copyFileSync, existsSync, mkdirSync, readFileSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import { ADM, arg, commons, CREDITS, DONG_DIR, dongs, outsideRepo, sleep } from './common.mjs'
import { licenceTemplates, pageVerdict, templatesOf } from './license.mjs'
import { authorOf, authorPlaceholder } from './safe.mjs'

const out = outsideRepo(arg('out'))
const picks = JSON.parse(readFileSync(arg('picks'), 'utf8'))
const reviewer = arg('reviewer')
// 기본은 오늘(이 PC 시각, YYYY-MM-DD).
const date = arg('date', new Date().toLocaleDateString('sv-SE'))
if (!reviewer) throw new Error('--reviewer를 주세요(누가 확인했는지 사실대로).')
const NAMES = new Map(dongs().map((d) => [d.adm_cd10, d.name]))
const REVIEW_TEMPLATE = /^\{\{\s*(flickreviewr|flickrreview|licen[cs]e ?review|user:flickr upload bot|licensed-fop|nofop)/i
const readJson = (p) => (existsSync(p) ? JSON.parse(readFileSync(p, 'utf8')) : null)
const sha1 = (path) => createHash('sha1').update(readFileSync(path)).digest('hex')

async function reread(title) {
  const res = await commons({
    action: 'query',
    titles: title,
    prop: 'imageinfo|revisions',
    iiprop: 'url|sha1|extmetadata',
    iiextmetadatafilter: 'LicenseShortName|License|LicenseUrl|UsageTerms|Artist|Attribution',
    rvprop: 'content|ids',
    rvslots: 'main',
  })
  const page = res.query.pages[0]
  if (page.missing) throw new Error('파일이 지워졌음')
  const meta = Object.fromEntries(Object.entries(page.imageinfo[0].extmetadata ?? {}).map(([k, v]) => [k, String(v.value ?? '')]))
  return { page, meta, wikitext: page.revisions[0].slots.main.content, revid: page.revisions[0].revid }
}

// 실제로 한 손질만 적는다: 원본이 이미 16:10이면 자르지 않았고, 자른 가로가 960이면 줄이지 않았다.
function editsOf({ focus: [fx, fy], crop, source }) {
  const cut = !source || crop[0] !== source[0] || crop[1] !== source[1]
  return [cut && `16:10 ${fx === 0.5 && fy === 0.5 ? '가운데 맞춤 ' : ''}자르기`, crop[0] > 960 && '960×600 축소', 'WebP 변환'].filter(Boolean).join(', ')
}

const credits = JSON.parse(readFileSync(CREDITS, 'utf8'))
mkdirSync(join(out, 'recheck'), { recursive: true })
mkdirSync(DONG_DIR, { recursive: true })
let written = 0
for (const [adm, pick] of Object.entries(picks)) {
  if (!ADM.test(adm)) throw new Error(`행정동 코드가 아님: ${adm}`)
  if (!pick) continue
  const skip = (why) => console.error(`${adm} ${NAMES.get(adm)}: 적지 않음 — ${why}`)
  const c = readJson(join(out, 'candidates', `${adm}.json`))?.candidates.find((x) => x.title === pick.title)
  if (!c) {
    skip(`후보 목록에 없는 파일 ${pick.title}`)
    continue
  }
  if (c.sources.includes('manual')) {
    skip('공공누리 후보 — 원본 페이지 확인 내용을 사람이 credits.json에 직접 적는다')
    continue
  }
  const staged = { hero: join(out, 'converted', `${adm}.webp`), thumb: join(out, 'converted', `${adm}-thumb.webp`) }
  const converted = readJson(join(out, 'converted', `${adm}.json`))
  if (converted?.title !== pick.title || !existsSync(staged.hero) || !existsSync(staged.thumb)) {
    skip(`변환 결과가 고른 파일에서 나온 것이 아님(변환 기록: ${converted?.title ?? '없음'}) — fetch·convert 먼저`)
    continue
  }
  if (sha1(staged.hero) !== converted.hero_sha1 || sha1(staged.thumb) !== converted.thumb_sha1) {
    skip('변환 파일이 변환 기록과 다름 — convert 다시')
    continue
  }
  const { page, meta, wikitext, revid } = await reread(c.title)
  const verdict = pageVerdict({ meta, wikitext, pick })
  const shown = templatesOf(wikitext).filter((t) => REVIEW_TEMPLATE.test(t))
  writeFileSync(
    join(out, 'recheck', `${adm}.json`),
    JSON.stringify({ title: c.title, revision_id: revid, templates: [...licenceTemplates(wikitext), ...shown], verdict, checked_at: date }, null, 1),
  )
  if (!verdict.ok) {
    skip(verdict.reason)
    continue
  }
  if (page.imageinfo[0].sha1 !== converted.raw_sha1) {
    skip('Commons 파일이 받은 뒤 바뀌었음(sha1 다름) — 다시 받아 확인할 것')
    continue
  }
  const author = authorOf(meta)
  if (!author || authorPlaceholder(author)) {
    skip(author ? `저작자 표시에 빈칸이 남아 있음(${author}) — 사람이 원본 페이지를 보고 채울 것` : '저작자 표시가 비어 있음')
    continue
  }
  copyFileSync(staged.hero, join(DONG_DIR, `${adm}.webp`))
  copyFileSync(staged.thumb, join(DONG_DIR, `${adm}-thumb.webp`))
  credits.slots[`dong/${adm}`] = {
    label: NAMES.get(adm),
    downloaded: true,
    adm_cd10: adm,
    source_page: page.imageinfo[0].descriptionurl,
    // Commons가 붙이는 추적용 ?utm_… 꼬리는 뗀다.
    file_url: page.imageinfo[0].url.split('?')[0],
    file_sha1: converted.raw_sha1,
    webp_sha1: sha1(join(DONG_DIR, `${adm}.webp`)),
    thumb_sha1: sha1(join(DONG_DIR, `${adm}-thumb.webp`)),
    author,
    license: verdict.licence,
    license_url: verdict.licenceUrl,
    subject: c.title.replace(/^File:/, ''),
    edited: editsOf(converted),
    revision_id: String(revid),
    checked_at: date,
    reviewer,
    ...(pick.flickr_checked ? { flickr_checked: pick.flickr_checked } : {}),
  }
  written++
  await sleep(200)
}

// 동 슬롯은 코드 순으로 둔다(차이를 읽기 쉽게).
const entries = Object.entries(credits.slots)
const dong = entries.filter(([k]) => k.startsWith('dong/')).sort(([a], [b]) => (a < b ? -1 : 1))
credits.slots = Object.fromEntries([...entries.filter(([k]) => !k.startsWith('dong/')), ...dong])
writeFileSync(CREDITS, `${JSON.stringify(credits, null, 2)}\n`)
console.log(`credits.json에 동 사진 ${written}장을 적었습니다.`)
