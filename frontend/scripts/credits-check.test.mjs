// check:credits의 판정(파일을 읽지 않는 순수 함수). CLI(check-credits.mjs)는 파일을 읽어 이 함수에 넘긴다.
import { describe, expect, it } from 'vitest'
import { checkCredits } from './credits-check.mjs'

const SHA = (c) => c.repeat(40)
const GU = {
  label: '종로구',
  downloaded: true,
  sgg_cd5: '11110',
  source_page: 'https://commons.wikimedia.org/wiki/File:A.jpg',
  author: 'A',
  license: 'CC BY-SA 4.0',
  license_url: 'https://creativecommons.org/licenses/by-sa/4.0',
  edited: '16:10 가운데 맞춤 자르기, 1200×750 축소, WebP 변환',
  checked_at: '2026-11-06',
  webp_sha1: SHA('c'),
  thumb_sha1: SHA('d'),
}
const DONG = {
  label: '관악구 낙성대동',
  downloaded: true,
  adm_cd10: '1162058500',
  source_page: 'https://commons.wikimedia.org/wiki/File:B.jpg',
  file_url: 'https://upload.wikimedia.org/wikipedia/commons/b/b0/B.jpg',
  file_sha1: SHA('f'),
  subject: 'B.jpg',
  author: 'B',
  license: 'CC BY 2.0',
  license_url: 'https://creativecommons.org/licenses/by/2.0',
  edited: '16:10 자르기, 960×600 축소, WebP 변환',
  revision_id: '1',
  checked_at: '2026-11-06',
  reviewer: 'claude 시각 확인',
  webp_sha1: SHA('a'),
  thumb_sha1: SHA('b'),
}
const FILES = [
  { path: 'gu/11110.webp', size: [1200, 750], sha1: SHA('c') },
  { path: 'gu/11110-thumb.webp', size: [240, 150], sha1: SHA('d') },
  { path: 'dong/1162058500.webp', size: [960, 600], sha1: SHA('a') },
  { path: 'dong/1162058500-thumb.webp', size: [240, 150], sha1: SHA('b') },
]
const DONGS = new Map([['1162058500', '관악구 낙성대동']])
const run = (slots, files = FILES) => checkCredits({ slots, dongNames: DONGS, files, today: '2026-11-06' })
const OK = { 'gu/1111': GU, 'dong/1162058500': DONG }

