import { describe, expect, it } from 'vitest'
import specRaw from '../api/openapi.snapshot.json?raw'
import { fieldErrorsFromApi, INITIAL_FORM, NUMBER_FIELDS, parseBuildYear, PRESET_DESTINATIONS, sameField, SERVER_FIELD_ERROR, toRequest, validateForm, type FormValues } from './form'

const snu = PRESET_DESTINATIONS[0]

function values(patch: Partial<FormValues> = {}): FormValues {
  return { ...INITIAL_FORM, destination: snu, ...patch }
}

describe('PRESET_DESTINATIONS', () => {
  it('lists the three persona stations with Seoul coordinates', () => {
    expect(PRESET_DESTINATIONS.map((d) => d.label)).toEqual([
      '서울대입구역 (2호선)',
      '강남역 (2호선·신분당선)',
      '광화문역 (5호선)',
    ])
    for (const d of PRESET_DESTINATIONS) {
      expect(d.lat).toBeGreaterThan(37.4)
      expect(d.lng).toBeGreaterThan(126.7)
    }
  })
})

describe('validateForm', () => {
  it('accepts the P1 defaults once a destination is chosen', () => {
    expect(validateForm(values())).toEqual({})
  })

  it('requires a destination', () => {
    expect(validateForm(values({ destination: null })).destination).toBe('목적지를 고르세요.')
  })

  it.each([
    ['maxDeposit', '', '최대 보증금을 숫자로 입력하세요.'],
    ['maxDeposit', '12a', '최대 보증금을 숫자로 입력하세요.'],
    ['maxDeposit', '60000', '최대 보증금은 0~50,000만원 사이여야 합니다.'],
    ['maxRent', '5', '최대 월세는 10~500만원 사이여야 합니다.'],
    ['maxRent', '-3', '최대 월세를 숫자로 입력하세요.'],
    ['maxCommute', '200', '최대 통근시간은 10~90분 사이여야 합니다.'],
    ['maxCommute', '4.5', '최대 통근시간을 숫자로 입력하세요.'],
  ] as const)('rejects %s=%j', (field, input, message) => {
    expect(validateForm(values({ [field]: input }))[field]).toBe(message)
  })

  it('accepts a deposit of 0 and trims spaces and commas', () => {
    expect(validateForm(values({ maxDeposit: ' 0 ' }))).toEqual({})
    expect(validateForm(values({ maxDeposit: '1,000' }))).toEqual({})
  })

  it('rejects all-zero weights', () => {
    const weights = { cost: 0, commute: 0, station: 0, amenity: 0 }
    expect(validateForm(values({ weights })).weights).toBe('중요도를 하나 이상 0보다 크게 두세요.')
  })
})

describe('toRequest', () => {
  it('builds the Appendix A request body with normalized weights', () => {
    const req = toRequest(values({ maxDeposit: '1,000', weights: { cost: 50, commute: 50, station: 0, amenity: 0 } }))
    expect(req).toEqual({
      destination: { lat: snu.lat, lng: snu.lng },
      budget: { max_deposit: 1000, max_rent: 60 },
      max_commute_min: 40,
      mode: 'subway',
      weights: { cost: 50, commute: 50, station: 0, amenity: 0 },
      area_band: 'le33',
      housing_types: ['apartment', 'officetel', 'rowhouse', 'detached'],
      limit: 10,
    })
  })

  it('does not copy the destination label into the request', () => {
    expect(JSON.stringify(toRequest(values()))).not.toContain('서울대입구역')
  })
})

describe('fieldErrorsFromApi', () => {
  it('maps 422 field paths onto the form fields that produced them', () => {
    expect(
      fieldErrorsFromApi(['destination.lat', 'budget.max_deposit', 'budget.max_rent', 'max_commute_min', 'weights.cost']),
    ).toEqual({
      destination: SERVER_FIELD_ERROR.destination,
      maxDeposit: SERVER_FIELD_ERROR.maxDeposit,
      maxRent: SERVER_FIELD_ERROR.maxRent,
      maxCommute: SERVER_FIELD_ERROR.maxCommute,
      weights: SERVER_FIELD_ERROR.weights,
    })
  })

  it('marks both budget fields for a whole-budget error and ignores paths the form does not edit', () => {
    expect(fieldErrorsFromApi(['budget'])).toEqual({ maxDeposit: SERVER_FIELD_ERROR.maxDeposit, maxRent: SERVER_FIELD_ERROR.maxRent })
    expect(fieldErrorsFromApi(['body', 'limit', 'housing_types', 'mode', 'area_band', 'destinationx'])).toEqual({})
  })

  it('writes Korean messages that do not echo the value', () => {
    for (const message of Object.values(SERVER_FIELD_ERROR)) expect(message).toMatch(/[가-힣]/)
  })
})

