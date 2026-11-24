// 서울연구원(data.si.re.kr) 서울경관기록화 사진 도구의 판정 함수. 파일·네트워크를 쓰지 않는 순수 함수만 시험한다.
// 응답 모양은 2026-11-20에 search_api.php에서 실제로 받은 것(종로구 6차 3건)을 줄여 쓴다.
import { readFileSync } from 'node:fs'
import { describe, expect, it } from 'vitest'
import { checkCredits } from '../credits-check.mjs'
import { CREDITS, dongs } from './common.mjs'
import {
  commonsShotYear,
  GU,
  guLetterOf,
  isRecent,
  parseSearch,
  robotsAllows,
  roundOf,
  searchRequest,
  shotYear,
  siCredit,
  strictLocation,
} from './si.mjs'

const credits = JSON.parse(readFileSync(CREDITS, 'utf8'))

// ---- 응답 조각 ----
const source = (o = {}) => ({
  _language: 'ko',
  field_gu: ['W'],
  field_integrated_code_number: ['06W00207Ca40000'],
  field_shooting_month: ['02'],
  field_shooting_place: ['연건동 28-2'],
  field_shooting_x: ['37.58088'],
  field_shooting_x_t: ['37.58088'],
  field_shooting_y: ['127.0014367'],
  field_shooting_y_t: ['127.0014367'],
  field_shooting_year: ['2020'],
  field_target_details: ['대학로 8길, 이음센터, 낙산'],
  field_target_x: ['0'],
  field_target_x_t: ['37.58127357609068'],
  field_target_y: ['0'],
  field_target_y_t: ['127.00139534333327'],
  field_turn: ['06'],
  title: ['서울 경모궁 궁지'],
  ...o,
})
const hit = (o = {}, id = 'entity:node/63140:ko') => ({ _id: id, _source: source(o) })
const resp = (...hits) => ({ hits: { total: { value: hits.length, relation: 'eq' }, hits } })

// ---- 동·행 ----
const box = (x0, y0, x1, y1) => ({ type: 'Polygon', coordinates: [[[x0, y0], [x1, y0], [x1, y1], [x0, y1], [x0, y0]]] })
const CHANGSIN2 = { name: '종로구 창신2동', geometry: box(127.0, 37.5, 127.1, 37.6) }
const IN = { lat: 37.55, lng: 127.05 }
const OUT = { lat: 37.7, lng: 127.05 }
const NAMES = ['종로구 창신1동', '종로구 창신2동', '용산구 한남동', '용산구 이태원1동', '중구 신당동', '강남구 삼성1동', '서초구 반포1동', '강남구 신사동', '관악구 신사동']
const row = (o = {}) => ({ code: '06W00207Ca40000', title: '창신동 골목', subject: null, plat: null, plng: null, dlat: null, dlng: null, ...o })
const cam = (p, o = {}) => row({ dlat: p.lat, dlng: p.lng, ...o })
const target = (p, o = {}) => row({ plat: p.lat, plng: p.lng, ...o })

