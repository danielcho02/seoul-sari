// PR #67 리뷰 1라운드 코멘트(R1-xx)에 대한 시험. 파일·네트워크를 쓰지 않는 순수 함수만.
import { describe, expect, it } from 'vitest'
import { flickrReviewed, licenceVerdict, pageVerdict } from './license.mjs'
import { stagedProblem } from './provenance.mjs'
import { authorOf, fileTitle, seoulDate } from './safe.mjs'

const meta = (LicenseShortName) => ({ LicenseShortName })

describe('R1-01 파일 넘겨주기', () => {
  it('rejects a redirect file page instead of judging the target’s metadata alone', () => {
    const v = pageVerdict({ meta: meta('CC BY 3.0'), wikitext: '#REDIRECT [[File:Cityscape of Sanggye-dong.jpg]]' })
    expect(v.ok).toBe(false)
    expect(v.reason).toContain('넘겨주기')
  })
})

describe('R1-02 별칭·넘겨주기 틀', () => {
  it.each([
    ['{{SD|F1}}', ['Template:SD', 'Template:Copyvio']],
    ['{{Permission pending}}', ['Template:Permission pending']],
    ['{{OTRS pending}}', ['Template:Permission pending']],
    ['{{No license}}', ['Template:No license since']],
    ['{{PD-Pre1978}}', ['Template:PD-US-no notice']],
    ['{{PD-Pre1964}}', ['Template:PD-US-not renewed']],
  ])('rejects %s by its name and through the resolved (transcluded) template names', (tag, transcluded) => {
    expect(pageVerdict({ meta: meta('CC BY-SA 4.0'), wikitext: `{{self|cc-by-sa-4.0}}\n${tag}` }).ok).toBe(false)
    expect(pageVerdict({ meta: meta('CC BY-SA 4.0'), wikitext: '{{self|cc-by-sa-4.0}}\n{{Some local alias}}', transcluded }).ok).toBe(false)
  })

  it('keeps a plain self-licensed page when the transcluded templates are harmless', () => {
    const transcluded = ['Template:Self', 'Template:Cc-by-sa-4.0', 'Template:Information', 'Template:Location']
    expect(pageVerdict({ meta: meta('CC BY-SA 4.0'), wikitext: '{{self|cc-by-sa-4.0}}', transcluded }).ok).toBe(true)
  })

  it.each(['Public domain in the US', 'PD-Pre1978', 'PD-Pre1964'])('rejects the US-only short name %s', (shortName) => {
    expect(licenceVerdict({ shortName }).ok).toBe(false)
  })
})

describe('R1-09 Flickr 검토 형태', () => {
  it.each([
    ['substituted FlickreviewR pass', '{{User:FlickreviewR/reviewed-pass|Ox1997cow|https://flickr.com/photos/x/1|2019-01-01 00:00:00|cc-by-2.0|cc-by-2.0}}'],
    ['flickrreview with named reviewer and date', '{{Flickrreview|user=Glabb|date=2012-12-16}}'],
  ])('accepts %s', (_, text) => {
    expect(flickrReviewed(text)).toBe(true)
  })

  it('treats status=PASSED (wrong case) as not reviewed', () => {
    expect(flickrReviewed('{{FlickreviewR|status=PASSED|reviewlicense=cc-by-2.0}}')).toBe(false)
  })
})

describe('R1-10 Licensed-PD-Art, PD-US-expired', () => {
  it('treats Licensed-PD-Art like Licensed-FoP: the photo licence is the one a person reads', () => {
    const wikitext = '{{Licensed-PD-Art|PD-old-100|cc-by-sa-4.0}}'
    expect(pageVerdict({ meta: meta('Public domain'), wikitext }).ok).toBe(false)
    expect(pageVerdict({ meta: meta('Public domain'), wikitext, pick: { license: 'CC BY-SA 4.0' } })).toMatchObject({ ok: true, licence: 'CC BY-SA 4.0' })
  })

  it('still refuses a US PD template next to a home-country PD, with a reason that says so', () => {
    const v = pageVerdict({ meta: meta('Public domain'), wikitext: '{{PD-South Korea}}{{PD-US-expired}}' })
    expect(v.ok).toBe(false)
    expect(v.reason).toContain('미국 PD 틀')
  })
})

describe('R1-11 저작자 글자', () => {
  it('drops boxes such as "This photo was taken with …" after the name', () => {
    const artist = '<a href="//commons.wikimedia.org/wiki/User:Ox1997cow" title="User:Ox1997cow">Ox1997cow</a> <div class="description"><table><tr><td>This photo was taken with Samsung Galaxy S6</td></tr></table></div>'
    expect(authorOf({ Artist: artist })).toBe('Ox1997cow')
  })
})

describe('R1-17 파일 제목 정규화', () => {
  it.each([
    ['File:서울함공원_2023.jpg', 'File:서울함공원 2023.jpg'],
    ['서울함공원 2023.jpg', 'File:서울함공원 2023.jpg'],
    ['file:dilkusha_House.jpg', 'File:Dilkusha House.jpg'],
  ])('%s → %s', (raw, title) => {
    expect(fileTitle(raw)).toBe(title)
  })
})

describe('R1-05 확인 날짜는 서울 날짜', () => {
  it('uses the Asia/Seoul calendar day, not UTC or the PC zone', () => {
    expect(seoulDate(new Date('2026-11-06T16:30:00Z'))).toBe('2026-11-07')
    expect(seoulDate(new Date('2026-11-06T14:59:00Z'))).toBe('2026-11-06')
  })
})

describe('R1-06 변환 결과와 고른 파일의 연결', () => {
  const converted = { title: 'File:A.jpg', raw_sha1: 'r'.repeat(40), hero_sha1: 'h'.repeat(40), thumb_sha1: 't'.repeat(40) }
  const ok = { pick: { title: 'File:A.jpg' }, converted, staged: { hero: 'h'.repeat(40), thumb: 't'.repeat(40) }, commonsSha1: 'r'.repeat(40) }

  it('passes only when title, staged files and the Commons original all match', () => {
    expect(stagedProblem(ok)).toBeNull()
  })

  it.each([
    ['no conversion record', { converted: null }, '변환 기록'],
    ['a different picked title', { pick: { title: 'File:B.jpg' } }, '고른 파일'],
    ['a staged photo changed after conversion', { staged: { hero: 'x'.repeat(40), thumb: 't'.repeat(40) } }, '변환 기록과 다름'],
    ['a missing staged file', { staged: { hero: null, thumb: 't'.repeat(40) } }, '변환 파일 없음'],
    ['the Commons original changed after download', { commonsSha1: 'z'.repeat(40) }, 'Commons 파일'],
  ])('rejects %s', (_, change, reason) => {
    expect(stagedProblem({ ...ok, ...change })).toContain(reason)
  })
})
