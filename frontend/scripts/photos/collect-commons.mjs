import { commons, fileInfoQuery } from './common.mjs'
import { circleFor, inside } from './geo.mjs'

const MAX_CATEGORY_FILES = 2000

// 분류의 파일을 500개씩 끝까지 받는다(상한을 넘으면 truncated로 알린다).
export async function categoryFiles(cat) {
  const titles = []
  let cont = {}
  do {
    const res = await commons({ action: 'query', list: 'categorymembers', cmtitle: `Category:${cat}`, cmtype: 'file', cmlimit: '500', ...cont })
    titles.push(...(res.query?.categorymembers ?? []).map((m) => m.title))
    cont = res.continue?.cmcontinue ? { cmcontinue: res.continue.cmcontinue } : {}
  } while (cont.cmcontinue && titles.length < MAX_CATEGORY_FILES)
  return { titles, truncated: Boolean(cont.cmcontinue) }
}

export async function geoFiles(geometry) {
  const { lat, lng, radius } = circleFor(geometry)
  const res = await commons({ action: 'query', list: 'geosearch', gscoord: `${lat}|${lng}`, gsradius: String(radius), gsnamespace: '6', gslimit: '500' })
  const all = res.query?.geosearch ?? []
  return { titles: all.filter((h) => inside([h.lon, h.lat], geometry)).map((h) => h.title), capped: all.length === 500 }
}

// 파일 정보(라이선스·저작자·크기·판)를 50개씩 묻는다.
export async function fileInfo(titles, size = 50) {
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
    const olderRevisionsOnly = typeof res.continue?.iistart === 'string' && res.continue.iistart.trim().length > 0
      && Object.keys(res.continue).every((k) => k === 'iistart' || k === 'continue')
      && res.query?.pages?.length === 1 && Array.isArray(res.query.pages[0]?.imageinfo) && res.query.pages[0].imageinfo.length > 0
    if (res.continue && !olderRevisionsOnly) throw new Error(`파일 정보가 한 번에 다 오지 않음(${chunk[0]}, continue: ${JSON.stringify(res.continue)})`)
    const asked = new Map()
    for (const n of res.query?.normalized ?? []) asked.set(n.to, n.from)
    for (const r of res.query?.redirects ?? []) asked.set(r.to, asked.get(r.from) ?? r.from)
    pages.push(...(res.query?.pages ?? []).map((p) => ({ ...p, asked: asked.get(p.title) ?? p.title })))
  }
  return pages
}
