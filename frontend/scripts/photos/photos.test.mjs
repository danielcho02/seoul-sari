// 사진 수집 도구의 판정 함수(라이선스·동 경계). 파일·네트워크를 쓰지 않는 순수 함수만 시험한다.
import { describe, expect, it } from 'vitest'
import { circleFor, inside } from './geo.mjs'
import { flickrReviewed, licenceVerdict, pageVerdict, templatesOf } from './license.mjs'
import { allowedDownload, authorOf, authorPlaceholder, escapeHtml, plainText } from './safe.mjs'

// 2026-11-06에 읽은 실제 Commons 파일 페이지의 라이선스 부분(gu/1159 동작구, gu/1165 서초구, gu/1117 용산구).
const DONGJAK = '=={{int:license-header}}==\n{{Licensed-FoP|{{PD-structure|KOR}}|{{self|cc-by-sa-3.0}}}}\n'
const BANPO =
  '|Source = [[Flickr]]: [https://www.flickr.com/photos/30042061@N03/4934265361 Han River (36)]\n' +
  '|Permission = {{Licensed-FoP|{{PD-structure|KOR}}|{{User:Flickr upload bot/upload|date=11:22, 16 December 2012 (UTC)|reviewer=Glabb}}\n{{cc-by-2.0}}}}'
const NAMSAN =
  '=={{int:license-header}}==\n{{cc-by-sa-2.0}}\n{{FlickreviewR|status=passed|author=travel oriented|sourceurl=https://flickr.com/photos/99958070@N02/9595148285|reviewdate=2019-09-26 03:39:27|reviewlicense=cc-by-sa-2.0|reviewer=FlickreviewR 2}}'
const meta = (LicenseShortName, extra = {}) => ({ LicenseShortName, ...extra })
// 2026-11-06에 읽은 Korea.net(대한민국 정부) Flickr 사진 페이지 일부. {{Korea.net}} 틀이 없다.
const BUKAK =
  'Official Photographer : Jeon Han\nThis official Republic of Korea photograph is being made available only for publication by news organizations and/or for personal printing by the subject(s) of the photograph. The photograph may not be manipulated in any way.\n' +
  '|source=https://www.flickr.com/photos/koreanet/51989517078/\n{{cc-by-sa-2.0}}{{FlickreviewR|status=passed|author=KOREA.NET - Official page of the Republic of Korea|sourceurl=https://flickr.com/photos/42438955@N05/51989517078|reviewlicense=cc-by-sa-2.0|reviewer=FlickreviewR 2}}'
const PLUM =
  "플리커 채널 'Republic of Korea'에 게재되는 대한민국정부 사진은 올바른 저작권 이름 (촬영자 / 상기 명기된 기관)으로 표기한 이후 보도 혹은 공익목적으로 사용하실 수 있습니다.\n" +
  '| Source = [https://www.flickr.com/photos/koreanet/55130118258/ Plum blossoms]\n{{cc-by-sa-4.0}}\n{{FlickreviewR|status=passed|sourceurl=https://flickr.com/photos/42438955@N05/55130118258|reviewlicense=cc-by-sa-4.0|reviewer=FlickreviewR 2}}'

