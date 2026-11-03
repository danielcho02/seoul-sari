// S4 계약(docs/api/openapi.json)에서 프런트 타입을 만든다. `npm run gen:api`.
// 1) 계약을 src/api/openapi.snapshot.json으로 복사한다(contract.test.ts가 목업 응답을 이 사본으로 검사한다).
// 2) openapi-typescript로 src/api/schema.gen.ts를 만든다. 타입만 나오므로 런타임 번들에는 들어가지 않는다.
// 계약이 바뀌면 이 명령을 다시 돌려 두 파일을 함께 커밋한다. codegen.test.ts가 셋(계약·사본·생성 파일)이 이어지는지 본다.
import { readFileSync, writeFileSync } from 'node:fs'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { generateSchemaTypes, SNAPSHOT, CONTRACT, GENERATED } from './api-types.mjs'

const frontend = join(dirname(fileURLToPath(import.meta.url)), '..')
const contract = readFileSync(join(frontend, CONTRACT), 'utf8')
writeFileSync(join(frontend, SNAPSHOT), contract)
writeFileSync(join(frontend, GENERATED), await generateSchemaTypes(JSON.parse(contract)))
console.log(`gen:api — ${SNAPSHOT}, ${GENERATED}`)
