// @vitest-environment node
import { describe, expect, it } from 'vitest'
import contractRaw from '../../../docs/api/openapi.json?raw'
import { generateSchemaTypes } from '../../scripts/api-types.mjs'
import snapshotRaw from './openapi.snapshot.json?raw'
import generatedRaw from './schema.gen.ts?raw'

// 계약(docs/api/openapi.json) → 사본(openapi.snapshot.json) → 생성 타입(schema.gen.ts)이 한 줄로 이어졌는지 본다.
// 어긋나면 `npm run gen:api`를 돌리고 두 파일을 함께 커밋한다.
describe('contract codegen', () => {
  it('keeps the snapshot byte-identical to the S4 contract', () => {
    expect(snapshotRaw).toBe(contractRaw)
  })

  it('keeps schema.gen.ts in step with the snapshot', async () => {
    expect(await generateSchemaTypes(JSON.parse(snapshotRaw))).toBe(generatedRaw)
  })
})