describe('searchRequest', () => {
  it('builds the POST the search page itself sends (fixed endpoint and index)', () => {
    const r = searchRequest({ gu: 'W', turn: '06', from: 60, size: 30 })
    expect(r.url).toBe('https://data.si.re.kr/search_api.php')
    expect(r.headers['Content-Type']).toBe('application/json')
    expect(JSON.parse(r.body)).toEqual({
      uri: '/elasticsearch_index_datasi_photo/_search',
      json_data: {
        track_total_hits: true,
        query: { bool: { filter: [{ terms: { 'field_gu.keyword': ['W'] } }, { terms: { 'field_turn.keyword': ['06'] } }] } },
        // 같은 해끼리 순서가 정해져야 쪽을 넘겨 가며 받아도 빠지거나 겹치지 않는다(2026-11-20 실제 요청으로 확인한 정렬).
        sort: [{ 'field_shooting_year.keyword': { order: 'desc' } }, { 'field_integrated_code_number.keyword': { order: 'asc' } }],
        from: 60,
        size: 30,
      },
    })
  })

  it('allows gu only, or turn only, and defaults to the first page', () => {
    const body = JSON.parse(searchRequest({ gu: 'K' }).body).json_data
    expect(body.query.bool.filter).toEqual([{ terms: { 'field_gu.keyword': ['K'] } }])
    expect(body.from).toBe(0)
    expect(body.size).toBe(60)
    expect(JSON.parse(searchRequest({ turn: '05' }).body).json_data.query.bool.filter).toEqual([{ terms: { 'field_turn.keyword': ['05'] } }])
  })

  it('never takes the index path from the caller', () => {
    const body = JSON.parse(searchRequest({ gu: 'W', uri: '/_cat/indices', json_data: { x: 1 } }).body)
    expect(body.uri).toBe('/elasticsearch_index_datasi_photo/_search')
    expect(body.json_data.x).toBeUndefined()
  })

  it.each([
    [{ gu: 'Z' }, 'gu'],
    [{ gu: 'w' }, 'gu'],
    [{ gu: 'WX' }, 'gu'],
    [{ gu: ['W'] }, 'gu'],
    [{ turn: '08' }, 'turn'],
    [{ turn: '6' }, 'turn'],
    [{ gu: 'W', size: 0 }, 'size'],
    [{ gu: 'W', size: 101 }, 'size'],
    [{ gu: 'W', size: 1.5 }, 'size'],
    [{ gu: 'W', size: '60' }, 'size'],
    [{ gu: 'W', from: -1 }, 'from'],
    [{ gu: 'W', from: 9990, size: 60 }, 'from'],
    [{}, 'gu'],
  ])('rejects %j (%s)', (params, what) => {
    expect(() => searchRequest(params)).toThrow(what)
  })
})

describe('gu letters (read from the search page, not guessed)', () => {
  it('maps every gu in the dong boundary file to a distinct letter with the same name', () => {
    const byGu = new Map(dongs().map((d) => [d.adm_cd10.slice(0, 5), d.name.split(' ')[0]]))
    expect(byGu.size).toBe(25)
    const letters = new Set()
    for (const [sgg, name] of byGu) {
      const letter = guLetterOf(`${sgg}00000`)
      expect(GU[letter].name).toBe(name)
      letters.add(letter)
    }
    expect(letters.size).toBe(25)
  })

  it('knows the letters the batch-1 and batch-2 tools used', () => {
    expect([guLetterOf('1111068000'), guLetterOf('1114061500'), guLetterOf('1117068500'), guLetterOf('1144070000'), guLetterOf('1165056000')]).toEqual(['W', 'X', 'U', 'M', 'O'])
    expect([11230, 11260, 11290, 11305, 11320, 11350].map((s) => guLetterOf(`${s}00000`))).toEqual(['K', 'Y', 'Q', 'C', 'J', 'I'])
  })

  it('throws for a code that is not a Seoul gu', () => {
    expect(() => guLetterOf('2611000000')).toThrow()
  })
})

