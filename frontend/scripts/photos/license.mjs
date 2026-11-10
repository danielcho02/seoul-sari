// 사진 라이선스 판정(plan: .claude/plans/dong-photos-2026-11-06.plan.md).
// 허용: CC0, 퍼블릭 도메인, CC BY(모든 판), CC BY-SA(모든 판), 공공누리 제1유형.
// 제외: NC, ND, GFDL 단독, 공공누리 2~4유형, 알 수 없음.
// licenceVerdict는 후보를 거르는 1차 판정(Commons extmetadata). pageVerdict는 적기 직전에 파일 페이지 위키텍스트까지 본다.

const NC = /\bnc\b|non[-\s]?commercial|no[-\s]?commercial|not\s+for\s+commercial|비영리|상업적?\s*이용\s*금지/i
const ND = /\bnd\b|no[-\s]?deriv|변경\s*금지/i
const KOGL = /kogl|공공누리/i
// "KOGL Type 1, 2"처럼 유형을 늘어놓은 경우도 모두 센다.
// 구분자는 , · / ; 를 받는다. 네 자리 연도(2021 등)는 유형으로 세지 않는다.
const KOGL_TYPE_LISTS = [/(?:type|제)\s*((?:[1-4]\s*(?:[,·/;&]|and|및)?\s*)+)/gi, /([1-4])\s*유형/g]
const YEAR = /\b(?:19|20)\d{2}\b/g
// 미국에서만 퍼블릭 도메인인 표시(PD-US…, PD-USGov…, PD-1996). PD-user(작성자 본인의 공개)는 들지 않는다.
const US_ONLY = /^(?:PD-US(?:Gov|[-\s]|$)|PD-1996\b|PD-1923\b|PD-NASA\b|PD-ineligible-USonly\b|PD-Pre19\d\d\b|public domain in the us\b)/i
// 찍힌 대상(건물·미술품)의 퍼블릭 도메인 표시. 사진 자체의 라이선스가 아니다.
const SUBJECT_PD = /^(?:PD-structure|PD-Art|FoP)\b/i
const US_ONLY_TEMPLATE = /(?:\{\{|\|)\s*PD-(?:US(?:Gov|only\b|[-|}\s])|1996\b|1923\b|NASA\b|ineligible-USonly\b|Pre19\d\d\b)/i
// 찍힌 대상 쪽 라이선스 틀(건물·미술품·표지판·로고·간단한 글자). 이 틀이 있으면 사진의 라이선스는 사람이 읽어 정한다.
const SUBJECT_TEMPLATE = /Licensed-FoP|Licensed-PD-Art|Licensed-TOO|\{\{\s*(?:PD-structure|FoP-|PD-trivial|PD-textlogo|PD-text logo|PD-ineligible(?!-USonly))/i
// 저작권 침해·분쟁·삭제 요청 분류.
const BLOCKED_CATEGORY = /^Category:(?:Copyright violations|Items with disputed copyright information|Deletion requests|Candidates for speedy deletion|Unfree Flickr files|Permission received)/i
// 미국 PD 틀 옆에 다른 나라 PD 틀이 함께 있는지(이유 문구를 정확히 하려고).
const OTHER_PD_TEMPLATE = /\{\{\s*PD-(?!US|1996|1923|NASA|ineligible|Pre19)[A-Za-z]/i
// Korea.net(대한민국 정부 Flickr) 사진: 틀이 없어도 계정 주소나 설명란 공지로 알아본다.
const KOREA_NET =
  /\{\{\s*Korea\.net|flickr\.com\/(?:photos|people)\/(?:koreanet|42438955@N05)|official Republic of Korea photograph|official Flickr account of the Republic of Korea|대한민국정부 사진/i
// 삭제 요청·출처 없음·허가 없음 틀(출처 불명으로 본다).
// 별칭(SD, OTRS pending, No license)도 넣고, 넘겨주기로 풀린 실제 틀 이름(transcluded)에도 같은 규칙을 쓴다.
const DELETION = /\{\{\s*(?:no source since|no permission since|no license since|no license|dw no source since|delete|speedydelete|speedy delete|sd|copyvio|nsd|npd|nld|permission pending|otrs pending|permission received|otrs received|wrong license|disputed|unfree flickr file)(?:\/[a-z-]+)?\s*[|}]/i
const FROM_FLICKR = /flickr\.com|flic\.kr|\[\[(?:w:|wikipedia:)?flickr|\{\{\s*(?:flickrreview|flickreviewr|licen[cs]e ?review|user:flickr upload bot)/i
const FREE = [/^cc0\b/i, /^(public domain|pd\b|pd-)/i, /^cc[- ]by(-sa)?[- ]\d/i]

// shortName: LicenseShortName, license: License(기계용 코드), usageTerms: UsageTerms.
// NC·ND는 어느 칸에 있어도 막는다. 허용 여부는 짧은 이름(없으면 기계용 코드)으로만 정한다.
export function licenceVerdict({ shortName, license, usageTerms } = {}) {
  const fields = [shortName, license, usageTerms].map((s) => (s ?? '').trim()).filter(Boolean)
  const all = fields.join(' | ')
  if (NC.test(all)) return { ok: false, reason: 'NC(비영리 한정)' }
  if (ND.test(all)) return { ok: false, reason: 'ND(변경 금지)' }
  const name = fields[0] ?? ''
  if (KOGL.test(all)) {
    const noYears = all.replace(YEAR, '')
    const types = new Set(KOGL_TYPE_LISTS.flatMap((re) => [...noYears.matchAll(re)].flatMap((m) => m[1].match(/[1-4]/g) ?? [])))
    if (types.size === 1 && types.has('1')) return { ok: true, licence: '공공누리 제1유형' }
    return { ok: false, reason: types.size ? `공공누리 ${[...types].join('·')}유형` : '공공누리 유형 불명' }
  }
  if (US_ONLY.test(name)) return { ok: false, reason: 'PD-US(미국에서만 퍼블릭 도메인)' }
  if (SUBJECT_PD.test(name)) return { ok: false, reason: '찍힌 대상의 퍼블릭 도메인 표시(사진 라이선스 아님)' }
  if (FREE.some((re) => re.test(name))) return { ok: true, licence: name }
  if (/gfdl/i.test(name)) return { ok: false, reason: 'GFDL(짧은 이름 기준)' }
  return { ok: false, reason: `알 수 없음(${name || '없음'})` }
}

// 위키텍스트에서 가장 안쪽 틀만 꺼낸다({{Licensed-FoP|{{PD-structure|KOR}}|{{self|cc-by-sa-3.0}}}} → 안쪽 두 개).
export const templatesOf = (wikitext) => [...(wikitext ?? '').matchAll(/\{\{([^{}|]+)(\|[^{}]*)?\}\}/g)].map((m) => m[0])

const LICENCE_TEMPLATE = /^\{\{\s*(self\s*\||cc[-\s]|cc0|pd[-\s|}]|kogl|gfdl|attribution|copyrighted free use|no restrictions|korea\.net|licensed-)/i
export const licenceTemplates = (wikitext) => templatesOf(wikitext).filter((t) => LICENCE_TEMPLATE.test(t))

function parts(template) {
  const [name, ...args] = template.slice(2, -2).split('|')
  const named = {}
  const positional = []
  for (const a of args) {
    const eq = a.indexOf('=')
    if (eq > 0) named[a.slice(0, eq).trim().toLowerCase()] = a.slice(eq + 1).trim()
    else if (a.trim()) positional.push(a.trim())
  }
  return { name: name.trim().replace(/_/g, ' ').toLowerCase(), args, named, positional }
}

// Flickr에서 옮긴 파일의 라이선스 검토가 "통과"로 끝났는지.
// 통과: FlickreviewR status=pass 계열(검토 라이선스도 허용 목록), flickrreview|검토자|날짜(정확히 둘),
//       LicenseReview|…|검토자|날짜(둘 이상), Flickr upload bot 틀의 reviewer. 파라미터 없는 틀은 "검토 대기"라 통과가 아니다.
// FlickreviewR의 통과 상태는 Commons가 정한 네 값(pass, passed, passed_changed, pass-change)뿐이다(대소문자 그대로). 그 밖은 "검토 대기"로 본다.
// 대입된 형태 {{User:FlickreviewR/reviewed-pass|…}}와 이름 붙은 {{Flickrreview|user=…|date=…}}도 통과로 본다.
// FlickreviewR의 reviewlicense는 Commons 틀 이름으로 적힌다. CC0 틀은 {{cc-zero}}라 cc0으로 맞춘다.
const reviewCode = (licence) => licence.trim().toLowerCase().replace(/^cc-zero\b/, 'cc0')

export function flickrReviewed(wikitext) {
  return templatesOf(wikitext).some((t) => {
    const { name, args, named, positional } = parts(t)
    if (name === 'flickreviewr')
      return /^(?:pass|passed|passed_changed|pass-change)$/.test(named.status ?? '') && (!named.reviewlicense || licenceVerdict({ shortName: reviewCode(named.reviewlicense) }).ok)
    if (name === 'user:flickreviewr/reviewed-pass') return true
    if (name === 'flickrreview') return (args.length === 2 && positional.length === 2) || (Boolean(named.user && named.date) && positional.length === 0)
    // {{LicenseReview|원본 주소|검토자|날짜}}: 세 칸이 모두 있어야 검토가 끝난 것이다.
    if (name === 'licensereview' || name === 'license review') return positional.length >= 3
    if (name === 'user:flickr upload bot/upload') return Boolean(named.reviewer)
    return false
  })
}

const toCode = (licence) => licence.trim().toLowerCase().replace(/\s+/g, '-')
export function licenceUrlOf(licence) {
  // 나라별 판(CC BY-SA 3.0 de, CC BY 3.0 IGO)은 주소에 나라도 붙인다.
  const cc = licence.match(/^cc[- ]by(-sa)?[- ](\d(?:\.\d)?)(?:[- ]([a-z]{2,3}))?\b/i)
  if (cc) return `https://creativecommons.org/licenses/by${cc[1] ? '-sa' : ''}/${cc[2]}${cc[3] ? `/${cc[3].toLowerCase()}` : ''}`
  if (/^cc0/i.test(licence)) return 'https://creativecommons.org/publicdomain/zero/1.0/'
  if (licence === '공공누리 제1유형') return 'https://www.kogl.or.kr/info/licenseType1.do'
  return null
}

// 적기 직전 판정. meta: extmetadata(LicenseShortName·License·UsageTerms·LicenseUrl), wikitext: 파일 페이지,
// pick: picks.json의 그 동 항목(license: 사람이 원본 페이지에서 읽은 사진 라이선스, flickr_checked: Flickr 원 라이선스 확인 내용).
// 통과하면 notes에 사람이 볼 경고(파노라마의 자유 등)를 담는다.
// transcluded: Commons API prop=templates가 돌려준 틀 이름(넘겨주기가 풀린 실제 틀, "Template:…").
// categories: Commons API prop=categories가 돌려준 분류 이름("Category:…").
export function pageVerdict({ meta = {}, wikitext = '', pick = {}, transcluded = [], categories = [] }) {
  const no = (reason) => ({ ok: false, reason })
  // 파일 이름이 바뀌어 넘겨주기만 남은 페이지는 판정하지 않는다(대상 파일의 메타데이터만 보게 된다).
  if (/^\s*#REDIRECT/i.test(wikitext)) return no('넘겨주기 페이지(파일 이름이 바뀜) — 새 이름으로 다시 모을 것')
  // 저작권 침해·저작권 분쟁·삭제 요청 분류에 든 파일은 쓰지 않는다(틀 이름이 무엇이든 분류로 잡는다).
  const blocked = categories.find((c) => BLOCKED_CATEGORY.test(c))
  if (blocked) return no(`문제 분류에 들어 있음: ${blocked}`)
  // 위키텍스트 + 실제로 쓰인 틀 이름. 별칭·넘겨주기 틀도 규칙에 걸리게 한다.
  const text = `${wikitext}
${transcluded.map((t) => `{{${t.replace(/^Template:/i, '')}}}`).join('')}`
  const licences = licenceTemplates(wikitext)
  if (NC.test(licences.join(' '))) return no('원본 페이지에 NC 틀')
  if (ND.test(licences.join(' '))) return no('원본 페이지에 ND 틀')
  if (US_ONLY_TEMPLATE.test(text))
    return no(OTHER_PD_TEMPLATE.test(text) ? '미국 PD 틀이 있음(다른 나라 PD 틀과 함께 — 사람이 확인할 것)' : 'PD-US(미국에서만 퍼블릭 도메인)')
  if (DELETION.test(text)) return no('삭제 요청·출처 없음·허가 없음·허가 확인 중 틀이 붙어 있음')
  // Korea.net(대한민국 정부 Flickr) 사진은 CC BY-SA 틀과 함께 설명란에 "보도·공익 목적 한정, 변경 금지" 공지가 붙는다(gu/1150).
  // 사용자가 정하기 전에는 쓰지 않는다.
  if (KOREA_NET.test(text))
    return no('Korea.net(대한민국 정부 Flickr) 사진: 설명란의 보도·공익 목적 한정·변경 금지 공지와 함께 있음 — 쓰지 않음(사용자 결정 D1, 2026-11-06)')
  // 건물·조각 같은 찍힌 대상이 퍼블릭 도메인이어도 사진 자체의 라이선스는 따로 있다. 그때 LicenseShortName은 대상 쪽을 보여 준다.
  // 표지판·로고·간단한 글자처럼 저작권이 없는 대상에도 PD 틀이 붙는다(PD-trivial, PD-textlogo, PD-ineligible, Licensed-TOO).
  const subjectLicensed = SUBJECT_TEMPLATE.test(text)
  // 페이지의 라이선스 틀 이름(또는 {{self|…}}·{{Licensed-…|…}}의 값).
  const codes = licences.flatMap((t) => {
    const { name, positional } = parts(t)
    return name === 'self' || name.startsWith('licensed-') ? positional.map((p) => p.toLowerCase()) : [name]
  })
  let shortName = meta.LicenseShortName ?? ''
  if (pick.license) {
    // 사람이 적은 사진 라이선스는 라이선스 틀 이름과 정확히 같아야 한다. 대상 쪽 PD는 받지 않는다.
    const aliases = /^cc0/i.test(pick.license) ? ['cc0', 'cc-zero'] : [toCode(pick.license)]
    if (subjectLicensed && /^(public domain|pd)\b/i.test(pick.license)) return no('찍힌 대상의 퍼블릭 도메인을 사진 라이선스로 적을 수 없음')
    if (!aliases.some((a) => codes.includes(a))) return no(`원본 페이지에 ${pick.license} 틀이 없음`)
    shortName = pick.license
  } else if (subjectLicensed) {
    return no('찍힌 대상과 사진의 라이선스가 따로 있음 — 원본 페이지를 읽고 picks에 license를 적을 것')
  }
  const v = pick.license ? licenceVerdict({ shortName }) : licenceVerdict({ shortName, license: meta.License, usageTerms: meta.UsageTerms })
  if (!v.ok) return v
  // 퍼블릭 도메인으로 나왔는데 PD·CC0가 아닌 라이선스 틀(CC BY 계열·공공누리·GFDL 등)도 있으면, PD는 찍힌 대상 쪽이고
  // 사진에는 다른 라이선스가 있을 수 있다(예: {{PD-old-100}} + {{GFDL-self}}). 사람이 정한다.
  if (!pick.license && /^(public domain|pd)\b/i.test(v.licence) && codes.some((c) => !/^(pd|cc0|cc-zero)/.test(c)))
    return no('퍼블릭 도메인으로 나오지만 페이지에 다른 라이선스 틀도 있음 — 원본 페이지를 읽고 picks에 license를 적을 것')
  const fromFlickr = FROM_FLICKR.test(text)
  if (fromFlickr && !pick.flickr_checked) {
    if (!flickrReviewed(wikitext))
      return no('Flickr에서 옮긴 파일인데 통과한 라이선스 검토가 없음 — Flickr 원 라이선스를 확인하고 picks에 flickr_checked를 적을 것')
    // 봇이 확인한 라이선스(reviewlicense)와 지금 페이지의 라이선스가 다르면 사람이 본다.
    const reviewed = templatesOf(wikitext)
      .map(parts)
      .filter((p) => p.name === 'flickreviewr' && p.named.reviewlicense)
    if (reviewed.length && !reviewed.some((p) => reviewCode(p.named.reviewlicense) === toCode(v.licence)))
      return no(`Flickr 검토 때 라이선스(${reviewed.map((p) => p.named.reviewlicense).join(', ')})와 지금 라이선스(${v.licence})가 다름 — 사람이 확인할 것`)
  }
  // 파노라마의 자유 경고(찍힌 건물·조각의 저작권)는 막지 않고 검수표에 보인다. 판단은 사람이 한다.
  const notes = templatesOf(wikitext).filter((t) => /^\{\{\s*NoFoP/i.test(t))
  // 라이선스 주소는 이름에서 만든 https 주소를 먼저 쓴다. 만들 수 없을 때만 Commons 값을 https로 바꿔 쓴다.
  const fallbackUrl = !pick.license && meta.LicenseUrl ? meta.LicenseUrl.replace(/^http:/i, 'https:') : null
  return { ok: true, licence: v.licence, licenceUrl: licenceUrlOf(v.licence) ?? fallbackUrl, flickr: fromFlickr, notes }
}
