import '@testing-library/jest-dom/vitest'
import { cleanup } from '@testing-library/react'
import { afterEach } from 'vitest'

// vitest globals를 끈 상태라 RTL 자동 정리가 돌지 않는다.
afterEach(cleanup)
