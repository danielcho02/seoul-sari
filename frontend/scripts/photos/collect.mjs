// 동마다 사진 후보를 모은다(읽기 전용, 파일은 받지 않는다). 결과: <out>/candidates/<adm_cd10>.json
// usage: node scripts/photos/collect.mjs --gu 11110,11140 --out <저장소 밖 폴더> [--force]
// 찾는 순서(plan): ① Wikidata 동 항목의 대표 이미지(P18) ② 그 항목의 Commons 분류(P373)
//   ③ Commons 좌표 검색(원으로 묻고 동 경계 안만) ④ 공공누리 제1유형 — 동 단위로 찾을 수 있는 공식 검색 API를 찾지 못해(2026-11-06) 사람이
//   원본 페이지에서 유형을 확인해 <out>/manual.json에 적는다: { "<adm_cd10>": [{ source_page, author, license, license_url, title }] }
//   (credits.json에 적을 때 작품 제목은 subject 칸에 둔다. check:credits가 Commons가 아닌 출처에 요구한다.)
// ⑤ 사람이 Commons 검색 등으로 찾은 파일: <out>/extra.json { "<adm_cd10>": ["File:…"] }. 위치는 사람이 확인한 것만 넣는다
//   (같은 라이선스·크기 거르기를 거친다).
// Wikidata에는 한국행정구역분류 속성(P14697)이 있지만 서울 동 항목(742개, 2026-11-06 조사)에는 거의 쓰이지 않았고,
// 행정동 코드(adm_cd10)와 체계도 다르다. 그래서 구 이름·동 이름(표기 차이만 없앰)·좌표(P625가 동 경계 안)가
// 모두 맞을 때만 그 항목으로 본다. 좌표가 없는 항목은 쓰지 않는다.
// --force로 다시 모으면 후보 순서가 바뀔 수 있어 그 동의 작은 사진·한 장 모음을 지운다(번호가 어긋나지 않게).
import { existsSync, mkdirSync, readFileSync, rmSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import { arg, commons, dongs, fileInfoQuery, outsideRepo, plainText, sameName, sleep, sparql } from './common.mjs'
import { circleFor, inside, locationOf } from './geo.mjs'
import { licenceVerdict } from './license.mjs'
import { authorOf, fileTitle } from './safe.mjs'

const out = outsideRepo(arg('out'))
const guList = (arg('gu') ?? '').split(',').filter(Boolean)
if (!guList.length || guList.some((g) => !/^\d{5}$/.test(g))) throw new Error('--gu 11110,11140 처럼 5자리 구 코드를 주세요.')
const force = process.argv.includes('--force')
mkdirSync(join(out, 'candidates'), { recursive: true })

const PHOTO = /\.(jpe?g|png|webp|tiff?)$/i
// 16:10으로 잘랐을 때 가로가 960 이상이어야 960×600을 키우지 않고 만든다(세로 사진도 같은 식).
const RATIO = 16 / 10
const MIN_CROP_WIDTH = 960
const croppable = (w, h) => Math.min(w, h * RATIO) >= MIN_CROP_WIDTH
const MAX_CATEGORY_FILES = 2000
const PRIORITY = { manual: 0, 'wikidata-p18': 1, 'commons-category': 2, 'commons-geo': 3, 'commons-search': 4 }

async function wikidataDongs() {
  const cache = join(out, 'wikidata.json')
  if (existsSync(cache)) return JSON.parse(readFileSync(cache, 'utf8'))
  const rows = await sparql(`SELECT ?item ?label ?guLabel ?coord ?image ?cat ?siteName WHERE {
    ?item wdt:P31 wd:Q490329; wdt:P131 ?gu. ?gu wdt:P131 wd:Q8684.
    ?item rdfs:label ?label FILTER(LANG(?label) = "ko")
    ?gu rdfs:label ?guLabel FILTER(LANG(?guLabel) = "ko")
    OPTIONAL { ?item wdt:P625 ?coord } OPTIONAL { ?item wdt:P18 ?image } OPTIONAL { ?item wdt:P373 ?cat }
    OPTIONAL { ?site schema:about ?item; schema:isPartOf <https://commons.wikimedia.org/>; schema:name ?siteName } }`)
  const items = rows.map((r) => ({
    id: r.item.value.split('/').pop(),
    label: r.label.value,
    gu: r.guLabel.value,
    coord: r.coord ? r.coord.value.match(/Point\(([-\d.]+) ([-\d.]+)\)/).slice(1).map(Number) : null,
    image: r.image ? `File:${decodeURIComponent(r.image.value.split('/').pop()).replace(/_/g, ' ')}` : null,
    // Commons 분류는 P373, 없으면 Commons 사이트 링크(Category:…)에서 얻는다.
    cat: r.cat?.value ?? (r.siteName?.value.startsWith('Category:') ? r.siteName.value.slice('Category:'.length) : null),
  }))
  writeFileSync(cache, JSON.stringify(items, null, 1))
  return items
}

// 분류의 파일을 500개씩 끝까지 받는다(상한을 넘으면 truncated로 알린다).
async function categoryFiles(cat) {
  const titles = []
  let cont = {}
  do {
    const res = await commons({ action: 'query', list: 'categorymembers', cmtitle: `Category:${cat}`, cmtype: 'file', cmlimit: '500', ...cont })
    titles.push(...(res.query?.categorymembers ?? []).map((m) => m.title))
    cont = res.continue?.cmcontinue ? { cmcontinue: res.continue.cmcontinue } : {}
    await sleep(150)
  } while (cont.cmcontinue && titles.length < MAX_CATEGORY_FILES)
  return { titles, truncated: Boolean(cont.cmcontinue) }
}

async function geoFiles(geometry) {
  const { lat, lng, radius } = circleFor(geometry)
  const res = await commons({ action: 'query', list: 'geosearch', gscoord: `${lat}|${lng}`, gsradius: String(radius), gsnamespace: '6', gslimit: '500' })
  const all = res.query?.geosearch ?? []
  return { titles: all.filter((h) => inside([h.lon, h.lat], geometry)).map((h) => h.title), capped: all.length === 500 }
}

// 파일 정보(라이선스·저작자·크기·판)를 50개씩 묻는다.
async function fileInfo(titles, size = 50) {
  const pages = []
  for (let i = 0; i < titles.length; i += size) {
    const chunk = titles.slice(i, i + size)
    const res = await commons(fileInfoQuery(chunk))
    // 한 번에 다 오지 않았으면(응답 크기 한도로 좌표·파일 정보가 잘림) 반으로 나눠 다시 묻는다.
    // 한 장도 잘리면 빠진 정보로 판정하지 않고 멈춘다.
    if (res.continue && chunk.length > 1) {
      pages.push(...(await fileInfo(chunk, Math.ceil(chunk.length / 2))))
      continue
    }
    // 한 장만 물으면 Commons가 옛 판이 더 있다는 뜻으로 iistart를 붙인다. 최신 판만 쓰므로 그건 다 온 것으로 본다.
    const olderRevisionsOnly = res.continue && Object.keys(res.continue).every((k) => k === 'iistart' || k === 'continue')
      && res.query?.pages?.[0]?.imageinfo?.length
    if (res.continue && !olderRevisionsOnly) throw new Error(`파일 정보가 한 번에 다 오지 않음(${chunk[0]}, continue: ${JSON.stringify(res.continue)})`)
    const asked = new Map()
    for (const n of res.query?.normalized ?? []) asked.set(n.to, n.from)
    for (const r of res.query?.redirects ?? []) asked.set(r.to, asked.get(r.from) ?? r.from)
    pages.push(...(res.query?.pages ?? []).map((p) => ({ ...p, asked: asked.get(p.title) ?? p.title })))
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
  if (!croppable(ii.width, ii.height)) return { rejected: '크기 작음' }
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
      sha1: ii.sha1,
      license: meta.LicenseShortName,
      license_url: meta.LicenseUrl || null,
      author: authorOf(meta),
      credit: plainText(meta.Credit),
      restrictions: meta.Restrictions || null,
      date: plainText(meta.DateTimeOriginal) || null,
      // Flickr에서 옮긴 파일은 Flickr 원 라이선스를 따로 확인해야 한다(무단 재업로드 주의).
      flickr: /flickr\.com/i.test(`${meta.Credit} ${meta.Artist}`),
      revision_id: page.lastrevid ? String(page.lastrevid) : null,
    },
  }
}

