import '@testing-library/jest-dom/vitest'
import { cleanup } from '@testing-library/react'
import { afterEach, beforeEach, vi } from 'vitest'

// jsdom 31.1부터 matchMedia를 지원한다. 기본은 기존처럼 좁은 화면·동작 줄이기로 두고,
// 넓은 화면이나 애니메이션을 검증하는 테스트에서만 matchMedia를 따로 지정한다.
beforeEach(() => {
  vi.stubGlobal('matchMedia', undefined)
})

// vitest globals를 끈 상태라 RTL 자동 정리가 돌지 않는다.
afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})
