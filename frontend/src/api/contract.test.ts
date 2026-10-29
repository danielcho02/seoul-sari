import { describe, expect, it } from 'vitest'
import { INITIAL_FORM, PRESET_DESTINATIONS, toRequest } from '../lib/form'
import { mockClient, recommendNow, SEOUL_BBOX, VALIDATION_ERROR_FIXTURE } from './mockClient'
import specRaw from './openapi.snapshot.json?raw'
import { ERROR_CODES, LINE_IDS, type AreaRequest } from './types'

// S4 openapi.json 사본으로 목업 응답·오류 본문을 검사한다. 사본은 오케스트레이터가 S4에 맞춰 다시 받는다.
// shortcut: 쓰는 키워드(type·const·enum·required·properties·additionalProperties·items·anyOf·oneOf·minimum·maximum)만
// 손으로 본다. 스키마가 다른 키워드를 쓰기 시작하면 아래 KNOWN이 실패하므로 그때 늘린다.
type Schema = Record<string, unknown>
const spec: unknown = JSON.parse(specRaw)
const schemas = (spec as { components: { schemas: Record<string, Schema> } }).components.schemas
const KNOWN = new Set([
  'type', 'const', 'enum', 'required', 'properties', 'additionalProperties', 'items', 'anyOf', 'oneOf', 'discriminator',
  'minimum', 'maximum', 'minItems', 'maxItems', 'title', 'description', 'default', '$ref',
])

const typeOk: Record<string, (v: unknown) => boolean> = {
  string: (v) => typeof v === 'string',
  number: (v) => typeof v === 'number' && Number.isFinite(v),
  integer: (v) => Number.isInteger(v),
  boolean: (v) => typeof v === 'boolean',
  null: (v) => v === null,
  array: Array.isArray,
  object: (v) => typeof v === 'object' && v !== null && !Array.isArray(v),
}

// 어긋난 경로 목록을 돌려준다(빈 배열 = 통과).
function check(value: unknown, schema: Schema, path = '$'): string[] {
  if (typeof schema.$ref === 'string') return check(value, schemas[schema.$ref.replace('#/components/schemas/', '')], path)
  const unknownKeys = Object.keys(schema).filter((k) => !KNOWN.has(k))
  if (unknownKeys.length) return [`${path}: 검사하지 않는 키워드 ${unknownKeys.join(',')}`]
  const alts = (schema.anyOf ?? schema.oneOf) as Schema[] | undefined
  if (alts) return alts.some((s) => check(value, s, path).length === 0) ? [] : [`${path}: 어느 형태와도 맞지 않음`]
  if ('const' in schema && value !== schema.const) return [`${path}: ${String(value)} ≠ ${String(schema.const)}`]
  if (schema.enum && !(schema.enum as unknown[]).includes(value)) return [`${path}: 허용값 아님 ${String(value)}`]
  if (typeof schema.type === 'string' && !typeOk[schema.type](value)) return [`${path}: ${schema.type} 아님`]
  if (typeof value === 'number') {
    if (typeof schema.minimum === 'number' && value < schema.minimum) return [`${path}: 최솟값 미만`]
    if (typeof schema.maximum === 'number' && value > schema.maximum) return [`${path}: 최댓값 초과`]
  }
  if (Array.isArray(value)) {
    if (typeof schema.minItems === 'number' && value.length < schema.minItems) return [`${path}: 항목 부족`]
    if (typeof schema.maxItems === 'number' && value.length > schema.maxItems) return [`${path}: 항목 초과`]
    return schema.items ? value.flatMap((v, i) => check(v, schema.items as Schema, `${path}[${i}]`)) : []
  }
  if (typeOk.object(value)) {
    const obj = value as Record<string, unknown>
    const props = (schema.properties ?? {}) as Record<string, Schema>
    const missing = ((schema.required ?? []) as string[]).filter((k) => !(k in obj)).map((k) => `${path}.${k}: 빠짐`)
    const extra = schema.additionalProperties
    return [
      ...missing,
      ...Object.entries(obj).flatMap(([k, v]) => {
        if (props[k]) return check(v, props[k], `${path}.${k}`)
        if (extra === false) return [`${path}.${k}: 계약에 없는 필드`]
        return typeof extra === 'object' ? check(v, extra as Schema, `${path}.${k}`) : []
      }),
    ]
  }
  return []
}

const responses = (spec as { paths: Record<string, { post: { responses: Record<string, { content: { 'application/json': { schema: Schema } } }> } }> })
  .paths['/v1/recommendations/areas'].post.responses
const schemaFor = (status: string) => responses[status].content['application/json'].schema

