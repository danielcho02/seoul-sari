// 동마다 사진 후보를 모은다(읽기 전용, 파일은 받지 않는다). 결과: <out>/candidates/<adm_cd10>.json
// usage: node scripts/photos/collect.mjs --gu 11110,11140 --out <저장소 밖 폴더> [--force]
// 찾는 순서(plan): ① Wikidata 동 항목의 대표 이미지(P18) ② 그 항목의 Commons 분류(P373)
//   ③ Commons 좌표 검색(원으로 묻고 동 경계 안만) ④ 공공누리 제1유형 — 공식 API가 없어(2026-11-06 확인) 사람이
//   원본 페이지에서 유형을 확인해 <out>/manual.json에 적는다: { "<adm_cd10>": [{ source_page, author, license, license_url, title }] }
// Wikidata 동 항목에는 행정동 코드 속성이 없다(서울 동 항목 742개 조사, 2026-11-06). 그래서 구 이름·동 이름(표기 차이만 없앰)·
// 좌표(P625가 동 경계 안)가 모두 맞을 때만 그 항목으로 본다. 좌표가 없는 항목은 쓰지 않는다.
import { existsSync, mkdirSync, readFileSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import { arg, commons, dongs, outsideRepo, plainText, sameName, sleep, sparql } from './common.mjs'
import { circleFor, inside } from './geo.mjs'
import { licenceVerdict } from './license.mjs'

const out = outsideRepo(arg('out'))
const guList = (arg('gu') ?? '').split(',').filter(Boolean)
if (!guList.length || guList.some((g) => !/^\d{5}$/.test(g))) throw new Error('--gu 11110,11140 처럼 5자리 구 코드를 주세요.')
const force = process.argv.includes('--force')
mkdirSync(join(out, 'candidates'), { recursive: true })

const PHOTO = /\.(jpe?g|png|webp|tiff?)$/i
const MIN = { long: 960, short: 600 } // 16:10으로 잘라 960×600을 만들 수 있는 크기
const PRIORITY = { manual: 0, 'wikidata-p18': 1, 'commons-category': 2, 'commons-geo': 3 }

async function wikidataDongs() {
  const cache = join(out, 'wikidata.json')
  if (existsSync(cache)) return JSON.parse(readFileSync(cache, 'utf8'))
  const rows = await sparql(`SELECT ?item ?label ?guLabel ?coord ?image ?cat WHERE {
    ?item wdt:P31 wd:Q490329; wdt:P131 ?gu. ?gu wdt:P131 wd:Q8684.
    ?item rdfs:label ?label FILTER(LANG(?label) = "ko")
    ?gu rdfs:label ?guLabel FILTER(LANG(?guLabel) = "ko")
    OPTIONAL { ?item wdt:P625 ?coord } OPTIONAL { ?item wdt:P18 ?image } OPTIONAL { ?item wdt:P373 ?cat } }`)
  const items = rows.map((r) => ({
    id: r.item.value.split('/').pop(),
    label: r.label.value,
    gu: r.guLabel.value,
    coord: r.coord ? r.coord.value.match(/Point\(([-\d.]+) ([-\d.]+)\)/).slice(1).map(Number) : null,
    image: r.image ? `File:${decodeURIComponent(r.image.value.split('/').pop()).replace(/_/g, ' ')}` : null,
    cat: r.cat?.value ?? null,
  }))
  writeFileSync(cache, JSON.stringify(items, null, 1))
  return items
}

async function categoryFiles(cat) {
  const res = await commons({ action: 'query', list: 'categorymembers', cmtitle: `Category:${cat}`, cmtype: 'file', cmlimit: '500' })
  return (res.query?.categorymembers ?? []).map((m) => m.title)
}

async function geoFiles(geometry) {
  const { lat, lng, radius } = circleFor(geometry)
  const res = await commons({ action: 'query', list: 'geosearch', gscoord: `${lat}|${lng}`, gsradius: String(radius), gsnamespace: '6', gslimit: '500' })
  const all = res.query?.geosearch ?? []
  return { titles: all.filter((h) => inside([h.lon, h.lat], geometry)).map((h) => h.title), capped: all.length === 500 }
}

// 파일 정보(라이선스·저작자·크기·판)를 50개씩 묻는다.
async function fileInfo(titles) {
  const pages = []
  for (let i = 0; i < titles.length; i += 50) {
    const res = await commons({
      action: 'query',
      titles: titles.slice(i, i + 50).join('|'),
      prop: 'imageinfo|info',
      iiprop: 'url|size|mime|extmetadata',
      iiurlwidth: '480',
      iiextmetadatafilter: 'LicenseShortName|License|LicenseUrl|UsageTerms|Artist|Credit|Restrictions|DateTimeOriginal',
    })
    pages.push(...(res.query?.pages ?? []))
    await sleep(150)
  }
  return pages
}

function toCandidate(page, sources) {
  const ii = page.imageinfo?.[0]
  if (!ii) return { rejected: '파일 정보 없음' }
  const meta = Object.fromEntries(Object.entries(ii.extmetadata ?? {}).map(([k, v]) => [k, String(v.value ?? '')]))
  const verdict = licenceVerdict({ shortName: meta.LicenseShortName, license: meta.License, usageTerms: meta.UsageTerms })
  if (!verdict.ok) return { rejected: verdict.reason }
  if (Math.max(ii.width, ii.height) < MIN.long || Math.min(ii.width, ii.height) < MIN.short) return { rejected: '크기 작음' }
  return {
    candidate: {
      title: page.title,
      sources,
      source_page: ii.descriptionurl,
      file_url: ii.url.split('?')[0],
      thumb_url: ii.thumburl,
      width: ii.width,
      height: ii.height,
      mime: ii.mime,
      license: meta.LicenseShortName,
      license_url: meta.LicenseUrl || null,
      author: plainText(meta.Artist),
      credit: plainText(meta.Credit),
      restrictions: meta.Restrictions || null,
      date: plainText(meta.DateTimeOriginal) || null,
      // Flickr에서 옮긴 파일은 Flickr 원 라이선스를 따로 확인해야 한다(무단 재업로드 주의).
      flickr: /flickr\.com/i.test(`${meta.Credit} ${meta.Artist}`),
      revision_id: page.lastrevid ? String(page.lastrevid) : null,
    },
  }
}

const manual = existsSync(join(out, 'manual.json')) ? JSON.parse(readFileSync(join(out, 'manual.json'), 'utf8')) : {}
const wd = await wikidataDongs()
const targets = dongs().filter((d) => guList.includes(d.adm_cd10.slice(0, 5)))

for (const d of targets) {
  const file = join(out, 'candidates', `${d.adm_cd10}.json`)
  if (existsSync(file) && !force) continue
  const [guName, dongName] = d.name.split(' ')
  const items = wd.filter((w) => w.gu === guName && sameName(w.label, dongName) && w.coord && inside(w.coord, d.geometry))
  const found = new Map() // title → 출처들
  const add = (titles, source) => titles.filter((t) => PHOTO.test(t)).forEach((t) => found.set(t, [...(found.get(t) ?? []), source]))
  add(items.flatMap((w) => (w.image ? [w.image] : [])), 'wikidata-p18')
  for (const cat of new Set(items.flatMap((w) => (w.cat ? [w.cat] : [])))) add(await categoryFiles(cat), 'commons-category')
  const geo = await geoFiles(d.geometry)
  add(geo.titles, 'commons-geo')

  const rejected = {}
  const candidates = []
  for (const page of await fileInfo([...found.keys()])) {
    const r = toCandidate(page, found.get(page.title) ?? [])
    if (r.candidate) candidates.push(r.candidate)
    else rejected[r.rejected] = (rejected[r.rejected] ?? 0) + 1
  }
  for (const m of manual[d.adm_cd10] ?? []) {
    const verdict = licenceVerdict({ shortName: m.license })
    if (verdict.ok) candidates.push({ ...m, sources: ['manual'] })
    else rejected[verdict.reason] = (rejected[verdict.reason] ?? 0) + 1
  }
  const rank = (c) => Math.min(...c.sources.map((s) => PRIORITY[s]))
  candidates.sort((a, b) => rank(a) - rank(b) || (b.width ?? 0) * (b.height ?? 0) - (a.width ?? 0) * (a.height ?? 0))

  const record = {
    adm_cd10: d.adm_cd10,
    name: d.name,
    checked: { wikidata_items: items.map((w) => w.id), categories: items.flatMap((w) => w.cat ?? []), geo_in_polygon: geo.titles.length, geo_capped: geo.capped, manual: (manual[d.adm_cd10] ?? []).length },
    rejected,
    candidates,
  }
  writeFileSync(file, JSON.stringify(record, null, 1))
  console.log(`${d.name}: 후보 ${candidates.length} (wikidata ${items.length}, 경계 안 ${geo.titles.length}${geo.capped ? '+' : ''})`)
  await sleep(150)
}