describe('parseSearch', () => {
  it('turns a hit into a plain row (lat from *_x_t, lng from *_y_t)', () => {
    const { total, rows, dropped } = parseSearch(resp(hit()))
    expect(total).toBe(1)
    expect(dropped).toEqual([])
    expect(rows).toEqual([
      {
        nid: 63140,
        code: '06W00207Ca40000',
        turn: '06',
        gu: 'W',
        title: '서울 경모궁 궁지',
        subject: '대학로 8길, 이음센터, 낙산',
        place: '연건동 28-2',
        year: 2020,
        month: 2,
        plat: 37.58127357609068,
        plng: 127.00139534333327,
        dlat: 37.58088,
        dlng: 127.0014367,
        rawTarget: false,
        rawCamera: true,
      },
    ])
  })

  it('treats "0" and a missing field as no coordinate (the third real row has no camera point)', () => {
    const { rows } = parseSearch(resp(hit({ field_shooting_x_t: undefined, field_shooting_y_t: undefined, field_shooting_x: undefined, field_shooting_y: undefined, field_target_x_t: ['0'], field_target_y_t: ['0'] })))
    expect(rows[0]).toMatchObject({ plat: null, plng: null, dlat: null, dlng: null, rawCamera: false })
  })

  it('drops a point whose latitude is not a number or whose longitude is outside Korea, but keeps the row', () => {
    const { rows } = parseSearch(resp(hit({ field_target_x_t: ['abc'], field_shooting_y_t: ['0.5'] })))
    expect(rows).toHaveLength(1)
    expect(rows[0]).toMatchObject({ plat: null, plng: null, dlat: null, dlng: null })
  })

  it('keeps a lone latitude or longitude out (a pair or nothing)', () => {
    const { rows } = parseSearch(resp(hit({ field_target_y_t: undefined })))
    expect(rows[0]).toMatchObject({ plat: null, plng: null })
  })

  it('reads no year or month when the field is malformed', () => {
    const { rows } = parseSearch(resp(hit({ field_shooting_year: ['20x0'], field_shooting_month: ['13'], field_target_details: undefined, field_shooting_place: undefined })))
    expect(rows[0]).toMatchObject({ year: null, month: null, subject: null, place: null })
  })

  it('collapses control characters and whitespace in text', () => {
    const { rows } = parseSearch(resp(hit({ title: ['  서울\n경모궁\u0000 \t궁지 '] })))
    expect(rows[0].title).toBe('서울 경모궁 궁지')
  })

  it.each([
    ['no node id', hit({}, 'entity:user/1:ko'), 'nid'],
    ['non-numeric node id', hit({}, 'entity:node/12a:ko'), 'nid'],
    ['path-like node id', hit({}, 'entity:node/../../x:ko'), 'nid'],
    ['empty title', hit({ title: [''] }), 'title'],
    ['title not an array of text', hit({ title: [{ a: 1 }] }), 'title'],
    ['very long title', hit({ title: ['가'.repeat(300)] }), 'title'],
    ['code with a path', hit({ field_integrated_code_number: ['../../etc/passwd'] }), 'code'],
    ['code missing', hit({ field_integrated_code_number: undefined }), 'code'],
    ['round field disagrees with the code', hit({ field_turn: ['05'] }), 'turn'],
    ['gu field disagrees with the code', hit({ field_gu: ['X'] }), 'gu'],
    ['unknown round', hit({ field_integrated_code_number: ['99W00207Ca40000'], field_turn: ['99'] }), 'turn'],
  ])('drops a row with %s and says why', (_, bad, reason) => {
    const { rows, dropped } = parseSearch(resp(bad, hit({}, 'entity:node/1:ko')))
    expect(rows.map((r) => r.nid)).toEqual([1])
    expect(dropped).toHaveLength(1)
    expect(dropped[0].reason).toContain(reason)
  })

  it('drops a hit that is not an object', () => {
    const { rows, dropped } = parseSearch({ hits: { total: { value: 3 }, hits: [null, 'x', 7] } })
    expect(rows).toEqual([])
    expect(dropped).toHaveLength(3)
  })

  it.each([
    ['null', null],
    ['a string', '<html>'],
    ['an array', []],
    ['an Elasticsearch error', { error: { type: 'index_not_found_exception' } }],
    ['no hits', {}],
    ['hits.hits not an array', { hits: { total: { value: 1 }, hits: {} } }],
  ])('throws on %s', (_, bad) => {
    expect(() => parseSearch(bad)).toThrow()
  })

  it('does not change its input and does not use the title as anything but text', () => {
    const input = resp(hit({ title: ['"; rm -rf / ${HOME} ../x'] }))
    const copy = JSON.stringify(input)
    const { rows } = parseSearch(input)
    expect(JSON.stringify(input)).toBe(copy)
    expect(rows[0].title).toBe('"; rm -rf / ${HOME} ../x')
  })
})

describe('roundOf', () => {
  it('reads the round table from the first two digits', () => {
    expect(roundOf('06V02510Db20000')).toMatchObject({ turn: '06', author: '서울경관기록화 사업 2019/2020, 서울특별시', film: false })
    expect(roundOf('05W11701Da1000')).toMatchObject({ turn: '05', author: '서울경관기록화 사업 2014/2015, 서울특별시' })
    expect(roundOf('04T03102Da8000').author).toBe('서울경관기록화 사업 2009/2010, 서울특별시')
    expect(roundOf('03M03102Da7000').author).toBe('서울경관기록화 사업 2004/2005, 서울특별시')
    expect(roundOf('02R00717Da2000').author).toBe('서울경관기록화 사업 1999/2000, 서울특별시')
    expect(roundOf('01A00101Aa1000').author).toBe('서울경관기록화 사업 1995/1996, 서울특별시')
  })

  it('treats 1~3차 as film (coordinates only from a V-World name search); 4차 on has recorded camera GPS', () => {
    expect(['01', '02', '03', '04', '05', '06'].map((t) => roundOf(`${t}A00101Aa1000`).film)).toEqual([true, true, true, false, false, false])
  })

  // 7차(2024~2025)는 검색 화면의 선택지에만 있고 2026-11-20 현재 사진이 0장이다. 출처 표기를 짐작하지 않고 막는다.
  it.each(['07V02510Db20000', '99V02510Db20000', '00V02510Db20000', '6V02510', '', 'x', null, undefined, 6])('throws instead of guessing for %j', (code) => {
    expect(() => roundOf(code)).toThrow()
  })
})

