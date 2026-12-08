import { describe, expect, it } from 'vitest'
import { apiBaseUrl, clientMode, pickClient } from './config'
import { assertApiMode } from './mode'
import { mockClient } from './mockClient'

describe('API configuration from VITE_API_ variables', () => {
  it('defaults to the mock client so the README runbook keeps working without a backend', () => {
    expect(clientMode({})).toBe('mock')
    expect(clientMode({ VITE_API_MODE: '' })).toBe('mock')
    expect(pickClient({})).toBe(mockClient)
  })

  it('uses the real client only for VITE_API_MODE=live (any case, spaces trimmed)', () => {
    expect(clientMode({ VITE_API_MODE: 'live' })).toBe('live')
    expect(clientMode({ VITE_API_MODE: ' LIVE ' })).toBe('live')
    const live = pickClient({ VITE_API_MODE: 'live' })
    expect(live).not.toBe(mockClient)
    expect(live.isSample).toBe(false)
  })

  it('uses the real client when only the API URL is given, so a deploy build with VITE_API_BASE_URL never ships the mock', () => {
    expect(clientMode({ VITE_API_BASE_URL: 'https://abc.execute-api.us-east-1.amazonaws.com' })).toBe('live')
    expect(clientMode({ VITE_API_BASE_URL: 'https://abc.example', VITE_API_MODE: 'mock' })).toBe('mock')
    expect(clientMode({ VITE_API_BASE_URL: '  ' })).toBe('mock')
  })

  it('falls back to the mock for an unknown mode, where the sample banner makes it visible', () => {
    expect(clientMode({ VITE_API_MODE: 'prod' })).toBe('mock')
  })

  it('enables explanations only for an explicitly enabled live client', () => {
    expect(pickClient({ VITE_API_MODE: 'live' }).explainAreas).toBeUndefined()
    expect(pickClient({ VITE_API_MODE: 'live', VITE_API_EXPLANATIONS_ENABLED: 'false' }).explainAreas).toBeUndefined()
    expect(pickClient({ VITE_API_MODE: 'mock', VITE_API_EXPLANATIONS_ENABLED: 'true' }).explainAreas).toBeUndefined()
    expect(pickClient({ VITE_API_MODE: 'live', VITE_API_EXPLANATIONS_ENABLED: 'true' }).explainAreas).toBeTypeOf('function')
  })

  it('trims trailing slashes from the base URL and keeps empty for the dev proxy', () => {
    expect(apiBaseUrl({})).toBe('')
    expect(apiBaseUrl({ VITE_API_BASE_URL: 'https://abc.execute-api.us-east-1.amazonaws.com//' })).toBe(
      'https://abc.execute-api.us-east-1.amazonaws.com',
    )
  })
})

describe('assertApiMode (vite.config.ts checks it before dev and build)', () => {
  it('accepts empty, live and mock in any case', () => {
    for (const value of [undefined, '', ' ', 'live', 'mock', ' LIVE ', 'Mock']) expect(() => assertApiMode(value)).not.toThrow()
  })

  it('fails fast on a typo instead of silently building the mock', () => {
    expect(() => assertApiMode('lvie')).toThrow(/VITE_API_MODE.*lvie.*live.*mock/)
    expect(() => assertApiMode('prod')).toThrow()
  })
})
