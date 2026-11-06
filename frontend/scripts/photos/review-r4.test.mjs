// PR #67 리뷰 4라운드 코멘트(R4-xx)에 대한 시험. 순수 함수만.
import { describe, expect, it } from 'vitest'
import { checkCredits } from '../credits-check.mjs'
import { fileInfoQuery } from './common.mjs'
import { licenceVerdict } from './license.mjs'
import { originalsAction } from './provenance.mjs'

describe('R4-01 파일 정보 질의는 50개 모두의 좌표를 받는다', () => {
  it('asks for coordinates with colimit=max (the default 10 drops 40 of 50 files)', () => {
    const q = fileInfoQuery(['File:A.jpg', 'File:B.jpg'])
    expect(q.prop.split('|')).toContain('coordinates')
    expect(q.colimit).toBe('max')
    expect(q.titles).toBe('File:A.jpg|File:B.jpg')
  })
})

describe('R4-02 fetch originals: 공공누리 후보는 Commons에 묻기 전에 가른다', () => {
  const manual = { title: '낙성대공원 전경', sources: ['manual'] }
  const commons = { title: 'File:A.jpg', sources: ['commons-geo'] }

  it('leaves a manual pick alone when a person already placed its raw record', () => {
    expect(originalsAction({ candidate: manual, record: { title: '낙성대공원 전경' }, pickTitle: '낙성대공원 전경' })).toBe('skip')
  })

  it('asks a person to place a manual pick that has no raw record yet', () => {
    expect(originalsAction({ candidate: manual, record: null, pickTitle: '낙성대공원 전경' })).toBe('manual')
    expect(originalsAction({ candidate: manual, record: { title: 'File:Old.jpg' }, pickTitle: '낙성대공원 전경' })).toBe('manual')
  })

  it('sends Commons picks to the live Commons check', () => {
    expect(originalsAction({ candidate: commons, record: null, pickTitle: 'File:A.jpg' })).toBe('commons')
  })
})

describe('R4-03 Commons 동 항목', () => {
  const sha = (c) => c.repeat(40)
  const entry = (adm, file, s) => ({
    label: `구 ${adm}`,
    downloaded: true,
    adm_cd10: adm,
    source_page: `https://commons.wikimedia.org/wiki/File:${file}`,
    file_url: `https://upload.wikimedia.org/wikipedia/commons/a/ab/${file}`,
    file_sha1: sha('f'),
    subject: file.replace(/_/g, ' '),
    author: 'A',
    license: 'CC BY 4.0',
    license_url: 'https://creativecommons.org/licenses/by/4.0',
    edited: 'WebP 변환',
    revision_id: '1',
    checked_at: '2026-11-07',
    reviewer: 'claude 시각 확인',
    webp_sha1: sha(s[0]),
    thumb_sha1: sha(s[1]),
  })
  const run = (slots) =>
    checkCredits({
      slots,
      dongNames: new Map(Object.values(slots).map((e) => [e.adm_cd10, e.label])),
      files: Object.values(slots).flatMap((e) => [
        { path: `dong/${e.adm_cd10}.webp`, size: [960, 600], sha1: e.webp_sha1 },
        { path: `dong/${e.adm_cd10}-thumb.webp`, size: [240, 150], sha1: e.thumb_sha1 },
      ]),
      today: '2026-11-07',
    })
  const one = (e) => run({ [`dong/${e.adm_cd10}`]: e })

  it('passes a canonical Commons entry', () => {
    expect(one(entry('1162058500', 'Nakseongdae_Park.jpg', 'ab'))).toEqual([])
  })

  it('rejects a mobile Commons address instead of skipping the Commons checks', () => {
    const e = entry('1162058500', 'Nakseongdae_Park.jpg', 'ab')
    expect(one({ ...e, source_page: 'https://commons.m.wikimedia.org/wiki/File:Nakseongdae_Park.jpg', revision_id: undefined })).not.toEqual([])
  })

  it('rejects an index.php?title=File: address', () => {
    const e = entry('1162058500', 'Nakseongdae_Park.jpg', 'ab')
    expect(one({ ...e, source_page: 'https://commons.wikimedia.org/w/index.php?title=File:Nakseongdae_Park.jpg' })).not.toEqual([])
  })

  it('rejects one Commons original credited to two dongs', () => {
    const a = entry('1162058500', 'Nakseongdae_Park.jpg', 'ab')
    const b = { ...entry('1162059500', 'Nakseongdae_Park.jpg', 'cd'), file_sha1: 'e'.repeat(40) }
    expect(run({ 'dong/1162058500': a, 'dong/1162059500': b })).toEqual([expect.stringContaining('같은 원본')])
  })
})

describe('R4-04 NC 문구', () => {
  it.each(['Not for commercial use', 'no commercial use', 'No-commercial'])('rejects usage terms "%s"', (usageTerms) => {
    expect(licenceVerdict({ shortName: 'CC BY 4.0', usageTerms }).ok).toBe(false)
  })

  it('still accepts plain CC BY usage terms', () => {
    expect(licenceVerdict({ shortName: 'CC BY 4.0', usageTerms: 'Creative Commons Attribution 4.0' }).ok).toBe(true)
  })
})