describe('strictLocation', () => {
  it('accepts a target point inside the dong', () => {
    expect(strictLocation(target(IN), CHANGSIN2, NAMES)).toMatchObject({ ok: true, basis: 'subject', estimate: false })
  })

  it('rejects a target point outside the dong even when the camera is inside (no fallback)', () => {
    const r = strictLocation(row({ plat: OUT.lat, plng: OUT.lng, dlat: IN.lat, dlng: IN.lng }), CHANGSIN2, NAMES)
    expect(r).toMatchObject({ ok: false, basis: 'subject' })
    expect(r.reason).toMatch(/대상/)
  })

  it('does not look at dong names in the title when the target point is inside', () => {
    expect(strictLocation(target(IN, { title: '한남동 이태원동 전경' }), CHANGSIN2, NAMES)).toMatchObject({ ok: true, basis: 'subject' })
  })

  it('without a target point: camera inside and no other dong name is enough', () => {
    expect(strictLocation(cam(IN), CHANGSIN2, NAMES)).toMatchObject({ ok: true, basis: 'camera', estimate: false })
  })

  it('without a target point: camera outside is rejected', () => {
    expect(strictLocation(cam(OUT), CHANGSIN2, NAMES)).toMatchObject({ ok: false, basis: 'camera' })
  })

  it('without a target point: another dong name in the title rejects it', () => {
    const r = strictLocation(cam(IN, { title: '이태원동 골목' }), CHANGSIN2, NAMES)
    expect(r).toMatchObject({ ok: false, basis: 'camera' })
    expect(r.reason).toContain('이태원')
  })

  it('without a target point: another dong name in the target description rejects it too', () => {
    expect(strictLocation(cam(IN, { subject: '한남동 일대' }), CHANGSIN2, NAMES)).toMatchObject({ ok: false, basis: 'camera' })
  })

  it('the dong\'s own name (without the number) is not another dong', () => {
    expect(strictLocation(cam(IN, { title: '창신동 — 동대문맨션옥상' }), CHANGSIN2, NAMES).ok).toBe(true)
  })

  it.each([
    ['창신1동 골목', CHANGSIN2, false],
    ['창신3동 전경', CHANGSIN2, false],
    ['창신2동 골목', CHANGSIN2, true],
    ['상계4동 거리', { name: '노원구 상계3·4동', geometry: CHANGSIN2.geometry }, true],
    ['상계5동 거리', { name: '노원구 상계3·4동', geometry: CHANGSIN2.geometry }, false],
    ['종로1가동 거리', { name: '종로구 종로5·6가동', geometry: CHANGSIN2.geometry }, false],
  ])('a numbered sibling dong in the text is another dong: %s', (title, dong, ok) => {
    expect(strictLocation(cam(IN, { title }), dong, NAMES).ok).toBe(ok)
  })

  it('the same dong name in another gu is not another dong', () => {
    const SINSA = { name: '강남구 신사동', geometry: CHANGSIN2.geometry }
    expect(strictLocation(cam(IN, { title: '신사동 가로수길' }), SINSA, NAMES).ok).toBe(true)
  })

  it.each([
    ['신당역 교차로', true],
    ['한남대로 전경', true],
    ['다산로28길 입구', true],
    ['마포구청역 교차로', true],
    ['신당동 시장', false],
    ['한남동 일대', false],
  ])('strips words ending in 구/로/길/역 before matching: %s', (title, ok) => {
    expect(strictLocation(cam(IN, { title }), CHANGSIN2, NAMES).ok).toBe(ok)
  })

  it('does not take a brand name for a dong (삼성래미안), but a real 삼성동 next to a brand still rejects', () => {
    const BANPO = { name: '서초구 반포1동', geometry: CHANGSIN2.geometry }
    expect(strictLocation(cam(IN, { title: '삼성래미안 단지' }), BANPO, NAMES).ok).toBe(true)
    expect(strictLocation(cam(IN, { title: '래미안 퍼스티지' }), BANPO, NAMES).ok).toBe(true)
    expect(strictLocation(cam(IN, { title: '삼성동 래미안' }), BANPO, NAMES).ok).toBe(false)
  })

  // 실제 동 이름에서는 한 동의 이름이 다른 동의 이름을 품는 쌍이 있다(북아현동⊃아현동, 신대방동⊃대방동, 신도림동⊃도림동).
  // 자기 동 이름이 들어 있다고 다른 동으로 보면 안 되고, 반대(대방동 사진에 "신대방동")는 다른 동으로 봐야 한다.
  it('a dong name that contains another dong name is still its own name', () => {
    const at = (name, title, names) => strictLocation(cam(IN, { title }), { name, geometry: CHANGSIN2.geometry }, names)
    const names = [...NAMES, '서대문구 북아현동', '마포구 아현동', '동작구 신대방1동', '동작구 대방동', '구로구 신도림동', '영등포구 도림동', '강동구 길동', '영등포구 신길4동', '은평구 신사2동', '성동구 사근동']
    expect(at('서대문구 북아현동', '북아현동 골목', names).ok).toBe(true)
    expect(at('구로구 신도림동', '신도림 야경', names).ok).toBe(true)
    expect(at('영등포구 신길4동', '신길동벽화골목', names).ok).toBe(true)
    expect(at('은평구 신사2동', '신사근린공원', names).ok).toBe(true)
    expect(at('서대문구 북아현동', '북아현동 아현시장', names)).toMatchObject({ ok: false })
    expect(at('동작구 대방동', '신대방동 골목', names)).toMatchObject({ ok: false })
    expect(at('동작구 대방동', '신대방동 골목', names).reason).toContain('신대방')
  })

  // 저장된 서울연구원 56801번 응답. 촬영장소는 ‘쌍한교 내’이고 대상 좌표는 없다.
  it('places the 우이천 photo by its camera against the published dong boundaries', () => {
    const photo = cam({ lat: 37.645035, lng: 127.0276933 }, {
      code: '06C03514Bb42000', title: '우이천', subject: '혜성빌딩, 태영창동데시앙아파트, 번창교',
    })
    const real = dongs()
    const names = real.map((d) => d.name)
    const dong = real.find((d) => d.adm_cd10 === '1132068000')
    expect(real.filter((d) => strictLocation(photo, d, names).ok).map((d) => d.name)).toEqual(['도봉구 쌍문3동'])
    expect(strictLocation(photo, dong, names)).toMatchObject({ ok: true, basis: 'camera' })
    for (const subject of ['우이동 우이천', '우이천, 우이동', '우이천 쌍문2동', '우이천 이태원동']) {
      expect(strictLocation({ ...photo, subject }, dong, names).ok, subject).toBe(false)
    }
  })

  it('every real dong accepts its own name in the title', () => {
    const real = dongs()
    const names = real.map((d) => d.name)
    const bad = real.filter((d) => !strictLocation(cam(IN, { title: d.name.replace(/^\S+구\s+/, '') }), { name: d.name, geometry: CHANGSIN2.geometry }, names).ok).map((d) => d.name)
    expect(bad).toEqual([])
  })

  it('has no coordinates at all: rejected with basis none', () => {
    expect(strictLocation(row(), CHANGSIN2, NAMES)).toMatchObject({ ok: false, basis: 'none' })
  })

  it('film rounds are position estimates (V-World name search), never a real position', () => {
    for (const code of ['03M03102Da7000', '02R00717Da2000', '01A00101Aa1000']) {
      expect(strictLocation(target(IN, { code }), CHANGSIN2, NAMES)).toMatchObject({ ok: true, basis: 'subject', estimate: true })
      expect(strictLocation(cam(IN, { code }), CHANGSIN2, NAMES)).toMatchObject({ ok: true, basis: 'camera', estimate: true })
    }
    expect(strictLocation(row({ code: '03M03102Da7000' }), CHANGSIN2, NAMES).estimate).toBe(true)
  })

  it('throws for an unknown round code', () => {
    expect(() => strictLocation(target(IN, { code: '99W00207Ca40000' }), CHANGSIN2, NAMES)).toThrow()
  })

  // 위도·경도 순서를 바꿔 넣어도 가짜 경계 시험은 통과해 버린다. 실제 경계로 확인한다.
  it('uses [longitude, latitude] against the real boundary file', () => {
    const real = dongs()
    const names = real.map((d) => d.name)
    const ihwa = real.find((d) => d.name === '종로구 이화동')
    const gongpyeong = real.find((d) => d.name === '종로구 종로1·2·3·4가동')
    // 06W00207Ca40000 경모궁 궁지, 06W00503Dc50000 공평1,2,4: 2026-11-20에 받은 실제 대상 좌표
    const gungji = target({ lat: 37.58127357609068, lng: 127.00139534333327 })
    const gongp = target({ lat: 37.571890840950665, lng: 126.98360040554599 }, { code: '06W00503Dc50000', title: '공평1,2,4' })
    expect(strictLocation(gungji, ihwa, names).ok).toBe(true)
    expect(strictLocation(gungji, gongpyeong, names).ok).toBe(false)
    expect(strictLocation(gongp, gongpyeong, names).ok).toBe(true)
    expect(strictLocation(gongp, ihwa, names).ok).toBe(false)
  })
})