// S6b 선호 건축연도(요구 7). 건물 요청에만 들어가고, 비우면 보내지 않는다.
describe('minBuildYear', () => {
  const thisYear = new Date().getFullYear()

  it('starts empty and is optional', () => {
    expect(INITIAL_FORM.minBuildYear).toBe('')
    expect(validateForm(values())).toEqual({})
    expect(parseBuildYear('')).toBeNull()
    expect(parseBuildYear('  ')).toBeNull()
  })

  it('accepts a four-digit year from 1900 to this year', () => {
    expect(validateForm(values({ minBuildYear: '2010' }))).toEqual({})
    expect(validateForm(values({ minBuildYear: String(thisYear) }))).toEqual({})
    expect(parseBuildYear(' 2010 ')).toBe(2010)
  })

  it.each(['1899', String(thisYear + 1), '20a0', '2010.5', '-2000'])('rejects %s with a Korean message', (input) => {
    const errors = validateForm(values({ minBuildYear: input }))
    expect(errors.minBuildYear).toMatch(/건축연도/)
    expect(errors.minBuildYear).not.toContain(input)
  })

  it('never enters the area request', () => {
    expect(toRequest(values({ minBuildYear: '2010' }))).not.toHaveProperty('min_build_year')
  })

  it('maps a 422 on min_build_year back to the field', () => {
    expect(fieldErrorsFromApi(['min_build_year'])).toEqual({ minBuildYear: SERVER_FIELD_ERROR.minBuildYear })
    expect(SERVER_FIELD_ERROR.minBuildYear).toMatch(/[가-힣]/)
  })

  it('compares the field for the open-server-error check', () => {
    expect(sameField(values({ minBuildYear: '2010' }), values({ minBuildYear: '2010' }), 'minBuildYear')).toBe(true)
    expect(sameField(values({ minBuildYear: '2010' }), values({ minBuildYear: '2011' }), 'minBuildYear')).toBe(false)
  })
})

// PRD 5.1: 기본값 한 벌, 목적지 필수, 화면 범위는 API 계약 범위 안. 경계값 거절은 위 validateForm 표가 이미 본다.
describe('PRD 5.1 입력 범위와 기본값', () => {
  type ApiRange = { minimum?: number; maximum?: number }
  const schemas = (JSON.parse(specRaw) as { components: { schemas: Record<string, { properties?: Record<string, ApiRange> }> } }).components.schemas
  // 스키마나 필드 이름이 바뀌면 TypeError 대신 어느 항목이 없는지 말하며 실패한다.
  function apiRange(schema: string, field: string) {
    const range = schemas[schema]?.properties?.[field]
    expect(range, `${schema}.${field} in openapi.snapshot.json`).toBeDefined()
    expect(range?.minimum, `${schema}.${field}.minimum`).toBeTypeOf('number')
    expect(range?.maximum, `${schema}.${field}.maximum`).toBeTypeOf('number')
    return { minimum: range?.minimum ?? NaN, maximum: range?.maximum ?? NaN }
  }

  it('fixes the defaults in one place: P1 budget, 40-minute commute, weights 40/35/15/10/0, ≤33㎡, no build year, no destination', () => {
    expect(INITIAL_FORM).toEqual({
      destination: null,
      maxDeposit: '1000',
      maxRent: '60',
      maxCommute: '40',
      weights: { cost: 40, commute: 35, station: 15, amenity: 10, safety: 0 },
      areaBand: 'le33',
      minBuildYear: '',
    })
  })

  it('cannot request before a destination is chosen, and nothing else is wrong with the defaults', () => {
    expect(validateForm(INITIAL_FORM)).toEqual({ destination: '목적지를 고르세요.' })
  })

  it('accepts the Seoul bounding box edges and rejects coordinates just outside each edge', () => {
    const lat = apiRange('Destination', 'lat')
    const lng = apiRange('Destination', 'lng')
    const errorsAt = (lat: number, lng: number) => validateForm(values({ destination: { label: '목적지', lat, lng } }))
    expect(errorsAt(lat.minimum, lng.minimum)).toEqual({})
    expect(errorsAt(lat.maximum, lng.maximum)).toEqual({})
    for (const [y, x] of [
      [lat.minimum - 0.00001, snu.lng], [lat.maximum + 0.00001, snu.lng],
      [snu.lat, lng.minimum - 0.00001], [snu.lat, lng.maximum + 0.00001],
    ]) expect(errorsAt(y, x)).toEqual({ destination: '서울 안의 목적지를 고르세요.' })
  })

  it('does not need the weights to add up to 100', () => {
    expect(validateForm(values({ weights: { cost: 1, commute: 1, station: 0, amenity: 0 } }))).toEqual({})
  })

  it.each([
    ['maxDeposit', 'Budget', 'max_deposit'],
    ['maxRent', 'Budget', 'max_rent'],
    ['maxCommute', 'AreaRequest', 'max_commute_min'],
  ] as const)('keeps the %s screen range inside the API range of %s.%s', (name, schema, field) => {
    const screen = NUMBER_FIELDS.find((f) => f.name === name)
    expect(screen, `NUMBER_FIELDS entry ${name}`).toBeDefined()
    if (!screen) return
    const api = apiRange(schema, field)
    expect(screen.min).toBeGreaterThanOrEqual(api.minimum)
    expect(screen.max).toBeLessThanOrEqual(api.maximum)
    // 상수가 실제 검증에 쓰이는지: 경계는 받고 한 칸 밖은 거절한다.
    for (const [input, ok] of [[screen.min, true], [screen.max, true], [screen.min - 1, false], [screen.max + 1, false]] as const)
      expect(name in validateForm(values({ [name]: String(input) }))).toBe(!ok)
  })
})
