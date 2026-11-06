// 후보 사진을 저장소 밖 작업 폴더로 내려받는다. 파일 이름에는 행정동 코드(와 후보 번호)만 쓴다.
// usage:
//   node scripts/photos/fetch.mjs thumbs --out <dir> [--max 16] [--adm 1162058500,...]  → <out>/thumbs/<adm>/<번호>.jpg (480px, 검수용)
//   node scripts/photos/fetch.mjs originals --out <dir> --picks <picks.json>          → <out>/raw/<adm>.<jpg|png|webp|tif>
// picks.json: { "<adm_cd10>": { "title": "File:...", "focus": [0.5, 0.4]?, "license"?, "flickr_checked"? } | null }
// 원본은 <out>/raw/<adm>.json에 {title, file_url, sha1}을 함께 남긴다. Commons가 알려 준 sha1과 받은 파일이 다르면 버린다.
// 고른 파일(title)이 바뀌면 옛 원본을 지우고 다시 받는다(옛 사진에 새 출처가 붙지 않게).
// 공공누리 후보(manual)는 받지 않는다: 사람이 원본 페이지에서 받아 raw/<adm>.<확장자>와 raw/<adm>.json을 둔다.
import { createHash } from 'node:crypto'
import { existsSync, mkdirSync, readdirSync, readFileSync, rmSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import { ADM, arg, commons, outsideRepo, sleep, TIMEOUT_MS, UA } from './common.mjs'
import { originalsAction } from './provenance.mjs'
import { allowedDownload } from './safe.mjs'

const TYPES = { 'image/jpeg': 'jpg', 'image/png': 'png', 'image/webp': 'webp', 'image/tiff': 'tif' }
const LIMIT = { thumbs: 5 * 2 ** 20, originals: 100 * 2 ** 20 }

// 받으면서 크기를 센다(content-length가 없거나 틀려도 상한을 넘으면 멈춘다).
async function download(url, maxBytes) {
  if (!allowedDownload(url)) throw new Error(`허용하지 않는 주소: ${url}`)
  const res = await fetch(url, { headers: { 'User-Agent': UA }, redirect: 'error', signal: AbortSignal.timeout(5 * TIMEOUT_MS) })
  if (!res.ok) throw new Error(`${res.status} ${url}`)
  const ext = TYPES[(res.headers.get('content-type') ?? '').split(';')[0].trim()]
  if (!ext) throw new Error(`이미지가 아님: ${res.headers.get('content-type')} ${url}`)
  if (Number(res.headers.get('content-length') ?? 0) > maxBytes) throw new Error(`너무 큼: ${url}`)
  const chunks = []
  let size = 0
  for await (const chunk of res.body) {
    size += chunk.length
    if (size > maxBytes) throw new Error(`너무 큼: ${url}`)
    chunks.push(chunk)
  }
  return { ext, buf: Buffer.concat(chunks) }
}

const candidatesOf = (out, adm) => JSON.parse(readFileSync(join(out, 'candidates', `${adm}.json`), 'utf8')).candidates
const checkAdm = (adm) => {
  if (!ADM.test(adm)) throw new Error(`행정동 코드가 아님: ${adm}`)
}

const [mode] = process.argv.slice(2)
const out = outsideRepo(arg('out'))

if (mode === 'thumbs') {
  const max = Number(arg('max', '16'))
  const only = arg('adm')?.split(',')
  const adms = only ?? readdirSync(join(out, 'candidates')).map((f) => f.replace('.json', ''))
  for (const adm of adms) {
    checkAdm(adm)
    const dir = join(out, 'thumbs', adm)
    mkdirSync(dir, { recursive: true })
    const list = candidatesOf(out, adm).slice(0, max)
    for (const [i, c] of list.entries()) {
      if (!c.thumb_url || readdirSync(dir).some((f) => f.startsWith(`${i}.`))) continue
      try {
        const { ext, buf } = await download(c.thumb_url, LIMIT.thumbs)
        writeFileSync(join(dir, `${i}.${ext}`), buf)
      } catch (e) {
        console.error(`${adm} #${i}: ${e.message}`)
      }
      await sleep(100)
    }
    console.log(`${adm}: 작은 사진 ${list.length}장`)
  }
} else if (mode === 'originals') {
  const picks = JSON.parse(readFileSync(arg('picks'), 'utf8'))
  const rawDir = join(out, 'raw')
  mkdirSync(rawDir, { recursive: true })
  for (const [adm, pick] of Object.entries(picks)) {
    checkAdm(adm)
    if (!pick) continue
    const recordPath = join(rawDir, `${adm}.json`)
    const record = existsSync(recordPath) ? JSON.parse(readFileSync(recordPath, 'utf8')) : null
    const c = candidatesOf(out, adm).find((x) => x.title === pick.title)
    if (!c) throw new Error(`${adm}: 후보 목록에 없는 파일 ${pick.title}`)
    const removeOld = () => readdirSync(rawDir).filter((f) => f.startsWith(`${adm}.`)).forEach((f) => rmSync(join(rawDir, f)))
    // 공공누리 후보는 Commons 파일이 아니므로 Commons에 묻기 전에 가른다.
    const action = originalsAction({ candidate: c, record, pickTitle: pick.title })
    if (action === 'skip') continue
    if (action === 'manual') {
      removeOld()
      console.error(`${adm}: 공공누리 후보는 받지 않음 — 원본 페이지에서 사람이 받아 raw/${adm}.<확장자>와 raw/${adm}.json을 둘 것`)
      continue
    }
    // 지금 Commons에 있는 파일의 sha1과 주소를 묻는다(후보 목록을 모은 뒤 같은 이름으로 다시 올라왔을 수 있다).
    const live = (await commons({ action: 'query', titles: c.title, prop: 'imageinfo', iiprop: 'url|sha1' })).query.pages[0]?.imageinfo?.[0]
    if (!live) throw new Error(`${adm}: Commons에서 파일 정보를 받지 못함(${c.title})`)
    // 같은 파일이고 지금 sha1도 같으면 다시 받지 않는다.
    if (record?.title === pick.title && record.sha1 === live.sha1) continue
    removeOld()
    const { ext, buf } = await download(live.url.split('?')[0], LIMIT.originals)
    const sha1 = createHash('sha1').update(buf).digest('hex')
    if (sha1 !== live.sha1) throw new Error(`${adm}: 받은 파일의 sha1이 Commons와 다름(${pick.title})`)
    writeFileSync(join(rawDir, `${adm}.${ext}`), buf)
    writeFileSync(recordPath, JSON.stringify({ title: c.title, file_url: live.url.split('?')[0], sha1 }, null, 1))
    console.log(`${adm}: ${c.title} (${Math.round(buf.length / 1024)}KB)`)
    await sleep(300)
  }
} else {
  console.error('usage: fetch.mjs thumbs|originals --out <dir> ...')
  process.exit(1)
}
