import { describe, expect, it } from 'vitest'
import { INITIAL_FORM, PRESET_DESTINATIONS, toRequest } from '../lib/form'
import { mockClient, recommendNow, SEOUL_BBOX, VALIDATION_ERROR_FIXTURE } from './mockClient'
import specRaw from './openapi.snapshot.json?raw'
import { ERROR_CODES, LINE_IDS, type AreaRequest, type AreaResponse } from './types'

// S4 openapi.json 사본으로 목업 응답·오류 본문을 검사한다. 사본은 오케스트레이터가 S4에 맞춰 다시 받는다.
// shortcut: 쓰는 키워드(type·const·enum·required·properties·additionalProperties·items·anyOf·oneOf·minimum·maximum)만
// 손으로 본다. 스키마가 다른 키워드나 형태를 쓰기 시작하면 검사가 실패하므로 그때 늘린다.
type Schema = Record<string, unknown>
const spec: unknown = JSON.parse(specRaw)
const schemas = (spec as { components: { schemas: Record<string, Schema> } }).components.schemas
const KNOWN = new Set([
  'type', 'const', 'enum', 'required', 'properties', 'additionalProperties', 'items', 'anyOf', 'oneOf', 'discriminator',
  'minimum', 'maximum', 'minItems', 'maxItems', 'title', 'description', 'default', '$ref',
])
// 이 중 하나는 있어야 값의 형태를 안다. 빈 스키마({})처럼 아무것도 없으면 건너뛰지 않고 실패한다.
const FORM_KEYS = ['$ref', 'type', 'const', 'enum', 'anyOf', 'oneOf']

const typeOk: Record<string, (v: unknown) => boolean> = {
  string: (v) => typeof v === 'string',
  number: (v) => typeof v === 'number' && Number.isFinite(v),
  integer: (v) => Number.isInteger(v),
  boolean: (v) => typeof v === 'boolean',
  null: (v) => v === null,
  array: Array.isArray,
  object: (v) => typeof v === 'object' && v !== null && !Array.isArray(v),
}

// 어긋난 경로 목록을 돌려준다(빈 배열 = 통과). 객체는 닫혀 있다고 본다: properties에 없는 키는
// additionalProperties가 스키마 객체일 때만 받는다. 값이 null인 칸은 nulls에 '소유 스키마.필드'로 적는다.
interface Ctx {
  schemas: Record<string, Schema>
  nulls: Set<string>
}
const scratch = (ctx: Ctx): Ctx => ({ ...ctx, nulls: new Set() })

function check(value: unknown, schema: Schema, ctx: Ctx = { schemas, nulls: new Set() }, path = '$', owner = ''): string[] {
  if (typeof schema.$ref === 'string') {
    const name = schema.$ref.replace('#/components/schemas/', '')
    return ctx.schemas[name] ? check(value, ctx.schemas[name], ctx, path, name) : [`${path}: 모르는 $ref ${name}`]
  }
  const unknownKeys = Object.keys(schema).filter((k) => !KNOWN.has(k))
  if (unknownKeys.length) return [`${path}: 검사하지 않는 키워드 ${unknownKeys.join(',')}`]
  if (!FORM_KEYS.some((k) => k in schema)) return [`${path}: 형태를 모르는 스키마`]
  const alts = (schema.anyOf ?? schema.oneOf) as Schema[] | undefined
  if (alts) {
    // 맞는 형태로 한 번 더 돌려 null 기록을 남긴다.
    const match = alts.find((s) => check(value, s, scratch(ctx), path, owner).length === 0)
    return match ? check(value, match, ctx, path, owner) : [`${path}: 어느 형태와도 맞지 않음`]
  }
  if ('const' in schema && value !== schema.const) return [`${path}: ${String(value)} ≠ ${String(schema.const)}`]
  if (schema.enum && !(schema.enum as unknown[]).includes(value)) return [`${path}: 허용값 아님 ${String(value)}`]
  if ('type' in schema) {
    const types = Array.isArray(schema.type) ? (schema.type as string[]) : [schema.type as string]
    const unknownType = types.find((t) => !typeOk[t])
    if (unknownType) return [`${path}: 모르는 type ${unknownType}`]
    if (!types.some((t) => typeOk[t](value))) return [`${path}: ${types.join('|')} 아님`]
  }
  if (value === null) {
    if (owner) ctx.nulls.add(owner)
    return []
  }
  if (typeof value === 'number') {
    if (typeof schema.minimum === 'number' && value < schema.minimum) return [`${path}: 최솟값 미만`]
    if (typeof schema.maximum === 'number' && value > schema.maximum) return [`${path}: 최댓값 초과`]
  }
  if (Array.isArray(value)) {
    if (typeof schema.minItems === 'number' && value.length < schema.minItems) return [`${path}: 항목 부족`]
    if (typeof schema.maxItems === 'number' && value.length > schema.maxItems) return [`${path}: 항목 초과`]
    return schema.items ? value.flatMap((v, i) => check(v, schema.items as Schema, ctx, `${path}[${i}]`, owner)) : []
  }
  if (typeOk.object(value)) {
    const obj = value as Record<string, unknown>
    const props = (schema.properties ?? {}) as Record<string, Schema>
    const missing = ((schema.required ?? []) as string[]).filter((k) => !(k in obj)).map((k) => `${path}.${k}: 빠짐`)
    const extra = schema.additionalProperties
    return [
      ...missing,
      ...Object.entries(obj).flatMap(([k, v]) => {
        if (props[k]) return check(v, props[k], ctx, `${path}.${k}`, `${owner}.${k}`)
        if (typeof extra === 'object' && extra !== null) return check(v, extra as Schema, ctx, `${path}.${k}`, `${owner}.*`)
        return [`${path}.${k}: 계약에 없는 필드`]
      }),
    ]
  }
  return []
}

