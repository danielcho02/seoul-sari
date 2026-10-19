// 빌드 결과물(dist)에 REST 키·비밀값이 들어가지 않았는지 확인한다. `npm run build` 뒤에 `npm run check:bundle`.
// 1) 변수 이름 흔적(KAKAO_REST, REST_API_KEY)  2) .env 파일과 현재 환경의 비공개 변수 값.
// 공개해도 되는 접두사(vite.config.ts의 envPrefix)인 VITE_API_·KAKAO_JS_는 검사하지 않는다.
// 값은 출력하지 않고 변수 이름과 파일만 알린다.
import { existsSync, readdirSync, readFileSync, statSync } from 'node:fs'
import { dirname, join, relative } from 'node:path'
import { fileURLToPath } from 'node:url'

const frontend = join(dirname(fileURLToPath(import.meta.url)), '..')
const dist = join(frontend, 'dist')
const PUBLIC_PREFIXES = ['VITE_API_', 'KAKAO_JS_']
const SECRET_NAME = /KEY|SECRET|TOKEN|PASSWORD/i
const NAME_PATTERNS = [/KAKAO_REST/, /REST_API_KEY/]
const MIN_SECRET_LENGTH = 8

function files(dir) {
  return readdirSync(dir).flatMap((name) => {
    const path = join(dir, name)
    return statSync(path).isDirectory() ? files(path) : [path]
  })
}

function parseEnv(path) {
  return readFileSync(path, 'utf8')
    .split(/\r?\n/)
    .map((line) => line.match(/^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*?)\s*$/))
    .filter(Boolean)
    .map(([, name, raw]) => [name, raw.replace(/^(['"])(.*)\1$/, '$2')])
}

const envFiles = ['../.env', '.env', '.env.local', '.env.production', '.env.production.local']
  .map((f) => join(frontend, f))
  .filter(existsSync)

const secrets = [...envFiles.flatMap(parseEnv), ...Object.entries(process.env)]
  .filter(([name]) => SECRET_NAME.test(name) && !PUBLIC_PREFIXES.some((p) => name.startsWith(p)))
  .filter(([, value]) => typeof value === 'string' && value.length >= MIN_SECRET_LENGTH)

if (!existsSync(dist)) {
  console.error('dist가 없습니다. 먼저 npm run build를 실행하세요.')
  process.exit(1)
}

const problems = []
for (const file of files(dist)) {
  const text = readFileSync(file, 'latin1')
  const where = relative(frontend, file)
  for (const pattern of NAME_PATTERNS) if (pattern.test(text)) problems.push(`${where}: ${pattern.source} 문자열`)
  for (const [name, value] of secrets) if (text.includes(Buffer.from(value, 'utf8').toString('latin1'))) problems.push(`${where}: ${name} 값`)
}

if (problems.length) {
  console.error(`번들에서 비공개 값이 발견되었습니다:\n- ${problems.join('\n- ')}`)
  process.exit(1)
}
console.log(`check:bundle 통과 — 파일 ${files(dist).length}개, 비공개 변수 ${new Set(secrets.map(([n]) => n)).size}개 검사`)
