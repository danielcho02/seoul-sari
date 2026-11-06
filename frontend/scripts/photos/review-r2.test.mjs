// PR #67 리뷰 2라운드 코멘트(R2-xx)에 대한 시험. 순수 함수만.
import { describe, expect, it } from 'vitest'
import { checkCredits } from '../credits-check.mjs'
import { creditEntry, editsOf } from './entry.mjs'
import { licenceVerdict, pageVerdict } from './license.mjs'

const meta = (LicenseShortName, extra = {}) => ({ LicenseShortName, ...extra })

describe('R2-01 찍힌 대상의 PD 틀 + 사진의 CC 라이선스', () => {
  // File:Gyeyang Station logo.jpg 꼴(2026-11-06 검토자가 확인한 실제 페이지).
  it.each(['{{PD-trivial}}', '{{PD-textlogo}}', '{{PD-text logo}}', '{{PD-ineligible}}', '{{Licensed-TOO|PD-textlogo|cc-by-sa-3.0}}'])(
    'does not record "Public domain" for %s + {{self|cc-by-sa-3.0}}; a person names the photo licence',
    (subject) => {
      const wikitext = `${subject}\n{{self|cc-by-sa-3.0}}`
      expect(pageVerdict({ meta: meta('Public domain'), wikitext }).ok).toBe(false)
      expect(pageVerdict({ meta: meta('Public domain'), wikitext, pick: { license: 'CC BY-SA 3.0' } })).toMatchObject({ ok: true, licence: 'CC BY-SA 3.0' })
    },
  )

  it('refuses a public-domain verdict whenever an attribution licence template is also on the page', () => {
    expect(pageVerdict({ meta: meta('Public domain'), wikitext: '{{PD-old}}\n{{cc-by-4.0}}' }).ok).toBe(false)
  })
})

describe('R2-02 라이선스 주소는 https', () => {
  it('prefers the canonical https link over an http LicenseUrl', () => {
    expect(pageVerdict({ meta: meta('CC0', { LicenseUrl: 'http://creativecommons.org/publicdomain/zero/1.0/deed.en' }), wikitext: '{{self|cc-zero}}' }).licenceUrl).toBe(
      'https://creativecommons.org/publicdomain/zero/1.0/',
    )
    expect(pageVerdict({ meta: meta('KOGL Type 1', { LicenseUrl: 'http://www.kogl.or.kr/info/licenseType1.do' }), wikitext: '{{KOGL}}' }).licenceUrl).toBe(
      'https://www.kogl.or.kr/info/licenseType1.do',
    )
  })

  it('upgrades an http LicenseUrl it cannot rebuild', () => {
    expect(pageVerdict({ meta: meta('CC BY-SA 3.0 igo', { LicenseUrl: 'http://creativecommons.org/licenses/by-sa/3.0/igo/' }), wikitext: '{{cc-by-sa-3.0-igo}}' }).licenceUrl).toMatch(/^https:/)
  })
})

describe('R2-03 분쟁·잘못된 라이선스 틀과 분류', () => {
  it.each(['{{Wrong license}}', '{{Disputed}}', '{{Unfree Flickr file}}', '{{PD-USonly}}'])('rejects %s', (tag) => {
    expect(pageVerdict({ meta: meta('CC BY 2.0'), wikitext: `{{cc-by-2.0}}\n${tag}` }).ok).toBe(false)
  })

  it.each(['Category:Copyright violations', 'Category:Items with disputed copyright information', 'Category:Deletion requests November 2026', 'Category:Candidates for speedy deletion'])(
    'rejects a page in %s',
    (category) => {
      expect(pageVerdict({ meta: meta('CC BY 2.0'), wikitext: '{{cc-by-2.0}}', categories: [category] }).ok).toBe(false)
    },
  )
})

describe('R2-07 넘겨주기 앞 공백', () => {
  it.each([' #REDIRECT [[File:X.jpg]]', '\n#REDIRECT [[File:X.jpg]]'])('rejects %j', (wikitext) => {
    expect(pageVerdict({ meta: meta('CC BY 2.0'), wikitext }).ok).toBe(false)
  })
})

describe('R2-09 공공누리 유형 목록', () => {
  it('reads ";" lists and ignores a four-digit year', () => {
    expect(licenceVerdict({ shortName: 'KOGL Type 1; 2' }).ok).toBe(false)
    expect(licenceVerdict({ shortName: 'KOGL Type 1 2021' })).toMatchObject({ ok: true, licence: '공공누리 제1유형' })
  })
})

describe('R2-10 변경 표시와 apply가 만드는 항목', () => {
  it.each([
    [{ focus: [0.5, 0.5], crop: [3000, 1875], source: [3000, 4000] }, '16:10 가운데 맞춤 자르기, 960×600 축소, WebP 변환'],
    [{ focus: [0.5, 0.4], crop: [3000, 1875], source: [3000, 4000] }, '16:10 자르기, 960×600 축소, WebP 변환'],
    [{ focus: [0.5, 0.5], crop: [1600, 1000], source: [1600, 1000] }, '960×600 축소, WebP 변환'],
    [{ focus: [0.5, 0.5], crop: [960, 600], source: [1200, 600] }, '16:10 가운데 맞춤 자르기, WebP 변환'],
  ])('editsOf(%j) = %s', (converted, text) => {
    expect(editsOf(converted)).toBe(text)
  })

  it('builds an entry that check:credits accepts (http licence link from Commons included)', () => {
    const adm = '1162058500'
    const entry = creditEntry({
      adm,
      name: '관악구 낙성대동',
      title: 'File:낙성대 3층 석탑.jpg',
      page: {
        descriptionurl: 'https://commons.wikimedia.org/wiki/File:%EB%82%99%EC%84%B1%EB%8C%80_3%EC%B8%B5_%EC%84%9D%ED%83%91.jpg',
        url: 'https://upload.wikimedia.org/wikipedia/commons/2/23/%EB%82%99%EC%84%B1%EB%8C%80_3%EC%B8%B5_%EC%84%9D%ED%83%91.jpg?utm_source=commons.wikimedia.org',
      },
      verdict: pageVerdict({ meta: meta('CC0', { LicenseUrl: 'http://creativecommons.org/publicdomain/zero/1.0/deed.en' }), wikitext: '{{self|cc-zero}}' }),
      author: 'Obldo1',
      converted: { raw_sha1: 'a'.repeat(40), focus: [0.5, 0.55], crop: [3000, 1875], source: [3000, 4000] },
      webp: { hero: 'b'.repeat(40), thumb: 'c'.repeat(40) },
      revid: 939213565,
      date: '2026-11-07',
      reviewer: 'claude 시각 확인',
      pick: {},
    })
    expect(entry.file_url).toBe('https://upload.wikimedia.org/wikipedia/commons/2/23/%EB%82%99%EC%84%B1%EB%8C%80_3%EC%B8%B5_%EC%84%9D%ED%83%91.jpg')
    const problems = checkCredits({
      slots: { [`dong/${adm}`]: entry },
      dongNames: new Map([[adm, '관악구 낙성대동']]),
      files: [
        { path: `dong/${adm}.webp`, size: [960, 600], sha1: 'b'.repeat(40) },
        { path: `dong/${adm}-thumb.webp`, size: [240, 150], sha1: 'c'.repeat(40) },
      ],
      today: '2026-11-07',
    })
    expect(problems).toEqual([])
  })
})
