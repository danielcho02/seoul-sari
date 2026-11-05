import { describe, expect, it } from 'vitest'
import { fieldErrorsFromApi, INITIAL_FORM, PRESET_DESTINATIONS, SERVER_FIELD_ERROR, toRequest, validateForm, type FormValues } from './form'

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
