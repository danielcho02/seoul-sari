// PR #67 리뷰 3라운드 코멘트(R3-xx)에 대한 시험. 순수 함수만.
import { describe, expect, it } from 'vitest'
import { checkCredits } from '../credits-check.mjs'
import { locationOf } from './geo.mjs'
import { flickrReviewed, licenceVerdict, pageVerdict } from './license.mjs'
import { plainText } from './safe.mjs'

const meta = (LicenseShortName) => ({ LicenseShortName })

describe('R3-01 대상 PD + 사진 GFDL', () => {
  // File:Jasz-part-5.JPG, File:Paul Dubois-Military courage.jpg 꼴(검토자가 확인한 실제 페이지).
  it.each(['{{PD-old-100}}\n{{GFDL-self|migration=not-eligible}}', '{{GFDL-self-en}}\n{{PD-old-100}}'])('does not record "Public domain" for %j', (wikitext) => {
    expect(pageVerdict({ meta: meta('Public domain'), wikitext }).ok).toBe(false)
  })

  it('still accepts a page whose only licence templates are public domain', () => {
    expect(pageVerdict({ meta: meta('Public domain'), wikitext: '{{PD-self}}' }).ok).toBe(true)
  })
})

describe('R3-02 file_url도 원본 페이지와 같은 파일', () => {
  const sha = (c) => c.repeat(40)
  const entry = {
    label: '관악구 낙성대동',
    downloaded: true,
    adm_cd10: '1162058500',
    source_page: 'https://commons.wikimedia.org/wiki/File:Nakseongdae_Park.jpg',
    file_url: 'https://upload.wikimedia.org/wikipedia/commons/a/ab/Nakseongdae_Park.jpg',
    file_sha1: sha('f'),
    subject: 'Nakseongdae Park.jpg',
    author: 'A',
    license: 'CC BY 4.0',
    license_url: 'https://creativecommons.org/licenses/by/4.0',
    edited: 'WebP 변환',
    revision_id: '1',
    checked_at: '2026-11-07',
    reviewer: 'claude 시각 확인',
    webp_sha1: sha('a'),
    thumb_sha1: sha('b'),
  }
  const run = (e) =>
    checkCredits({
      slots: { 'dong/1162058500': e },
      dongNames: new Map([['1162058500', '관악구 낙성대동']]),
      files: [
        { path: 'dong/1162058500.webp', size: [960, 600], sha1: sha('a') },
        { path: 'dong/1162058500-thumb.webp', size: [240, 150], sha1: sha('b') },
      ],
      today: '2026-11-07',
    })

  it('passes when the source page, file URL and work title name the same file', () => {
    expect(run(entry)).toEqual([])
  })

  it('rejects a file URL that points at another file', () => {
    expect(run({ ...entry, file_url: 'https://upload.wikimedia.org/wikipedia/commons/c/cd/Completely_Different_Photo.jpg' })).toEqual([
      expect.stringContaining('file_url'),
    ])
  })
})

describe('R3-03 허가 확인 중', () => {
  it.each(['{{Permission received|1=2026110610000000|reason=processing}}', '{{OTRS received|id=1}}'])('rejects %s', (tag) => {
    expect(pageVerdict({ meta: meta('CC BY-SA 4.0'), wikitext: `{{self|cc-by-sa-4.0}}\n${tag}` }).ok).toBe(false)
  })

  it('rejects a page in a "Permission received as of …" category', () => {
    expect(pageVerdict({ meta: meta('CC BY-SA 4.0'), wikitext: '{{self|cc-by-sa-4.0}}', categories: ['Category:Permission received as of 2026-11-06'] }).ok).toBe(false)
  })
})

describe('R3-04 P18·분류 파일의 위치', () => {
  const square = { type: 'Polygon', coordinates: [[[0, 0], [1, 0], [1, 1], [0, 1], [0, 0]]] }
  it.each([
    [{ coords: [0.5, 0.5], sources: ['commons-category'] }, 'inside'],
    [{ coords: [2, 2], sources: ['commons-category'] }, 'outside'],
    [{ coords: null, sources: ['wikidata-p18'] }, 'unverified'],
    [{ coords: null, sources: ['commons-geo'] }, 'inside'],
  ])('%j → %s', ({ coords, sources }, where) => {
    expect(locationOf({ coords, sources, geometry: square })).toBe(where)
  })
})

describe('R3-05 공공누리 "Type 1 and 2"', () => {
  it.each(['KOGL Type 1 and 2', 'KOGL Type 1 & 2', '공공누리 제1 및 2유형'])('rejects %s', (shortName) => {
    expect(licenceVerdict({ shortName }).ok).toBe(false)
  })
})

describe('R3-09 저작자 글자', () => {
  it('keeps a space where tags separated words and decodes numeric entities', () => {
    expect(plainText('<a>X</a><br>Photo by Lee')).toBe('X Photo by Lee')
    expect(plainText('<span>Kim</span><span>김</span> &#91;1&#93; &#x41;')).toBe('Kim 김 [1] A')
  })
})

describe('R3-10 LicenseReview는 검토자와 날짜가 있어야', () => {
  it('does not take a two-field LicenseReview without a date as reviewed', () => {
    expect(flickrReviewed('{{LicenseReview|https://flickr.com/x|Glabb}}')).toBe(false)
  })
})