describe('shotYear / isRecent (2019 and later)', () => {
  it('uses the shooting-year field first', () => {
    expect(shotYear({ code: '06W00207Ca40000', year: 2020 })).toBe(2020)
    expect(shotYear({ code: '06W00207Ca40000', year: 2018 })).toBe(2018)
  })

  it('2018 is not recent and 2019 is (boundary), even when the round says 06', () => {
    expect(isRecent({ code: '06W00207Ca40000', year: 2018 })).toBe(false)
    expect(isRecent({ code: '06W00207Ca40000', year: 2019 })).toBe(true)
    expect(isRecent({ code: '05W11701Da1000', year: 2019 })).toBe(true)
  })

  it('falls back to the first year of the round when there is no date', () => {
    expect(shotYear({ code: '06W00207Ca40000', year: null })).toBe(2019)
    expect(isRecent({ code: '06W00207Ca40000', year: null })).toBe(true)
    expect(isRecent({ code: '05W11701Da1000', year: null })).toBe(false)
    expect(isRecent({ code: '06W00207Ca40000', year: null }, 2020)).toBe(false)
  })

  it('unknown is not recent: no date and an unknown or missing round', () => {
    expect(shotYear({ code: '99W00207Ca40000' })).toBeNull()
    expect(isRecent({ code: '99W00207Ca40000' })).toBe(false)
    expect(isRecent({})).toBe(false)
    expect(isRecent(null)).toBe(false)
  })

  it('ignores a date that is not a plausible year', () => {
    expect(shotYear({ code: '05W11701Da1000', year: 20200 })).toBe(2014)
    expect(shotYear({ code: '05W11701Da1000', year: 1850 })).toBe(2014)
    expect(shotYear({ code: '05W11701Da1000', year: '2020' })).toBe(2014)
  })
})