describe('licenceVerdict (plan: 허용 CC0·PD·CC BY·CC BY-SA·공공누리 1유형)', () => {
  it.each([
    'CC0',
    'CC0 1.0',
    'Public domain',
    'PD-self',
    'CC BY 2.0',
    'CC BY 4.0',
    'CC BY-SA 3.0',
    'CC BY-SA 4.0',
    'cc-by-sa-2.0',
    'CC BY 3.0 IGO',
    'KOGL Type 1',
    '공공누리 제1유형',
  ])('accepts %s', (shortName) => {
    expect(licenceVerdict({ shortName })).toMatchObject({ ok: true })
  })

  it.each([
    ['CC BY-NC 2.0', 'NC'],
    ['CC BY-NC-SA 4.0', 'NC'],
    ['CC BY-ND 4.0', 'ND'],
    ['CC BY-NC-ND 2.0', 'NC'],
    ['GFDL', 'GFDL'],
    ['GFDL 1.2', 'GFDL'],
    ['KOGL Type 2', '공공누리 2'],
    ['공공누리 제4유형', '공공누리 4'],
    ['Attribution', '알 수 없음'],
    ['', '알 수 없음'],
    [undefined, '알 수 없음'],
  ])('rejects %s (%s)', (shortName, reason) => {
    const v = licenceVerdict({ shortName })
    expect(v.ok).toBe(false)
    expect(v.reason).toContain(reason)
  })

  it('reads the machine licence code when the short name is missing', () => {
    expect(licenceVerdict({ shortName: '', license: 'cc-by-sa-4.0' })).toMatchObject({ ok: true })
    expect(licenceVerdict({ shortName: '', license: 'cc-by-nc-2.0' })).toMatchObject({ ok: false })
  })

  it('rejects when any field says non-commercial or no-derivatives, even if the short name looks free', () => {
    expect(licenceVerdict({ shortName: 'CC BY 2.0', usageTerms: 'Creative Commons Attribution-NonCommercial 2.0' }).ok).toBe(false)
    expect(licenceVerdict({ shortName: 'CC BY 4.0', usageTerms: 'Attribution No Derivatives' }).ok).toBe(false)
  })

  it('judges by the short name when there is one (another free field does not rescue it)', () => {
    expect(licenceVerdict({ shortName: 'GFDL', license: 'cc-by-sa-3.0' }).ok).toBe(false)
    expect(licenceVerdict({ shortName: 'Fair use', license: 'cc-by-4.0' }).ok).toBe(false)
  })

  it('catches NC written with a space or in Korean, and US-only PD as a short name', () => {
    expect(licenceVerdict({ shortName: 'CC BY 2.0', usageTerms: 'Attribution Non Commercial' }).ok).toBe(false)
    expect(licenceVerdict({ shortName: 'CC BY 2.0', usageTerms: '상업적 이용 금지' }).ok).toBe(false)
    expect(licenceVerdict({ shortName: 'PD-US' }).ok).toBe(false)
  })

  it('rejects a subject’s public-domain mark or other US-only PD given as the photo licence', () => {
    for (const shortName of ['PD-structure', 'PD-Art', 'PD-1923', 'PD-NASA', 'PD-ineligible-USonly']) expect(licenceVerdict({ shortName }).ok).toBe(false)
  })

  it('rejects KOGL when more than one type is named, and names the reason without typos', () => {
    expect(licenceVerdict({ shortName: 'KOGL Type 1, 2' }).ok).toBe(false)
    expect(licenceVerdict({ shortName: 'KOGL Type 1', usageTerms: 'KOGL Type 4' }).ok).toBe(false)
    expect(licenceVerdict({ shortName: '공공누리' }).reason).toBe('공공누리 유형 불명')
  })
})

describe('templatesOf / flickrReviewed (Commons 파일 페이지)', () => {
  it('lists the innermost templates, including the ones nested in Licensed-FoP', () => {
    expect(templatesOf(DONGJAK)).toEqual(['{{int:license-header}}', '{{PD-structure|KOR}}', '{{self|cc-by-sa-3.0}}'])
  })

  it.each([
    ['FlickreviewR passed', NAMSAN],
    ['FlickreviewR pass-change', '{{FlickreviewR|status=pass-change|reviewlicense=cc-by-2.0|reviewer=FlickreviewR 2}}'],
    ['FlickreviewR passed_changed', '{{FlickreviewR|status=passed_changed|reviewlicense=cc-by-2.0|reviewer=FlickreviewR 2}}'],
    ['flickrreview with reviewer and date', '{{flickrreview|Glabb|2012-12-16}}'],
    ['LicenseReview with reviewer and date', '{{LicenseReview|https://flickr.com/x|Glabb|2012-12-16}}'],
    ['Flickr upload bot with a reviewer', BANPO],
  ])('accepts %s', (_, text) => {
    expect(flickrReviewed(text)).toBe(true)
  })

  it.each([
    ['no review at all', '{{cc-by-2.0}}'],
    ['flickrreview still pending', '{{flickrreview}}'],
    ['LicenseReview still pending', '{{LicenseReview}}'],
    ['flickrreview failed (third parameter is the bad licence)', '{{flickrreview|Example|2026-11-06|cc-by-nc-sa-2.0}}'],
    ['FlickreviewR failed', '{{FlickreviewR|status=fail|reviewlicense=cc-by-nc-2.0}}'],
    ['FlickreviewR passed on a non-free licence', '{{FlickreviewR|status=passed|reviewlicense=cc-by-nc-2.0}}'],
    ['Flickr upload bot without a reviewer', '{{User:Flickr upload bot/upload|date=2012}}'],
    ['FlickreviewR status that Commons does not define (passed-changed)', '{{FlickreviewR|status=passed-changed|reviewlicense=cc-by-2.0}}'],
    ['FlickreviewR status that Commons does not define (pass_change)', '{{FlickreviewR|status=pass_change|reviewlicense=cc-by-2.0}}'],
  ])('rejects %s', (_, text) => {
    expect(flickrReviewed(text)).toBe(false)
  })
})

