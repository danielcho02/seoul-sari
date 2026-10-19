import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

// 모듈 안의 싱글턴 Promise를 테스트마다 새로 만든다.
async function freshModule() {
  vi.resetModules()
  return import('./kakao')
}

function sdkScript() {
  return document.head.querySelector<HTMLScriptElement>('script[data-kakao-sdk]')
}

beforeEach(() => {
  sdkScript()?.remove()
})

afterEach(() => {
  vi.unstubAllEnvs()
  vi.unstubAllGlobals()
})

describe('kakaoJsKey', () => {
  it('is empty in tests unless a test turns it on', async () => {
    const { kakaoJsKey } = await freshModule()
    expect(kakaoJsKey()).toBe('')
    vi.stubEnv('KAKAO_JS_KEY', 'js-key')
    expect(kakaoJsKey()).toBe('js-key')
  })
})

describe('loadKakao', () => {
  it('adds the SDK script once with autoload=false and the services library', async () => {
    const { loadKakao } = await freshModule()
    const first = loadKakao('abc 123')
    const second = loadKakao('abc 123')
    expect(second).toBe(first)

    const script = sdkScript()!
    expect(script.src).toBe(
      'https://dapi.kakao.com/v2/maps/sdk.js?appkey=abc%20123&libraries=services&autoload=false',
    )
    expect(document.head.querySelectorAll('script[data-kakao-sdk]')).toHaveLength(1)

    const kakao = { maps: { load: (cb: () => void) => cb() } }
    vi.stubGlobal('kakao', kakao)
    script.dispatchEvent(new Event('load'))
    await expect(first).resolves.toBe(kakao)
  })

  it('gives up after a timeout when the SDK never calls back', async () => {
    vi.useFakeTimers()
    try {
      const { loadKakao, KAKAO_LOAD_TIMEOUT_MS } = await freshModule()
      const first = loadKakao('k')
      const outcome = expect(first).rejects.toThrow('카카오 지도 SDK를 불러오지 못했습니다.')
      await vi.advanceTimersByTimeAsync(KAKAO_LOAD_TIMEOUT_MS)
      await outcome
      expect(sdkScript()).toBeNull()
      expect(loadKakao('k')).not.toBe(first)
    } finally {
      vi.useRealTimers()
    }
  })

  it('rejects and allows a retry when the script fails to load', async () => {
    const { loadKakao } = await freshModule()
    const first = loadKakao('k')
    sdkScript()!.dispatchEvent(new Event('error'))
    await expect(first).rejects.toThrow('카카오 지도 SDK를 불러오지 못했습니다.')
    expect(sdkScript()).toBeNull()
    expect(loadKakao('k')).not.toBe(first)
  })
})