describe('commonsShotYear (Commons extmetadata DateTimeOriginal)', () => {
  const meta = (value) => ({ DateTimeOriginal: { value, source: 'commons-desc-page' } })

  it.each([
    ['2020-03-26 16:29:06', 2020],
    ['2019-01-01', 2019],
    ['2018-12-31', 2018],
    ['2019:05:03 14:00:00', 2019],
    ['2019-05', 2019],
    ['2021', 2021],
    ['<time class="dtstart" datetime="2019-05-03">3 May 2019</time>', 2019],
    ['circa 2010', 2010],
    ['3 May 2019', 2019],
  ])('reads %s as %s', (value, year) => {
    expect(commonsShotYear(meta(value))).toBe(year)
  })

  it('takes the earliest year when the text names several (so it never looks newer than it is)', () => {
    expect(commonsShotYear(meta('2018-2019'))).toBe(2018)
    expect(commonsShotYear(meta('taken 2010, uploaded 2020'))).toBe(2010)
  })

  it('accepts the flattened shape too', () => {
    expect(commonsShotYear({ DateTimeOriginal: '2020-03-26' })).toBe(2020)
  })

  it('is null when it cannot tell: nothing, no year, a two-digit year, a year in the future', () => {
    for (const m of [undefined, null, {}, meta(''), meta('unknown'), meta('05.03.19'), meta('2999-01-01'), meta('<b></b>')]) expect(commonsShotYear(m)).toBeNull()
  })

  it('never uses DateTime (that is the file change date, 2024 for a 2020 photo)', () => {
    expect(commonsShotYear({ DateTime: { value: '2024-06-04 14:33:38' } })).toBeNull()
    expect(commonsShotYear({ DateTime: { value: '2024-06-04' }, DateTimeOriginal: { value: '2020-03-26' } })).toBe(2020)
  })

  it('feeds isRecent through a year-only row; unknown stays not recent', () => {
    expect(isRecent({ year: commonsShotYear(meta('2019-06-01')) })).toBe(true)
    expect(isRecent({ year: commonsShotYear(meta('2018-06-01')) })).toBe(false)
    expect(isRecent({ year: commonsShotYear({}) })).toBe(false)
  })
})