describe('pageVerdict (적기 직전 원본 페이지 다시 읽기)', () => {
  it('takes a plain self-licensed photo as is', () => {
    expect(pageVerdict({ meta: meta('CC BY-SA 4.0'), wikitext: '{{self|cc-by-sa-4.0}}' })).toMatchObject({
      ok: true,
      licence: 'CC BY-SA 4.0',
      licenceUrl: 'https://creativecommons.org/licenses/by-sa/4.0',
    })
  })

  it('does not trust "Public domain" when the page licenses the building, not the photo (Licensed-FoP)', () => {
    const v = pageVerdict({ meta: meta('Public domain'), wikitext: DONGJAK })
    expect(v.ok).toBe(false)
    expect(v.reason).toContain('picks에 license')
  })

  it('uses the photo licence a person read from the page, only if that licence template is on the page', () => {
    expect(pageVerdict({ meta: meta('Public domain'), wikitext: DONGJAK, pick: { license: 'CC BY-SA 3.0' } })).toMatchObject({
      ok: true,
      licence: 'CC BY-SA 3.0',
      licenceUrl: 'https://creativecommons.org/licenses/by-sa/3.0',
    })
    expect(pageVerdict({ meta: meta('Public domain'), wikitext: DONGJAK, pick: { license: 'CC BY 4.0' } }).ok).toBe(false)
  })

  it('rejects NC/ND licence templates even when the metadata says CC BY', () => {
    expect(pageVerdict({ meta: meta('CC BY 2.0'), wikitext: '{{cc-by-2.0}}{{cc-by-nc-2.0}}' }).ok).toBe(false)
  })

  it('blocks Korea.net (Republic of Korea government) Flickr photos without the Korea.net template too', () => {
    for (const [text, licence] of [
      [BUKAK, 'CC BY-SA 2.0'],
      [PLUM, 'CC BY-SA 4.0'],
    ]) {
      const v = pageVerdict({ meta: meta(licence), wikitext: text })
      expect(v.ok).toBe(false)
      expect(v.reason).toContain('Korea.net')
    }
  })

  it('takes a person’s photo licence only when it is exactly one of the licence templates, never the subject’s PD', () => {
    for (const license of ['PD', 'PD-structure', 'Public domain', 'CC BY-SA 3'])
      expect(pageVerdict({ meta: meta('Public domain'), wikitext: DONGJAK, pick: { license } }).ok).toBe(false)
  })

  it('rejects pages marked for deletion or missing source/permission (출처 불명)', () => {
    for (const tag of ['{{No source since|month=November|day=1|year=2026}}', '{{No permission since|month=November}}', '{{delete|reason=copyvio}}', '{{Copyvio|1=x}}', '{{speedydelete|x}}', '{{Dw no source since|month=x}}'])
      expect(pageVerdict({ meta: meta('CC BY-SA 4.0'), wikitext: `{{self|cc-by-sa-4.0}}\n${tag}` }).ok).toBe(false)
  })

  it('rejects other US-only PD templates', () => {
    for (const tag of ['{{PD-1923}}', '{{PD-NASA}}', '{{PD-ineligible-USonly}}'])
      expect(pageVerdict({ meta: meta('Public domain'), wikitext: tag }).ok).toBe(false)
  })

  it('blocks the Korea.net licence (its description restricts use; user decision D1 drops these photos)', () => {
    const v = pageVerdict({ meta: meta('CC BY-SA 2.0'), wikitext: '=={{int:license-header}}==\n\n{{Korea.net}}\n' })
    expect(v.ok).toBe(false)
    expect(v.reason).toContain('Korea.net')
  })

  it('treats short Flickr links, [[Flickr]] and Flickr review templates as Flickr imports', () => {
    for (const text of ['|source=https://flic.kr/p/abc\n{{cc-by-2.0}}', '|Source=[[Flickr]]\n{{cc-by-2.0}}', '{{cc-by-2.0}}{{flickrreview}}'])
      expect(pageVerdict({ meta: meta('CC BY 2.0'), wikitext: text }).ok).toBe(false)
  })

  it('does not take a Flickr review whose reviewed licence differs from the licence now on the page', () => {
    const text = '|source=https://flickr.com/x\n{{cc-by-sa-2.0}}{{FlickreviewR|status=passed_changed|reviewlicense=cc-by-2.0}}'
    expect(pageVerdict({ meta: meta('CC BY-SA 2.0'), wikitext: text }).ok).toBe(false)
  })

  it('lists freedom-of-panorama warnings as notes for the review sheet, without blocking', () => {
    const v = pageVerdict({ meta: meta('CC BY-SA 4.0'), wikitext: '{{self|cc-by-sa-4.0}}\n{{NoFoP-South Korea}}' })
    expect(v.ok).toBe(true)
    expect(v.notes).toEqual(['{{NoFoP-South Korea}}'])
  })

  it('keeps the jurisdiction in ported CC licence links', () => {
    expect(pageVerdict({ meta: meta('CC BY-SA 3.0 de'), wikitext: '{{cc-by-sa-3.0-de}}' }).licenceUrl).toBe('https://creativecommons.org/licenses/by-sa/3.0/de')
  })

  it('rejects US-only public domain, but not a user’s own PD release (PD-user-w, gu/1147)', () => {
    expect(pageVerdict({ meta: meta('Public domain'), wikitext: '{{PD-Art|PD-US-expired}}' }).ok).toBe(false)
    expect(pageVerdict({ meta: meta('Public domain'), wikitext: '{{PD-1996}}' }).ok).toBe(false)
    expect(pageVerdict({ meta: meta('Public domain'), wikitext: '{{PD-US-not renewed}}' }).ok).toBe(false)
    expect(pageVerdict({ meta: meta('Public domain'), wikitext: '{{PD-US}}' }).ok).toBe(false)
    expect(pageVerdict({ meta: meta('Public domain'), wikitext: '{{PD-USGov-Military}}' }).ok).toBe(false)
    expect(pageVerdict({ meta: meta('Public domain'), wikitext: '{{PD-user-w|en|English Wikipedia|Bcody80}}' }).ok).toBe(true)
  })

  it('needs a passed Flickr review (or a person’s note) for files that came from Flickr', () => {
    const flickr = '|Source = https://www.flickr.com/photos/1/2\n{{cc-by-2.0}}'
    expect(pageVerdict({ meta: meta('CC BY 2.0'), wikitext: flickr }).ok).toBe(false)
    expect(pageVerdict({ meta: meta('CC BY 2.0'), wikitext: `${flickr}{{flickrreview}}` }).ok).toBe(false)
    expect(pageVerdict({ meta: meta('CC BY 2.0'), wikitext: flickr, pick: { flickr_checked: 'Flickr 원본 CC BY 2.0 확인' } }).ok).toBe(true)
    expect(pageVerdict({ meta: meta('CC BY-SA 2.0'), wikitext: NAMSAN }).ok).toBe(true)
    expect(pageVerdict({ meta: meta('Public domain'), wikitext: BANPO, pick: { license: 'CC BY 2.0' } })).toMatchObject({ ok: true, licence: 'CC BY 2.0' })
  })
})