const [snu, gangnam, gwanghwamun] = PRESET_DESTINATIONS
const P1 = toRequest({ ...INITIAL_FORM, destination: snu })
const requests: [string, AreaRequest][] = [
  ['P1', P1],
  ['P2', { ...P1, destination: { lat: gangnam.lat, lng: gangnam.lng }, budget: { max_deposit: 3000, max_rent: 80 }, area_band: '33to60' }],
  ['P3', { ...P1, destination: { lat: gwanghwamun.lat, lng: gwanghwamun.lng }, max_commute_min: 50 }],
  ['empty', { ...P1, budget: { max_deposit: 0, max_rent: 10 }, max_commute_min: 10 }],
  ['every area', { ...P1, budget: { max_deposit: 50_000, max_rent: 500 }, max_commute_min: 90, limit: 20 }],
]

describe('mock responses against the S4 openapi snapshot', () => {
  it('validates the validator itself on an obviously wrong body', () => {
    expect(check({ success: true }, schemaFor('200'))).toEqual(expect.arrayContaining(['$.data: 빠짐', '$.meta: 빠짐']))
    expect(check({ ...VALIDATION_ERROR_FIXTURE, error: { code: 'NOPE', message: 'x', fields: [] } }, schemaFor('422'))).toEqual([
      '$.error.code: 허용값 아님 NOPE',
    ])
  })

  it.each(requests)('sends a %s request the API accepts', (_, req) => {
    expect(check(req, schemas.AreaRequest)).toEqual([])
  })

  it.each(requests)('returns a %s 200 body that matches AreaEnvelope', (_, req) => {
    const res = recommendNow(req)
    expect(res.success).toBe(true)
    expect(check(res, schemaFor('200'))).toEqual([])
  })

  it('returns error bodies that match ErrorEnvelope', () => {
    const outside = recommendNow({ ...P1, destination: { lat: 35.1, lng: 129 } })
    const zero = recommendNow({ ...P1, weights: { cost: 0, commute: 0, station: 0, amenity: 0 } })
    for (const body of [VALIDATION_ERROR_FIXTURE, outside, zero]) {
      expect(body.success).toBe(false)
      expect(check(body, schemaFor('422'))).toEqual([])
    }
  })

  it('keeps the error codes and line ids in step with the contract', () => {
    expect([...ERROR_CODES]).toEqual(schemas.ErrorBody.properties && (schemas.ErrorBody.properties as Record<string, Schema>).code.enum)
    expect([...LINE_IDS]).toEqual((schemas.RideLeg.properties as Record<string, Schema>).line.enum)
  })

  it('uses the same Seoul bounding box as the API', () => {
    const { lat, lng } = schemas.Destination.properties as Record<string, Schema>
    expect(SEOUL_BBOX).toEqual([lat.minimum, lat.maximum, lng.minimum, lng.maximum])
    const [lat0, lat1, lng0, lng1] = SEOUL_BBOX
    for (const destination of [
      { lat: lat0, lng: lng0 },
      { lat: lat1, lng: lng1 },
    ])
      expect(recommendNow({ ...P1, destination }).success).toBe(true)
    for (const destination of [
      { lat: lat0 - 0.001, lng: 127 },
      { lat: 37.5, lng: lng1 + 0.001 },
    ])
      expect(recommendNow({ ...P1, destination })).toEqual(VALIDATION_ERROR_FIXTURE)
  })

  it('exercises the nullable and counted fields of the contract', () => {
    const wide = { budget: { max_deposit: 50_000, max_rent: 500 }, max_commute_min: 90, limit: 20 }
    const p1 = recommendNow({ ...P1, ...wide })
    const p3 = recommendNow({ ...P1, ...wide, destination: { lat: gwanghwamun.lat, lng: gwanghwamun.lng } })
    if (!p1.success || !p3.success) throw new Error('목업이 실패했다')
    expect(p1.data.areas.some((a) => a.amenity.clinic === null)).toBe(true)
    expect(p1.meta.commute.unreachable).toBe(1)
    expect(p1.data.areas.map((a) => a.adm_cd10)).not.toContain('1174051500')
    expect(p3.data.areas.some((a) => a.breakdown.amenity === null)).toBe(true)
    expect(p3.meta.scores_missing).toBe(p3.data.areas.filter((a) => a.breakdown.amenity === null || a.breakdown.station === null).length)
    for (const res of [p1, p3]) expect(check(res, schemaFor('200'))).toEqual([])
  })

  it('marks itself as sample data', () => {
    expect(mockClient.isSample).toBe(true)
  })
})