describe('siCredit', () => {
  const SHA = { raw: 'a'.repeat(40), webp: 'b'.repeat(40), thumb: 'c'.repeat(40) }
  const EDITED = "16:10 가운데 맞춤 자르기, 960×600 축소(사진 페이지 '사진 다운로드(1600px)' 원본 1600×1066), WebP 변환"
  const base = { nid: 63140, code: '06W00207Ca40000', title: '서울 경모궁 궁지' }
  const opts = { license: '공공누리 제1유형', adm: '1111068000', label: '종로구 창신2동', sha1: SHA, edited: EDITED, checkedAt: '2026-11-20', reviewer: 'claude 시각 확인' }

  it('writes the 15 keys of an existing dong entry, in order', () => {
    const e = siCredit(base, opts)
    expect(Object.keys(e)).toEqual(Object.keys(credits.slots['dong/1111068000']))
    expect(e).toEqual({
      label: '종로구 창신2동',
      downloaded: true,
      adm_cd10: '1111068000',
      source_page: 'https://data.si.re.kr/photo/06w00207ca40000',
      file_url: 'https://data.si.re.kr/photo/download/63140',
      file_sha1: SHA.raw,
      webp_sha1: SHA.webp,
      thumb_sha1: SHA.thumb,
      author: '서울경관기록화 사업 2019/2020, 서울특별시',
      license: '공공누리 제1유형',
      license_url: 'https://www.kogl.or.kr/info/licenseType1.do',
      subject: '서울 경모궁 궁지 (06W00207Ca40000)',
      edited: EDITED,
      checked_at: '2026-11-20',
      reviewer: 'claude 시각 확인',
    })
  })

  it('uses the supplied CC BY evidence for the label and URL', () => {
    expect(siCredit(base, { ...opts, license: 'CC BY 4.0' })).toMatchObject({
      license: 'CC BY 4.0', license_url: 'https://creativecommons.org/licenses/by/4.0',
    })
  })

  it('takes the author from the round code, not from the shooting year', () => {
    expect(siCredit({ ...base, code: '05W11701Da1000', year: 2016 }, opts).author).toBe('서울경관기록화 사업 2014/2015, 서울특별시')
  })

  it('marks a film-round photo as a position estimate in the reviewer text, once', () => {
    const e = siCredit({ ...base, code: '03M03102Da7000' }, opts)
    expect(e.reviewer).toBe('claude 시각 확인(위치 추정)')
    expect(siCredit({ ...base, code: '03M03102Da7000' }, { ...opts, reviewer: 'x(위치 추정)' }).reviewer).toBe('x(위치 추정)')
    expect(siCredit(base, opts).reviewer).not.toContain('위치 추정')
  })

  it('is accepted by check:credits (same checkCredits the CI runs)', () => {
    const entry = siCredit(base, opts)
    const slots = { 'dong/1111068000': entry }
    const files = [
      { path: 'dong/1111068000.webp', size: [960, 600], sha1: SHA.webp },
      { path: 'dong/1111068000-thumb.webp', size: [240, 150], sha1: SHA.thumb },
    ]
    const problems = checkCredits({ slots, dongNames: new Map([['1111068000', '종로구 창신2동']]), files, today: '2026-11-20' })
    expect(problems).toEqual([])
  })

  it('builds the URLs from the node id and the code only, never from the title', () => {
    const e = siCredit({ ...base, title: '../../x?y=1#z' }, opts)
    expect(e.file_url).toBe('https://data.si.re.kr/photo/download/63140')
    expect(e.source_page).toBe('https://data.si.re.kr/photo/06w00207ca40000')
    expect(e.subject).toBe('../../x?y=1#z (06W00207Ca40000)')
  })

  it.each([
    ['unknown round', { code: '99W00207Ca40000' }],
    ['code with a path', { code: '../../06W00207' }],
    ['node id not a positive integer', { nid: '63140/../x' }],
    ['node id zero', { nid: 0 }],
    ['empty title', { title: '' }],
  ])('throws for %s', (_, bad) => {
    expect(() => siCredit({ ...base, ...bad }, opts)).toThrow()
  })

  it.each([
    ['adm_cd10 not ten digits', { adm: '11110' }],
    ['no label', { label: '' }],
    ['short sha1', { sha1: { ...SHA, webp: 'abc' } }],
    ['missing sha1', { sha1: undefined }],
    ['no edit note', { edited: '' }],
    ['date not a date', { checkedAt: '2026-13-40' }],
    ['no verified license', { license: undefined }],
    ['unrecognized license', { license: 'unknown' }],
    ['no reviewer', { reviewer: '' }],
  ])('throws for %s', (_, bad) => {
    expect(() => siCredit(base, { ...opts, ...bad })).toThrow()
  })

  // 이미 저장소에 있는 서울연구원 동 항목을 그대로 다시 만들 수 있어야 한다.
  it('rebuilds every existing Seoul Institute dong entry exactly (position-estimate note aside)', () => {
    const mark = (s) => s.replace('(위치 추정)', '')
    const CODE = /^(.*) \((\d{2}[A-Z]\d{5}[A-Za-z]{2}\d{4,5})\)$/
    let n = 0
    for (const [slot, e] of Object.entries(credits.slots)) {
      const m = slot.startsWith('dong/') && e.source_page?.startsWith('https://data.si.re.kr/photo/') && CODE.exec(e.subject ?? '')
      if (!m || m[2].toLowerCase() !== e.source_page.split('/').pop()) continue
      const built = siCredit(
        { nid: Number(e.file_url.split('/').pop()), code: m[2], title: m[1] },
        { adm: e.adm_cd10, label: e.label, license: e.license, sha1: { raw: e.file_sha1, webp: e.webp_sha1, thumb: e.thumb_sha1 }, edited: e.edited, checkedAt: e.checked_at, reviewer: e.reviewer },
      )
      expect({ ...built, reviewer: mark(built.reviewer) }, slot).toEqual({ ...e, reviewer: mark(e.reviewer) })
      n++
    }
    expect(n).toBeGreaterThan(100)
  })
})