const readOptional = (name) => (existsSync(join(out, name)) ? JSON.parse(readFileSync(join(out, name), 'utf8')) : {})
const manual = readOptional('manual.json')
const extra = readOptional('extra.json')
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
  let categoryTruncated = false
  for (const cat of new Set(items.flatMap((w) => (w.cat ? [w.cat] : [])))) {
    const { titles, truncated } = await categoryFiles(cat)
    add(titles, 'commons-category')
    categoryTruncated ||= truncated
  }
  const geo = await geoFiles(d.geometry)
  add(geo.titles, 'commons-geo')
  add((extra[d.adm_cd10] ?? []).map(fileTitle), 'commons-search')

  const rejected = {}
  const candidates = []
  for (const page of await fileInfo([...found.keys()])) {
    const sources = found.get(page.asked) ?? []
    const r = toCandidate(page, sources)
    // P18·분류·검색으로 온 파일도 좌표가 있으면 동 경계 안이어야 한다. 좌표가 없으면 '위치 미확인'으로 검수표에 보인다.
    const c0 = page.coordinates?.[0]
    const where = locationOf({ coords: c0 ? [c0.lon, c0.lat] : null, sources, geometry: d.geometry })
    if (r.candidate && where === 'outside') rejected['동 경계 밖 좌표'] = (rejected['동 경계 밖 좌표'] ?? 0) + 1
    else if (r.candidate) candidates.push({ ...r.candidate, location: where })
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
    checked: {
      wikidata_items: items.map((w) => w.id),
      categories: items.flatMap((w) => w.cat ?? []),
      category_truncated: categoryTruncated,
      geo_in_polygon: geo.titles.length,
      geo_capped: geo.capped,
      manual: (manual[d.adm_cd10] ?? []).length,
      commons_search: (extra[d.adm_cd10] ?? []).length,
    },
    rejected,
    candidates,
  }
  rmSync(join(out, 'thumbs', d.adm_cd10), { recursive: true, force: true })
  rmSync(join(out, 'sheets', `${d.adm_cd10}.jpg`), { force: true })
  writeFileSync(file, JSON.stringify(record, null, 1))
  console.log(`${d.name}: 후보 ${candidates.length} (wikidata ${items.length}, 경계 안 ${geo.titles.length}${geo.capped ? '+' : ''})`)
  await sleep(150)
}
