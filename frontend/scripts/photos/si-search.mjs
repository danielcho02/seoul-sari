// 서울연구원(data.si.re.kr) 사진 검색을 구 단위로 받아 저장소 밖 폴더에 JSON으로 남긴다. 판단은 si.mjs(시험 있음), 이 파일은 요청만 보낸다.
// usage: node scripts/photos/si-search.mjs --out <dir> --gu K,Y,Q | all [--turn 06] [--pages 1] [--size 60] [--gap 10]
// - robots.txt를 먼저 읽어 /search_api.php가 허용인지 확인한다. 요청 사이는 10초 이상(--gap은 10 미만이 안 된다).
// - <dir>/<gu>-<turn|all>-p<쪽>.json: 받은 그대로, <dir>/<gu>-<turn|all>.rows.json: parseSearch 결과(행, 버린 행 이유).
// - 판단(어느 동인지, 최근 사진인지)은 하지 않는다. 행을 읽어 strictLocation·isRecent에 넘기는 것은 호출하는 쪽.
import { mkdirSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import { arg, outsideRepo, sleep, TIMEOUT_MS, UA } from './common.mjs'
import { GU, parseSearch, robotsAllows, searchRequest } from './si.mjs'

const MIN_GAP_S = 10
const out = outsideRepo(arg('out'))
const gu = arg('gu')
if (!gu) throw new Error('--gu를 주세요(구 글자 쉼표로, 또는 all).')
const letters = gu === 'all' ? Object.keys(GU) : gu.split(',')
const turn = arg('turn')
const pages = Number(arg('pages', '1'))
const size = Number(arg('size', '60'))
const gap = Number(arg('gap', String(MIN_GAP_S)))
if (!(gap >= MIN_GAP_S)) throw new Error(`--gap은 ${MIN_GAP_S}초 이상이어야 합니다.`)
if (!Number.isInteger(pages) || pages < 1) throw new Error('--pages는 1 이상 정수여야 합니다.')
// 요청을 보내기 전에 모든 구 글자를 검증한다(파일 이름도 이 검증을 통과한 글자만 쓴다).
for (const g of letters) searchRequest({ gu: g, turn, size })

mkdirSync(out, { recursive: true })
const get = (url, init) => fetch(url, { ...init, headers: { 'User-Agent': UA, ...init?.headers }, signal: AbortSignal.timeout(TIMEOUT_MS) })

const robots = await get('https://data.si.re.kr/robots.txt')
if (!robots.ok) throw new Error(`robots.txt를 읽지 못함: ${robots.status}`)
if (!robotsAllows(await robots.text(), '/search_api.php')) throw new Error('robots.txt가 /search_api.php를 막고 있습니다. 중단합니다.')

for (const g of letters) {
  const tag = `${g}-${turn ?? 'all'}`
  const rows = []
  const dropped = []
  let total = 0
  for (let page = 0; page < pages; page++) {
    await sleep(gap * 1000)
    const req = searchRequest({ gu: g, turn, from: page * size, size })
    const res = await get(req.url, { method: 'POST', headers: req.headers, body: req.body })
    if (!res.ok) throw new Error(`서울연구원 검색 실패: ${g} ${page + 1}쪽 HTTP ${res.status}`)
    const json = await res.json()
    writeFileSync(join(out, `${tag}-p${page + 1}.json`), JSON.stringify(json))
    const parsed = parseSearch(json)
    total = parsed.total
    rows.push(...parsed.rows)
    dropped.push(...parsed.dropped)
    if ((page + 1) * size >= total) break
  }
  writeFileSync(join(out, `${tag}.rows.json`), JSON.stringify({ gu: g, turn: turn ?? null, total, rows, dropped }, null, 1))
  console.log(`${tag}: ${GU[g].name} 전체 ${total}장, 읽은 행 ${rows.length}, 버린 행 ${dropped.length}`)
}