// 2026-11-20에 받은 data.si.re.kr/robots.txt에서 User-agent: * 규칙 일부.
const ROBOTS = `User-agent: *
Allow: /core/*.css$
Allow: /core/*.js$
Disallow: /core/
Disallow: /admin/
Disallow: /search/
Disallow: /search?
Disallow: /index.php/search/
Disallow: /*/media/oembed
`

describe('robotsAllows', () => {
  it.each([
    ['/search_api.php', true],
    ['/photo/search', true],
    ['/photo/06w00207ca40000', true],
    ['/search/node', false],
    ['/search?keys=a', false],
    ['/admin/config', false],
    ['/core/misc/a.png', false],
    ['/core/assets/a.css', true],
    ['/ko/media/oembed', false],
  ])('%s -> %s', (path, ok) => {
    expect(robotsAllows(ROBOTS, path)).toBe(ok)
  })

  it('rules for other robots do not apply, and an empty file allows everything', () => {
    expect(robotsAllows('User-agent: Googlebot\nDisallow: /\n', '/search_api.php')).toBe(true)
    expect(robotsAllows('', '/x')).toBe(true)
  })

  it('a blanket Disallow blocks', () => {
    expect(robotsAllows('User-agent: *\nDisallow: /\n', '/search_api.php')).toBe(false)
  })
})
