// 고른 사진을 저장소에 넣고 credits.json에 적는다. 적기 직전에 Commons 파일 페이지를 다시 읽어 위키텍스트의 라이선스 틀과
// 실제로 쓰인 틀 이름(prop=templates, 넘겨주기가 풀린 이름)까지 판정한다(license.mjs의 pageVerdict).
// usage: node scripts/photos/apply.mjs --out <dir> --picks <picks.json> --reviewer "claude 시각 확인" [--date 2026-11-07]
// - 변환 결과는 <out>/converted/에 있다(convert.py). 판정을 모두 통과한 동만 public/media/dong/으로 옮긴다.
//   거절된 동은 저장소의 사진도 credits.json 항목도 바뀌지 않는다. 한 동에서 오류가 나도 그 동만 건너뛴다.
//   사진은 임시 이름(.tmp)으로 복사한 뒤 credits.json을 쓰고 나서 이름을 바꾼다. 그 사이에 멈추면 .tmp 파일이 남아
//   check:credits가 '항목이 없는 파일'로 잡는다(사진만 바뀌고 출처가 그대로인 채로 지나가지 않게).
// - 옮기기 전 확인(provenance.mjs): 변환 기록의 title = pick.title, 변환 파일 sha1 = 변환 기록,
//   변환 기록의 원본 sha1 = 지금 Commons 파일의 sha1. 파일 이름이 바뀌어 넘겨주기가 되었으면 거절한다.
// - 읽은 틀과 경고(NoFoP 등)는 <out>/recheck/<adm>.json에 남긴다(검수표에 보인다).
// - reviewer는 사실대로 적는다. 사람 확인 전에는 "claude 시각 확인"처럼 쓴다. 날짜는 서울 날짜.
// - 공공누리 사진은 이 스크립트로 적지 않는다. 사람이 원본 페이지에서 받고 credits.json 항목을 직접 쓴다(check:credits가 검사).
import { createHash } from 'node:crypto'
import { copyFileSync, existsSync, mkdirSync, readFileSync, renameSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import { ADM, arg, commons, CREDITS, DONG_DIR, dongs, outsideRepo, sleep } from './common.mjs'
import { licenceTemplates, pageVerdict, templatesOf } from './license.mjs'
import { creditEntry } from './entry.mjs'
import { stagedProblem } from './provenance.mjs'
import { authorOf, authorPlaceholder, seoulDate } from './safe.mjs'

const out = outsideRepo(arg('out'))
const picks = JSON.parse(readFileSync(arg('picks'), 'utf8'))
const reviewer = arg('reviewer')
const date = arg('date', seoulDate())
if (!reviewer) throw new Error('--reviewer를 주세요(누가 확인했는지 사실대로).')
const NAMES = new Map(dongs().map((d) => [d.adm_cd10, d.name]))
const REVIEW_TEMPLATE = /^\{\{\s*(flickreviewr|flickrreview|licen[cs]e ?review|user:flickr upload bot|licensed-fop|licensed-pd-art|nofop)/i
const readJson = (p) => (existsSync(p) ? JSON.parse(readFileSync(p, 'utf8')) : null)
const sha1 = (path) => (existsSync(path) ? createHash('sha1').update(readFileSync(path)).digest('hex') : null)

async function reread(title) {
  const res = await commons({
    action: 'query',
    titles: title,
    redirects: '1',
    prop: 'imageinfo|revisions|templates|categories',
    iiprop: 'url|sha1|extmetadata',
    iiextmetadatafilter: 'LicenseShortName|License|LicenseUrl|UsageTerms|Artist|Attribution',
    rvprop: 'content|ids',
    rvslots: 'main',
    tlnamespace: '10',
    tllimit: 'max',
    cllimit: 'max',
  })
  const page = res.query.pages[0]
  if (page.missing) return { problem: '파일이 지워졌음' }
  // 넘겨주기를 따라갔거나 제목이 다르면 이름이 바뀐 것이다. 새 이름으로 다시 모아 사람이 보게 한다.
  if (page.title !== title) return { problem: `파일 이름이 바뀜(${title} → ${page.title}) — 새 이름으로 다시 모을 것` }
  const meta = Object.fromEntries(Object.entries(page.imageinfo[0].extmetadata ?? {}).map(([k, v]) => [k, String(v.value ?? '')]))
  return { page, meta, wikitext: page.revisions[0].slots.main.content, revid: page.revisions[0].revid, transcluded: (page.templates ?? []).map((t) => t.title), categories: (page.categories ?? []).map((t) => t.title) }
}

const credits = JSON.parse(readFileSync(CREDITS, 'utf8'))
// 동 슬롯은 코드 순으로 둔다(차이를 읽기 쉽게).
function saveCredits() {
  const entries = Object.entries(credits.slots)
  const dong = entries.filter(([k]) => k.startsWith('dong/')).sort(([a], [b]) => (a < b ? -1 : 1))
  credits.slots = Object.fromEntries([...entries.filter(([k]) => !k.startsWith('dong/')), ...dong])
  writeFileSync(CREDITS, `${JSON.stringify(credits, null, 2)}\n`)
}

async function applyOne(adm, pick) {
  const c = readJson(join(out, 'candidates', `${adm}.json`))?.candidates.find((x) => x.title === pick.title)
  if (!c) return `후보 목록에 없는 파일 ${pick.title}`
  if (c.sources.includes('manual')) return '공공누리 후보 — 원본 페이지 확인 내용을 사람이 credits.json에 직접 적는다'
  const staged = { hero: join(out, 'converted', `${adm}.webp`), thumb: join(out, 'converted', `${adm}-thumb.webp`) }
  const converted = readJson(join(out, 'converted', `${adm}.json`))
  const before = stagedProblem({ pick, converted, staged: { hero: sha1(staged.hero), thumb: sha1(staged.thumb) }, commonsSha1: converted?.raw_sha1 })
  if (before) return before
  const r = await reread(c.title)
  if (r.problem) return r.problem
  const { page, meta, wikitext, revid, transcluded, categories } = r
  const verdict = pageVerdict({ meta, wikitext, pick, transcluded, categories })
  const shown = templatesOf(wikitext).filter((t) => REVIEW_TEMPLATE.test(t))
  writeFileSync(
    join(out, 'recheck', `${adm}.json`),
    JSON.stringify({ title: c.title, revision_id: revid, templates: [...licenceTemplates(wikitext), ...shown], verdict, checked_at: date }, null, 1),
  )
  if (!verdict.ok) return verdict.reason
  const after = stagedProblem({ pick, converted, staged: { hero: sha1(staged.hero), thumb: sha1(staged.thumb) }, commonsSha1: page.imageinfo[0].sha1 })
  if (after) return after
  const author = authorOf(meta)
  if (!author || authorPlaceholder(author)) return author ? `저작자 표시에 빈칸이 남아 있음(${author}) — 사람이 원본 페이지를 보고 채울 것` : '저작자 표시가 비어 있음'

  const dest = { hero: join(DONG_DIR, `${adm}.webp`), thumb: join(DONG_DIR, `${adm}-thumb.webp`) }
  copyFileSync(staged.hero, `${dest.hero}.tmp`)
  copyFileSync(staged.thumb, `${dest.thumb}.tmp`)
  credits.slots[`dong/${adm}`] = creditEntry({
    adm,
    name: NAMES.get(adm),
    title: c.title,
    page: page.imageinfo[0],
    verdict,
    author,
    converted,
    webp: { hero: sha1(`${dest.hero}.tmp`), thumb: sha1(`${dest.thumb}.tmp`) },
    revid,
    date,
    reviewer,
    pick,
  })
  saveCredits()
  renameSync(`${dest.hero}.tmp`, dest.hero)
  renameSync(`${dest.thumb}.tmp`, dest.thumb)
  return null
}

mkdirSync(join(out, 'recheck'), { recursive: true })
mkdirSync(DONG_DIR, { recursive: true })
let written = 0
for (const [adm, pick] of Object.entries(picks)) {
  if (!ADM.test(adm)) throw new Error(`행정동 코드가 아님: ${adm}`)
  if (!pick) continue
  let problem
  try {
    problem = await applyOne(adm, pick)
  } catch (e) {
    problem = `오류로 건너뜀: ${e.message}`
  }
  if (problem) console.error(`${adm} ${NAMES.get(adm)}: 적지 않음 — ${problem}`)
  else written++
  await sleep(200)
}
console.log(`credits.json에 동 사진 ${written}장을 적었습니다.`)
