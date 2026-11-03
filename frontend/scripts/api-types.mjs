// gen:api와 contract.test.ts가 같은 방식으로 타입을 만들도록 생성 옵션을 한곳에 둔다.
import openapiTS, { astToString } from 'openapi-typescript'

export const CONTRACT = '../docs/api/openapi.json'
export const SNAPSHOT = 'src/api/openapi.snapshot.json'
export const GENERATED = 'src/api/schema.gen.ts'

const HEADER = `// 자동 생성 파일 — 고치지 않는다. \`npm run gen:api\`가 docs/api/openapi.json(S4 계약)에서 만든다.
/* eslint-disable */
`

export async function generateSchemaTypes(spec) {
  // additionalProperties가 없는 객체는 닫힌 것으로 본다(계약 모델이 extra=forbid). 그래야 Area에 모르는 키가 끼지 않는다.
  const ast = await openapiTS(spec, { additionalProperties: false, alphabetize: false, exportType: false })
  return HEADER + astToString(ast)
}
