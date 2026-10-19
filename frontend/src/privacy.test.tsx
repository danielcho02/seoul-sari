import { readdirSync, readFileSync, statSync } from 'node:fs'
import { join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { fireEvent, render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import App from './App'
import { createMockRecommend } from './api/mockClient'

// 데이터 규칙 1: 목적지 좌표·주소는 요청 본문에만 쓰고 저장·기록하지 않는다.
const SRC = fileURLToPath(new URL('.', import.meta.url))

function sourceFiles(dir: string): string[] {
  return readdirSync(dir).flatMap((name) => {
    const path = join(dir, name)
    if (statSync(path).isDirectory()) return sourceFiles(path)
    return /\.(ts|tsx)$/.test(name) && !/\.test\.tsx?$/.test(name) && name !== 'test-setup.ts' ? [path] : []
  })
}

afterEach(() => {
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
})

describe('destination privacy', () => {
  it('never writes storage, history or the console during a full search', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => Response.json({ status: 'ok' })))
    const setItem = vi.spyOn(Storage.prototype, 'setItem')
    const pushState = vi.spyOn(window.history, 'pushState')
    const replaceState = vi.spyOn(window.history, 'replaceState')
    const consoleSpies = (['log', 'info', 'warn', 'error', 'debug'] as const).map((m) => vi.spyOn(console, m))
    const cookie = vi.spyOn(Document.prototype, 'cookie', 'set')
    const startUrl = window.location.href
    const user = userEvent.setup()

    render(<App recommend={createMockRecommend(0)} />)
    await user.selectOptions(screen.getByRole('combobox', { name: '목적지' }), '광화문역 (5호선)')
    fireEvent.change(screen.getByRole('slider', { name: '통근' }), { target: { value: '60' } })
    await user.click(screen.getByRole('button', { name: '추천 받기' }))
    const results = screen.getByRole('region', { name: /추천 결과/ })
    await user.click((await within(results).findAllByRole('button', { name: /상세 보기$/ }))[0])

    expect(setItem).not.toHaveBeenCalled()
    expect(localStorage).toHaveLength(0)
    expect(sessionStorage).toHaveLength(0)
    expect(pushState).not.toHaveBeenCalled()
    expect(replaceState).not.toHaveBeenCalled()
    expect(cookie).not.toHaveBeenCalled()
    expect(window.location.href).toBe(startUrl)
    for (const spy of consoleSpies) expect(spy).not.toHaveBeenCalled()
  })

  it('keeps storage, history, console and raw HTML APIs out of the app source', () => {
    const files = sourceFiles(SRC)
    expect(files.length).toBeGreaterThan(5)
    const banned = /\bconsole\.|localStorage|sessionStorage|indexedDB|document\.cookie|pushState|replaceState|dangerouslySetInnerHTML|innerHTML/
    const offenders = files.filter((f) => banned.test(readFileSync(f, 'utf8')))
    expect(offenders).toEqual([])
  })
})