describe('safe (내려받기 주소, 검수표 글자)', () => {
  it('allows only https Commons file hosts', () => {
    expect(allowedDownload('https://upload.wikimedia.org/wikipedia/commons/2/23/a.jpg')).toBe(true)
    expect(allowedDownload('https://thumb.wikimedia.org/a.jpg')).toBe(true)
    expect(allowedDownload('http://upload.wikimedia.org/a.jpg')).toBe(false)
    expect(allowedDownload('https://upload.wikimedia.org.evil.example/a.jpg')).toBe(false)
    expect(allowedDownload('https://example.org/a.jpg')).toBe(false)
    expect(allowedDownload('not a url')).toBe(false)
  })

  it('uses the attribution the licensor asked for before the Artist field, and flags an unfilled placeholder', () => {
    expect(authorOf({ Artist: '<a href="x">Kim</a>', Attribution: 'Kim Minsu / Seoul' })).toBe('Kim Minsu / Seoul')
    // gu/1150의 실제 Attribution 칸: 틀이 적어 둔 빈칸(Photographer name)이 그대로 있다.
    const real = authorOf({ Artist: 'korea.net', Attribution: 'Korea.net / Korean Culture and Information Service (Photographer name)' })
    expect(authorPlaceholder(real)).toBe(true)
    expect(authorPlaceholder('Korea.net / Korean Culture and Information Service (Kim Sunjoo)')).toBe(false)
    expect(authorOf({ Artist: '<a href="//commons.wikimedia.org/wiki/User:Glabb">Glabb</a>' })).toBe('Glabb')
    // 태그 자리는 빈칸(R3-09).
    expect(plainText('a &amp; b<br>c')).toBe('a & b c')
  })

  it('escapes every HTML-significant character', () => {
    expect(escapeHtml(`<img src=x onerror="a('b')">&`)).toBe('&#60;img src=x onerror=&#34;a(&#39;b&#39;)&#34;&#62;&#38;')
    expect(escapeHtml(undefined)).toBe('')
  })
})

