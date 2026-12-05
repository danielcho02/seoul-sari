import { render, screen, within } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import creditsRaw from '../media/credits.json?raw'
import CreditsPage from './CreditsPage'
import { workTitle, type MediaCredit, type Slots } from './credits'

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
// 목록은 한 번만 찾는다. 항목마다 문서 전체를 다시 찾으면 항목 수의 제곱으로 느려진다(427개 동이면 CI 15초를 넘는다).
const itemsBySlot = () => new Map(items().map((el) => [el.dataset.slot, el]))

describe('workTitle', () => {
  it('reads the Commons file name from the source page, decoded', () => {
    expect(workTitle({ ...DONG['dong/1162058500'], source_page: 'https://commons.wikimedia.org/wiki/File:%EB%82%99%EC%84%B1%EB%8C%80_3%EC%B8%B5_%EC%84%9D%ED%83%91.jpg' })).toBe(
      '낙성대 3층 석탑.jpg',
    )
  })

  it('falls back to the recorded subject, then to 원본, for other sources', () => {
    expect(workTitle({ ...DONG['dong/1162058500'], source_page: 'https://www.example.go.kr/photo/1', subject: '종로 골목' })).toBe('종로 골목')
    expect(workTitle({ ...DONG['dong/1162058500'], source_page: 'https://www.example.go.kr/photo/1' })).toBe('원본')
  })

  it('uses the title the licensor gave (work_title, e.g. the Flickr title) before the Commons file name (R3-10)', () => {
    expect(workTitle({ ...DONG['dong/1162058500'], work_title: 'Han River (36)' })).toBe('Han River (36)')
  })

  it('keeps the raw file name when the address has a broken % escape, instead of breaking the page (R1-16)', () => {
    expect(workTitle({ ...DONG['dong/1162058500'], source_page: 'https://commons.wikimedia.org/wiki/File:100%_bad.jpg' })).toBe('100% bad.jpg')
  })
})

describe('CreditsPage (사진 출처 페이지)', () => {
  it('has a Korean h1 and a link back to the app', () => {
    render(<CreditsPage />)
    expect(screen.getByRole('heading', { level: 1, name: '사진·아파트 좌표 출처' })).toBeInTheDocument()
    expect(screen.getByRole('link', { name: '서울살이로 돌아가기' })).toHaveAttribute('href', '/')
  })

  it('identifies the two coordinate sources and the address matching source', () => {
    render(<CreditsPage slots={{}} />)
    const sources = screen.getByRole('region', { name: '아파트 좌표 출처' })
    for (const [name, url] of [
      ['서울시 공동주택 아파트 정보', 'https://data.seoul.go.kr/dataList/OA-15818/S/1/datasetView.do'],
      ['GIS건물통합정보', 'https://www.data.go.kr/data/15083092/fileData.do'],
      ['공공누리 제1유형(출처표시)', 'https://www.kogl.or.kr/info/licenseType1.do'],
      ['도로명주소 건물DB', 'https://business.juso.go.kr/jst/jstAddressDownload?menu=7'],
    ]) {
      const link = within(sources).getByRole('link', { name: name + ' (새 탭에서 열림)' })
      expect(link).toHaveAttribute('href', url)
      expect(link).toHaveAttribute('target', '_blank')
    }
    expect(sources).toHaveTextContent('2026년 11월 9일 자료)의 공동주택 도형에서 지번별 대표점을 계산')
    expect(sources).toHaveTextContent('2026년 8월 9일 자료의 이용조건을 공공누리 제1유형(출처표시)')
    expect(sources).toHaveTextContent('기본지번으로 도로명주소와 거래 지번을 연결하고, 일치한 서울시 단지의 좌표')
  })

  it('lists every downloaded photo in credits.json, none hand-written', () => {
    render(<CreditsPage />)
    expect(DOWNLOADED.length).toBeGreaterThan(0)
    expect(items()).toHaveLength(DOWNLOADED.length)
    // 받지 않은 슬롯(영상)은 싣지 않는다. 구로구 구 사진은 2026-11-09에 받아 실린다.
    expect(document.querySelector('[data-slot="gu/1153"]')).not.toBeNull()
    expect(SLOTS['video/seoul-loop']?.downloaded).toBe(false)
    expect(document.querySelector('[data-slot="video/seoul-loop"]')).toBeNull()
    expect(screen.queryByText('서울 영상')).not.toBeInTheDocument()
  })

  it('shows name, small photo, author, licence link, source link, edits and check date for each item', () => {
    render(<CreditsPage />)
    const bySlot = itemsBySlot()
    for (const [slot, c] of DOWNLOADED) {
      const li = bySlot.get(slot)!
      expect(li).toHaveTextContent(c.label)
      const thumb = slot.startsWith('gu/') ? `/media/gu/${c.sgg_cd5}-thumb.webp` : `/media/dong/${c.adm_cd10}-thumb.webp`
      expect(li.querySelector('img')).toHaveAttribute('src', thumb)
      expect(li).toHaveTextContent(c.author!)
      // 새 탭으로 열린다는 것은 화면 읽기 프로그램에만 알린다(R1-14).
      if (c.license_url) expect(within(li).getByRole('link', { name: `${c.license} (새 탭에서 열림)` })).toHaveAttribute('href', c.license_url)
      else expect(li).toHaveTextContent(c.license!)
      // 작품 제목(원본 파일 이름)이 원본으로 가는 링크다(CC BY 2.0·3.0은 제목을 적도록 한다).
      if (c.source_page) expect(within(li).getByRole('link', { name: `${workTitle(c)} (새 탭에서 열림)` })).toHaveAttribute('href', c.source_page)
      else expect(li).toHaveTextContent(workTitle(c))
      expect(li).toHaveTextContent(c.edited!)
      expect(li).toHaveTextContent(`확인 ${c.checked_at}`)
    }
  })

  it('shows the title of a user-provided photo as plain text, not a dead link', () => {
    const slot = { label: '양천구 목4동', downloaded: true, adm_cd10: '1147054000', source_page: null, license_url: null, author: '사용자 제공', license: '사용자 제공(라이선스 미확인)', subject: '목4동 전통시장', provided_by_user: true, edited: '자르기', checked_at: '2026-11-10' }
    render(<CreditsPage slots={{ 'dong/1147054000': slot } as Slots} />)
    expect(screen.queryByRole('link', { name: /목4동 전통시장/ })).toBeNull()
    expect(screen.getByText(/목4동 전통시장/)).toBeInTheDocument()
    expect(screen.getByRole('listitem')).toHaveTextContent('사용자 제공(라이선스 미확인)')
  })

  it('always shows the edits of a CC BY-SA photo (변경 표시)', () => {
    render(<CreditsPage />)
    const bySa = DOWNLOADED.filter(([, c]) => /BY-SA/.test(c.license ?? ''))
    expect(bySa.length).toBeGreaterThan(0)
    const bySlot = itemsBySlot()
    for (const [slot, c] of bySa) {
      expect(c.edited).toBeTruthy()
      expect(bySlot.get(slot)).toHaveTextContent(c.edited!)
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