describe('checkCredits', () => {
  it('passes when files and downloaded entries match', () => {
    expect(run(OK)).toEqual([])
  })

  it('names a file without an entry and an entry without its file', () => {
    expect(run({ 'gu/1111': GU })).toEqual(expect.arrayContaining([expect.stringContaining('dong/1162058500.webp: 받은 사진 항목')]))
    expect(run(OK, FILES.slice(0, 3))).toEqual([expect.stringContaining('dong/1162058500: 파일 없음')])
  })

  it('catches a photo swapped under an existing credit (sha1)', () => {
    const files = FILES.map((f) => (f.path === 'dong/1162058500.webp' ? { ...f, sha1: SHA('e') } : f))
    expect(run(OK, files)).toEqual([expect.stringContaining('sha1')])
  })

  it('catches a wrong pixel size', () => {
    const files = FILES.map((f) => (f.path === 'gu/11110.webp' ? { ...f, size: [1200, 800] } : f))
    expect(run(OK, files)).toEqual([expect.stringContaining('크기 1200×800')])
  })

  it.each([
    ['a future check date', { checked_at: '2099-12-31' }, '미래'],
    ['an impossible date', { checked_at: '2026-02-30' }, '날짜가 아님'],
    ['a subject’s PD mark as licence', { license: 'PD-structure', license_url: null }, '쓸 수 없는 라이선스'],
    ['a US-only PD', { license: 'PD-1923', license_url: null }, '쓸 수 없는 라이선스'],
    ['a licence link for another licence', { license_url: 'https://creativecommons.org/licenses/by-sa/2.0' }, '맞지 않음'],
    ['no licence link for CC', { license_url: null }, '라이선스 주소'],
    ['no edits noted', { edited: '' }, '손질 내역'],
    ['no revision for a Commons file', { revision_id: undefined }, 'revision_id'],
    ['a name that differs from the boundary file', { label: '관악구 낙성대' }, '경계 파일'],
    ['no photo hashes', { webp_sha1: undefined }, 'sha1'],
    ['an unfilled author placeholder', { author: 'Korea.net (Photographer name)' }, '빈칸'],
    ['a US-only PD short name', { license: 'PD-Pre1978', license_url: null }, '쓸 수 없는 라이선스'],
  ])('rejects %s', (_, change, message) => {
    expect(run({ ...OK, 'dong/1162058500': { ...DONG, ...change } })).toEqual(expect.arrayContaining([expect.stringContaining(message)]))
  })

  it('does not ask a KOGL (non-Commons) source for a revision id', () => {
    const kogl = { ...DONG, source_page: 'https://www.seoul.go.kr/photo/1', license: '공공누리 제1유형', license_url: 'https://www.kogl.or.kr/info/licenseType1.do', revision_id: undefined, subject: '낙성대 공원' }
    expect(run({ ...OK, 'dong/1162058500': kogl })).toEqual([])
  })

  it('binds gu photos to their files by sha1 too (R1-07)', () => {
    const files = FILES.map((f) => (f.path === 'gu/11110.webp' ? { ...f, sha1: SHA('e') } : f))
    expect(run(OK, files)).toEqual([expect.stringContaining('sha1')])
    expect(run({ ...OK, 'gu/1111': { ...GU, webp_sha1: undefined } })).toEqual(expect.arrayContaining([expect.stringContaining('sha1')]))
  })

  it('accepts only https licence links, also for public domain (R1-08)', () => {
    const pd = { ...GU, license: 'Public domain', license_url: 'javascript:alert(1)' }
    expect(run({ ...OK, 'gu/1111': pd })).toEqual([expect.stringContaining('https')])
  })

  it('asks a non-Commons source for its work title (R1-13)', () => {
    const kogl = { ...DONG, source_page: 'https://www.seoul.go.kr/photo/1', license: '공공누리 제1유형', license_url: 'https://www.kogl.or.kr/info/licenseType1.do', revision_id: undefined, subject: undefined, file_url: undefined, file_sha1: undefined }
    expect(run({ ...OK, 'dong/1162058500': kogl })).toEqual([expect.stringContaining('작품 제목')])
    expect(run({ ...OK, 'dong/1162058500': { ...kogl, subject: '낙성대 공원' } })).toEqual([])
  })

  it.each([
    ['no original sha1', { file_sha1: undefined }, '원본 sha1'],
    ['a file URL outside Commons', { file_url: 'https://example.org/B.jpg' }, 'file_url'],
    ['a subject that is not the source file', { subject: 'C.jpg' }, '원본 페이지의 파일'],
  ])('ties a Commons dong entry to one source file: rejects %s (R2-06)', (_, change, message) => {
    expect(run({ ...OK, 'dong/1162058500': { ...DONG, ...change } })).toEqual(expect.arrayContaining([expect.stringContaining(message)]))
  })


  // 사용자가 직접 준 사진(출처·라이선스를 사용자가 확인하지 않기로 함, 2026-11-10). 지어낸 라이선스 대신 그대로 적는다.
  const USER = { ...DONG, source_page: undefined, file_url: undefined, license: '사용자 제공(라이선스 미확인)', license_url: undefined, revision_id: undefined, author: '사용자 제공', subject: '목4동 전통시장', provided_by_user: true }
  it('accepts a user-provided photo only when it is marked as such (no invented licence)', () => {
    expect(run({ ...OK, 'dong/1162058500': USER })).toEqual([])
    expect(run({ ...OK, 'dong/1162058500': { ...USER, provided_by_user: undefined } })).toEqual(expect.arrayContaining([expect.stringContaining('라이선스')]))
    expect(run({ ...OK, 'dong/1162058500': { ...USER, license: 'CC BY 4.0' } })).toEqual(expect.arrayContaining([expect.stringContaining('사용자 제공')]))
    expect(run({ ...OK, 'dong/1162058500': { ...USER, subject: undefined } })).toEqual(expect.arrayContaining([expect.stringContaining('작품 제목')]))
  })

  it('rejects two entries pointing at the same file', () => {
    expect(run({ ...OK, 'gu/9999': { ...GU, label: '가짜' } })).toEqual(expect.arrayContaining([expect.stringContaining('같은 파일')]))
  })
})
