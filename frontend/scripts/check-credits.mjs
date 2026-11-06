// 사진 파일과 사진 출처(src/media/credits.json)가 서로 맞는지 확인한다. `npm run check:credits`(CI frontend 단계).
// 판정은 credits-check.mjs(테스트하는 순수 함수). 여기서는 파일을 읽어 크기(WebP 머리)와 sha1을 넘긴다.
// 어긋나면 이름을 출력하고 exit 1.
import { createHash } from 'node:crypto'
import { existsSync, readdirSync, readFileSync } from 'node:fs'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { checkCredits, SIZES } from './credits-check.mjs'
import { seoulDate } from './photos/safe.mjs'

const frontend = join(dirname(fileURLToPath(import.meta.url)), '..')
const media = join(frontend, 'public', 'media')
const { slots } = JSON.parse(readFileSync(join(frontend, 'src', 'media', 'credits.json'), 'utf8'))
const dongNames = new Map(
  JSON.parse(readFileSync(join(frontend, 'public', 'data', 'adm_dong_20260701.geojson'), 'utf8')).features.map((f) => [
    f.properties.adm_cd10,
    f.properties.name,
  ]),
)

// WebP 머리(RIFF)에서 가로·세로를 읽는다. VP8(손실)·VP8L(무손실)·VP8X(확장). 잘린 파일이면 null.
function webpSize(buf) {
  try {
    if (buf.toString('latin1', 0, 4) !== 'RIFF' || buf.toString('latin1', 8, 12) !== 'WEBP') return null
    const chunk = buf.toString('latin1', 12, 16)
    if (chunk === 'VP8 ') return [buf.readUInt16LE(26) & 0x3fff, buf.readUInt16LE(28) & 0x3fff]
    if (chunk === 'VP8L') {
      const bits = buf.readUInt32LE(21)
      return [(bits & 0x3fff) + 1, ((bits >> 14) & 0x3fff) + 1]
    }
    if (chunk === 'VP8X') return [buf.readUIntLE(24, 3) + 1, buf.readUIntLE(27, 3) + 1]
    return null
  } catch {
    return null
  }
}

const files = Object.keys(SIZES).flatMap((kind) => {
  const dir = join(media, kind)
  if (!existsSync(dir)) return []
  return readdirSync(dir).map((name) => {
    const buf = readFileSync(join(dir, name))
    return { path: `${kind}/${name}`, size: webpSize(buf), sha1: createHash('sha1').update(buf).digest('hex') }
  })
})

// apply.mjs와 같은 서울 날짜로 비교한다(CI가 UTC여도 한국 시간 0~9시에 적은 항목이 '미래'가 되지 않게).
const problems = checkCredits({ slots, dongNames, files, today: seoulDate() })
if (problems.length) {
  console.error(`check:credits 실패 ${problems.length}건:\n- ${problems.join('\n- ')}`)
  process.exit(1)
}
const count = (kind) => Object.entries(slots).filter(([s, c]) => s.startsWith(`${kind}/`) && c.downloaded).length
console.log(`check:credits 통과 — 구 사진 ${count('gu')}장, 동 사진 ${count('dong')}장, 파일과 출처가 맞음`)