// 가로 0~2, 세로 0~2 정사각형에 가운데(0.5~1.5) 구멍이 난 동.
const SQUARE_WITH_HOLE = {
  type: 'Polygon',
  coordinates: [
    [[0, 0], [2, 0], [2, 2], [0, 2], [0, 0]],
    [[0.5, 0.5], [1.5, 0.5], [1.5, 1.5], [0.5, 1.5], [0.5, 0.5]],
  ],
}

describe('inside (동 경계 안 판정)', () => {
  it('counts a point in the ring but not in the hole', () => {
    expect(inside([0.25, 0.25], SQUARE_WITH_HOLE)).toBe(true)
    expect(inside([1, 1], SQUARE_WITH_HOLE)).toBe(false)
    expect(inside([3, 1], SQUARE_WITH_HOLE)).toBe(false)
  })

  it('handles MultiPolygon parts', () => {
    const multi = { type: 'MultiPolygon', coordinates: [[[[0, 0], [1, 0], [1, 1], [0, 1], [0, 0]]], [[[5, 5], [6, 5], [6, 6], [5, 6], [5, 5]]]] }
    expect(inside([5.5, 5.5], multi)).toBe(true)
    expect(inside([3, 3], multi)).toBe(false)
  })
})

describe('circleFor (Commons 좌표 검색 원)', () => {
  it('covers the whole bounding box and stays within the API limit of 10 km', () => {
    const c = circleFor({ type: 'Polygon', coordinates: [[[126.9, 37.5], [126.91, 37.5], [126.91, 37.51], [126.9, 37.51], [126.9, 37.5]]] })
    expect(c.lat).toBeCloseTo(37.505)
    expect(c.lng).toBeCloseTo(126.905)
    // 대각선 약 1.42km의 절반보다 크다.
    expect(c.radius).toBeGreaterThan(700)
    expect(c.radius).toBeLessThanOrEqual(10_000)
  })
})

// FlickreviewR의 reviewlicense는 Commons 틀 이름(cc-zero, cc-by-sa-4.0)으로 적힌다.
// 실제 사례: File:Baekje Stone Chamber Tombs in Bangi-dong 1.jpg(CC0, 2021-05-22 검토 통과)가 막혔다.
describe('FlickreviewR reviewlicense 틀 이름', () => {
  const review = (licence) =>
    `{{FlickreviewR|status=passed|sourceurl=https://flickr.com/photos/x/1|reviewdate=2021-05-22|reviewlicense=${licence}|reviewer=FlickreviewR 2}}`

  it.each(['cc-zero', 'cc0', 'cc-by-sa-4.0', 'cc-by-2.0'])('accepts a passed review on %s', (licence) => {
    expect(flickrReviewed(review(licence))).toBe(true)
  })

  it.each(['cc-by-nc-2.0', 'cc-by-nd-2.0', 'all-rights-reserved'])('still rejects a passed review on %s', (licence) => {
    expect(flickrReviewed(review(licence))).toBe(false)
  })

  it('passes a CC0 Flickr photo whose review says cc-zero', () => {
    const wikitext = `|source=https://www.flickr.com/photos/x/1\n{{cc-zero}}\n${review('cc-zero')}`
    expect(pageVerdict({ meta: meta('CC0'), wikitext })).toMatchObject({ ok: true, licence: 'CC0', flickr: true })
  })
})
