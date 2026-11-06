import { render, screen, within } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import creditsRaw from '../media/credits.json?raw'
import CreditsPage from './CreditsPage'
import type { MediaCredit } from './credits'

const SLOTS = (JSON.parse(creditsRaw) as { slots: Record<string, MediaCredit> }).slots
const DOWNLOADED = Object.entries(SLOTS).filter(([slot, c]) => c.downloaded && /^(gu|dong)\//.test(slot))

const DONG: Record<string, MediaCredit> = {
  'dong/1162058500': {
    label: '관악구 낙성대동',
    downloaded: true,
    adm_cd10: '1162058500',
    source_page: 'https://commons.wikimedia.org/wiki/File:Example.jpg',
    author: 'Kim',
    license: 'CC BY-SA 4.0',
    license_url: 'https://creativecommons.org/licenses/by-sa/4.0',
    edited: '16:10 가운데 맞춤 자르기, WebP 변환',
    revision_id: '123',
    checked_at: '2026-11-07',
    reviewer: 'claude 시각 확인',
  },
}

const items = () => screen.getAllByRole('listitem')

describe('CreditsPage (사진 출처 페이지)', () => {
  it('has a Korean h1 and a link back to the app', () => {
    render(<CreditsPage />)
    expect(screen.getByRole('heading', { level: 1, name: '사진 출처' })).toBeInTheDocument()
    expect(screen.getByRole('link', { name: '서울살이로 돌아가기' })).toHaveAttribute('href', '/')
  })

  it('lists every downloaded photo in credits.json, none hand-written', () => {
    render(<CreditsPage />)
    expect(DOWNLOADED.length).toBeGreaterThan(0)
    expect(items()).toHaveLength(DOWNLOADED.length)
    // 받지 않은 슬롯(구로구, 영상)은 싣지 않는다.
    expect(screen.queryByText(/^구로구$/)).not.toBeInTheDocument()
    expect(screen.queryByText('서울 영상')).not.toBeInTheDocument()
  })

  it('shows name, small photo, author, licence link, source link, edits and check date for each item', () => {
    render(<CreditsPage />)
    for (const [slot, c] of DOWNLOADED) {
      const li = items().find((el) => el.dataset.slot === slot)!
      expect(li).toHaveTextContent(c.label)
      expect(li.querySelector('img')).toHaveAttribute('src', `/media/gu/${c.sgg_cd5}-thumb.webp`)
      expect(li).toHaveTextContent(c.author!)
      if (c.license_url) expect(within(li).getByRole('link', { name: c.license! })).toHaveAttribute('href', c.license_url)
      else expect(li).toHaveTextContent(c.license!)
      expect(within(li).getByRole('link', { name: '원본' })).toHaveAttribute('href', c.source_page)
      expect(li).toHaveTextContent(c.edited!)
      expect(li).toHaveTextContent(`확인 ${c.checked_at}`)
    }
  })

  it('always shows the edits of a CC BY-SA photo (변경 표시)', () => {
    render(<CreditsPage />)
    const bySa = DOWNLOADED.filter(([, c]) => /BY-SA/.test(c.license ?? ''))
    expect(bySa.length).toBeGreaterThan(0)
    for (const [slot, c] of bySa) {
      expect(c.edited).toBeTruthy()
      expect(items().find((el) => el.dataset.slot === slot)).toHaveTextContent(c.edited!)
    }
  })

  it('groups dong photos under their gu with the dong thumbnail', () => {
    render(<CreditsPage slots={{ ...SLOTS, ...DONG }} />)
    const gwanak = screen.getByRole('region', { name: '관악구' })
    const li = within(gwanak).getAllByRole('listitem').find((el) => el.dataset.slot === 'dong/1162058500')!
    expect(li).toHaveTextContent('관악구 낙성대동')
    expect(li.querySelector('img')).toHaveAttribute('src', '/media/dong/1162058500-thumb.webp')
    expect(li).toHaveTextContent('확인 2026-11-07')
  })
})
