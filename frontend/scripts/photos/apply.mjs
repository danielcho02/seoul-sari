// 고른 사진을 credits.json에 적는다. 적기 직전에 원본 페이지를 다시 읽는다(LicenseShortName만 믿지 않는다).
// usage: node scripts/photos/apply.mjs --out <dir> --picks <picks.json> --reviewer "claude 시각 확인" [--date 2026-11-07]
// - 파일 페이지 위키텍스트의 라이선스 틀({{self|…}}, {{cc-by-sa-4.0}}, {{flickrreview|…}} 등)을 <out>/recheck/<adm>.json에 남긴다.
// - Flickr에서 옮긴 파일은 검토 틀(flickrreview·LicenseReview)이 없으면 적지 않는다. 사람이 Flickr 원 라이선스를 봤다면
//   picks에 "flickr_checked": "<확인 내용>"을 적는다.
// - reviewer는 사실대로 적는다. 사람 확인 전에는 "claude 시각 확인"처럼 쓴다.
import { existsSync, mkdirSync, readFileSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import { ADM, arg, commons, CREDITS, DONG_DIR, dongs, outsideRepo, plainText, sleep } from './common.mjs'
import { licenceVerdict } from './license.mjs'

const out = outsideRepo(arg('out'))
const picks = JSON.parse(readFileSync(arg('picks'), 'utf8'))
const reviewer = arg('reviewer')
// 기본은 오늘(이 PC 시각, YYYY-MM-DD).
const date = arg('date', new Date().toLocaleDateString('sv-SE'))
if (!reviewer) throw new Error('--reviewer를 주세요(누가 확인했는지 사실대로).')
const NAMES = new Map(dongs().map((d) => [d.adm_cd10, d.name]))
const LICENCE_TEMPLATE = /^(self|cc|pd|kogl|flickrreview|licen[cs]e ?review|gfdl|attribution|copyrighted free use|no restrictions)/i

async function reread(title) {
  const res = await commons({
    action: 'query',
    titles: title,
    prop: 'imageinfo|info|revisions',
    iiprop: 'url|extmetadata',
    iiextmetadatafilter: 'LicenseShortName|License|LicenseUrl|UsageTerms|Artist',
    rvprop: 'content|ids',
    rvslots: 'main',
  })
  const page = res.query.pages[0]
  if (page.missing) throw new Error('파일이 지워졌음')
  const meta = Object.fromEntries(Object.entries(page.imageinfo[0].extmetadata ?? {}).map(([k, v]) => [k, String(v.value ?? '')]))
  const wikitext = page.revisions[0].slots.main.content
  const templates = [...wikitext.matchAll(/\{\{([^{}|]+)(\|[^{}]*)?\}\}/g)].map((m) => m[0]).filter((t) => LICENCE_TEMPLATE.test(t.slice(2).trim()))
  return { page, meta, templates }
}

const credits = JSON.parse(readFileSync(CREDITS, 'utf8'))
mkdirSync(join(out, 'recheck'), { recursive: true })
let written = 0
for (const [adm, pick] of Object.entries(picks)) {
  if (!ADM.test(adm)) throw new Error(`행정동 코드가 아님: ${adm}`)
  if (!pick) continue
  const skip = (why) => console.error(`${adm} ${NAMES.get(adm)}: 적지 않음 — ${why}`)
  if (!existsSync(join(DONG_DIR, `${adm}.webp`))) {
    skip('변환한 파일 없음(convert.py 먼저)')
    continue
  }
  const c = JSON.parse(readFileSync(join(out, 'candidates', `${adm}.json`), 'utf8')).candidates.find((x) => x.title === pick.title)
  if (!c) {
    skip(`후보 목록에 없는 파일 ${pick.title}`)
    continue
  }
  if (c.sources.includes('manual')) {
    skip('공공누리 수동 후보는 아직 자동 기록하지 않음(원본 페이지 확인 내용을 사람이 적는다)')
    continue
  }
  const { page, meta, templates } = await reread(c.title)
  const verdict = licenceVerdict({ shortName: meta.LicenseShortName, license: meta.License, usageTerms: meta.UsageTerms })
  writeFileSync(join(out, 'recheck', `${adm}.json`), JSON.stringify({ title: c.title, revision_id: page.lastrevid, templates, verdict, checked_at: date }, null, 1))
  if (!verdict.ok) {
    skip(`다시 읽은 라이선스가 맞지 않음: ${verdict.reason}`)
    continue
  }
  if (c.flickr && !templates.some((t) => /flickrreview|licen[cs]e ?review/i.test(t)) && !pick.flickr_checked) {
    skip('Flickr에서 옮긴 파일인데 라이선스 검토 틀이 없음(Flickr 원 라이선스를 확인하고 flickr_checked를 적을 것)')
    continue
  }
  const author = plainText(meta.Artist)
  if (!author) {
    skip('저작자 표시가 비어 있음')
    continue
  }
  credits.slots[`dong/${adm}`] = {
    label: NAMES.get(adm),
    downloaded: true,
    adm_cd10: adm,
    source_page: page.imageinfo[0].descriptionurl,
    // Commons가 붙이는 추적용 ?utm_… 꼬리는 뗀다.
    file_url: page.imageinfo[0].url.split('?')[0],
    author,
    license: meta.LicenseShortName,
    license_url: meta.LicenseUrl || null,
    subject: c.title.replace(/^File:/, ''),
    edited: pick.focus ? '16:10 자르기, WebP 변환' : '16:10 가운데 맞춤 자르기, WebP 변환',
    revision_id: String(page.lastrevid),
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
