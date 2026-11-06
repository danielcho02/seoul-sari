// 후보 사진을 저장소 밖 작업 폴더로 내려받는다. 파일 이름에는 행정동 코드(와 후보 번호)만 쓴다.
// usage:
//   node scripts/photos/fetch.mjs thumbs --out <dir> [--max 16] [--adm 1162058500,...]  → <out>/thumbs/<adm>/<번호>.jpg (480px, 검수용)
//   node scripts/photos/fetch.mjs originals --out <dir> --picks <picks.json>          → <out>/raw/<adm>.<jpg|png|webp|tif>
// picks.json: { "<adm_cd10>": { "title": "File:...", "focus": [0.5, 0.4]? } | null }
import { mkdirSync, readdirSync, readFileSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import { ADM, arg, outsideRepo, sleep, UA } from './common.mjs'

// Commons 원본(upload)과 작은 사진(thumb)만.
const HOSTS = new Set(['upload.wikimedia.org', 'thumb.wikimedia.org'])
const TYPES = { 'image/jpeg': 'jpg', 'image/png': 'png', 'image/webp': 'webp', 'image/tiff': 'tif' }
const LIMIT = { thumbs: 5 * 2 ** 20, originals: 100 * 2 ** 20 }

async function download(url, dest, maxBytes) {
  const u = new URL(url)
  if (u.protocol !== 'https:' || !HOSTS.has(u.hostname)) throw new Error(`허용하지 않는 주소: ${u.origin}`)
  const res = await fetch(u, { headers: { 'User-Agent': UA }, redirect: 'error' })
  if (!res.ok) throw new Error(`${res.status} ${url}`)
  const ext = TYPES[(res.headers.get('content-type') ?? '').split(';')[0].trim()]
  if (!ext) throw new Error(`이미지가 아님: ${res.headers.get('content-type')} ${url}`)
  if (Number(res.headers.get('content-length') ?? 0) > maxBytes) throw new Error(`너무 큼: ${url}`)
  const buf = Buffer.from(await res.arrayBuffer())
  if (buf.length > maxBytes) throw new Error(`너무 큼: ${url}`)
  writeFileSync(`${dest}.${ext}`, buf)
  return `${dest}.${ext}`
}

const candidatesOf = (out, adm) => JSON.parse(readFileSync(join(out, 'candidates', `${adm}.json`), 'utf8')).candidates

const [mode] = process.argv.slice(2)
const out = outsideRepo(arg('out'))

if (mode === 'thumbs') {
  const max = Number(arg('max', '16'))
  const only = arg('adm')?.split(',')
  const adms = only ?? readdirSync(join(out, 'candidates')).map((f) => f.replace('.json', ''))
  for (const adm of adms) {
    if (!ADM.test(adm)) throw new Error(`행정동 코드가 아님: ${adm}`)
    const dir = join(out, 'thumbs', adm)
    mkdirSync(dir, { recursive: true })
    const list = candidatesOf(out, adm).slice(0, max)
    for (const [i, c] of list.entries()) {
      if (!c.thumb_url || readdirSync(dir).some((f) => f.startsWith(`${i}.`))) continue
      await download(c.thumb_url, join(dir, String(i)), LIMIT.thumbs).catch((e) => console.error(`${adm} #${i}: ${e.message}`))
      await sleep(100)
    }
    console.log(`${adm}: 작은 사진 ${list.length}장`)
  }
} else if (mode === 'originals') {
  const picks = JSON.parse(readFileSync(arg('picks'), 'utf8'))
  mkdirSync(join(out, 'raw'), { recursive: true })
  for (const [adm, pick] of Object.entries(picks)) {
    if (!ADM.test(adm)) throw new Error(`행정동 코드가 아님: ${adm}`)
    if (!pick) continue
    if (readdirSync(join(out, 'raw')).some((f) => f.startsWith(`${adm}.`))) continue
    const c = candidatesOf(out, adm).find((x) => x.title === pick.title)
    if (!c?.file_url) throw new Error(`${adm}: 후보 목록에 없는 파일 ${pick.title}`)
    console.log(`${adm}: ${await download(c.file_url, join(out, 'raw', adm), LIMIT.originals)}`)
    await sleep(300)
  }
} else {
  console.error('usage: fetch.mjs thumbs|originals --out <dir> ...')
  process.exit(1)
}