// 스냅숏에서 null이 될 수 있는 칸('소유 스키마.필드', 값이 null일 수 있는 맵은 '.*')을 모은다.
const isNullable = (s: Schema) =>
  (Array.isArray(s.type) && s.type.includes('null')) ||
  (((s.anyOf ?? s.oneOf) as Schema[] | undefined)?.some((alt) => alt.type === 'null') ?? false)

function nullableSlots(all: Record<string, Schema>, root: string): string[] {
  const seen = new Set<string>()
  const slots = new Set<string>()
  const walk = (s: Schema, owner: string) => {
    if (typeof s.$ref === 'string') return visit(s.$ref.replace('#/components/schemas/', ''))
    if (isNullable(s)) slots.add(owner)
    for (const alt of ((s.anyOf ?? s.oneOf) as Schema[] | undefined) ?? []) walk(alt, owner)
    if (s.items) walk(s.items as Schema, owner)
    for (const [k, v] of Object.entries((s.properties ?? {}) as Record<string, Schema>)) walk(v, `${owner}.${k}`)
    if (typeof s.additionalProperties === 'object') walk(s.additionalProperties as Schema, `${owner}.*`)
  }
  const visit = (name: string) => {
    if (seen.has(name)) return
    seen.add(name)
    walk(all[name], name)
  }
  visit(root)
  return [...slots].sort()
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

// 전월세전환율·점수 계산일이 없는 날의 응답(목업은 늘 값이 있다). 계약이 null을 허용하는 나머지 칸을 null로 채운다.
function sparse(req: AreaRequest): AreaResponse {
  const res = recommendNow(req)
  if (!res.success) throw new Error('목업이 실패했다')
  return {
    ...res,
    data: {
      areas: res.data.areas.map((a) => ({
        ...a,
        rent: { ...a.rent, median_converted_rent: null },
        commute: { ...a.commute, legs: a.commute.legs.map((l) => (l.mode === 'walk' ? { to_station: null, from_station: null, ...l } : l)) },
      })),
    },
    meta: { ...res.meta, sources: { ...res.meta.sources, conversion_rate: { as_of: null, stale: true, rate_pct: null }, scores: null } },
  }
}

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

  // 계약이 null을 허용하는 칸마다 목업이나 위 sparse 응답이 null을 한 번은 보낸다. 새로 nullable이 된 칸은 여기서 걸린다.
  const bodies = (): AreaResponse[] => [
    ...requests.map(([, req]) => recommendNow(req)),
    recommendNow({ ...P1, destination: { lat: gwanghwamun.lat, lng: gwanghwamun.lng }, max_commute_min: 90, budget: { max_deposit: 50_000, max_rent: 500 } }),
    sparse(P1),
  ]
  const nullsSent = (all: Record<string, Schema>) => {
    const ctx: Ctx = { schemas: all, nulls: new Set() }
    const errors = bodies().flatMap((body) => check(body, schemaFor('200'), ctx))
    return { errors, missing: nullableSlots(all, 'AreaEnvelope').filter((slot) => !ctx.nulls.has(slot)) }
  }

  it('sends null at least once for every nullable field of the 200 body', () => {
    expect(nullsSent(schemas)).toEqual({ errors: [], missing: [] })
  })

  it('catches provider drift: a removed field, a newly nullable field, an extra mock field and odd schema forms', () => {
    const copy = () => JSON.parse(JSON.stringify(schemas)) as Record<string, Schema>
    const removed = copy()
    delete (removed.Rent.properties as Record<string, Schema>).n
    removed.Rent.required = (removed.Rent.required as string[]).filter((k) => k !== 'n')
    expect(nullsSent(removed).errors).toContain('$.data.areas[0].rent.n: 계약에 없는 필드')

    const loosened = copy()
    ;(loosened.Rent.properties as Record<string, Schema>).n = { anyOf: [{ type: 'integer' }, { type: 'null' }] }
    expect(nullsSent(loosened).missing).toEqual(['Rent.n'])

    const res = recommendNow(P1)
    if (!res.success) throw new Error('목업이 실패했다')
    expect(check({ ...res, meta: { ...res.meta, extra: 1 } }, schemaFor('200'))).toEqual(['$.meta.extra: 계약에 없는 필드'])
    expect(check(1, { type: ['integer', 'null'] })).toEqual([])
    expect(check('x', { type: ['integer', 'null'] })).toEqual(['$: integer|null 아님'])
    expect(check(null, { type: ['integer', 'null'] })).toEqual([])
    expect(check(1, {})).toEqual(['$: 형태를 모르는 스키마'])
  })

  it('marks itself as sample data', () => {
    expect(mockClient.isSample).toBe(true)
  })
})
