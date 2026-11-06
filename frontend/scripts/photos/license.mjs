// 사진 라이선스 판정(plan: .claude/plans/dong-photos-2026-11-06.plan.md).
// 허용: CC0, 퍼블릭 도메인, CC BY(모든 판), CC BY-SA(모든 판), 공공누리 제1유형.
// 제외: NC, ND, GFDL 단독, 공공누리 2~4유형, 알 수 없음.
// licenceVerdict는 후보를 거르는 1차 판정(Commons extmetadata). pageVerdict는 적기 직전에 파일 페이지 위키텍스트까지 본다.

const NC = /\bnc\b|non-?commercial|비영리/i
const ND = /\bnd\b|no[-\s]?deriv|변경\s*금지/i
const KOGL = /kogl|공공누리/i
const KOGL_TYPES = /type\s*([1-4])|제?\s*([1-4])\s*유형/gi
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
    const types = new Set([...all.matchAll(KOGL_TYPES)].map((m) => m[1] ?? m[2]))
    if (types.size === 1 && types.has('1')) return { ok: true, licence: '공공누리 제1유형' }
    return { ok: false, reason: types.size ? `공공누리 ${[...types].join('·')}유형` : '공공누리 유형 불명' }
  }
  if (FREE.some((re) => re.test(name))) return { ok: true, licence: name }
  if (/gfdl/i.test(name)) return { ok: false, reason: 'GFDL(짧은 이름 기준)' }
  return { ok: false, reason: `알 수 없음(${name || '없음'})` }
}

// 위키텍스트에서 가장 안쪽 틀만 꺼낸다({{Licensed-FoP|{{PD-structure|KOR}}|{{self|cc-by-sa-3.0}}}} → 안쪽 두 개).
export const templatesOf = (wikitext) => [...(wikitext ?? '').matchAll(/\{\{([^{}|]+)(\|[^{}]*)?\}\}/g)].map((m) => m[0])

const LICENCE_TEMPLATE = /^\{\{\s*(self\s*\||cc[-\s]|cc0|pd[-\s|}]|kogl|gfdl|attribution|copyrighted free use|no restrictions|korea\.net)/i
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
// 통과: FlickreviewR status=pass(ed)/pass-change(검토 라이선스도 허용 목록), flickrreview|검토자|날짜(정확히 둘),
//       LicenseReview|…|검토자|날짜(둘 이상), Flickr upload bot 틀의 reviewer. 파라미터 없는 틀은 "검토 대기"라 통과가 아니다.
export function flickrReviewed(wikitext) {
  return templatesOf(wikitext).some((t) => {
    const { name, args, named, positional } = parts(t)
    if (name === 'flickreviewr')
      return /^pass(ed)?(-change)?$/i.test(named.status ?? '') && (!named.reviewlicense || licenceVerdict({ shortName: named.reviewlicense }).ok)
    if (name === 'flickrreview') return args.length === 2 && positional.length === 2
    if (name === 'licensereview' || name === 'license review') return positional.length >= 2
    if (name === 'user:flickr upload bot/upload') return Boolean(named.reviewer)
    return false
  })
}

const toCode = (licence) => licence.trim().toLowerCase().replace(/\s+/g, '-')
export function licenceUrlOf(licence) {
  const cc = licence.match(/^cc[- ]by(-sa)?[- ](\d(?:\.\d)?)/i)
  if (cc) return `https://creativecommons.org/licenses/by${cc[1] ? '-sa' : ''}/${cc[2]}`
  if (/^cc0/i.test(licence)) return 'https://creativecommons.org/publicdomain/zero/1.0/'
  if (licence === '공공누리 제1유형') return 'https://www.kogl.or.kr/info/licenseType1.do'
  return null
}

// 적기 직전 판정. meta: extmetadata(LicenseShortName·License·UsageTerms·LicenseUrl), wikitext: 파일 페이지,
// pick: picks.json의 그 동 항목(license: 사람이 원본 페이지에서 읽은 사진 라이선스, flickr_checked: Flickr 원 라이선스 확인 내용).
export function pageVerdict({ meta = {}, wikitext = '', pick = {} }) {
  const no = (reason) => ({ ok: false, reason })
  const licences = licenceTemplates(wikitext)
  if (NC.test(licences.join(' '))) return no('원본 페이지에 NC 틀')
  if (ND.test(licences.join(' '))) return no('원본 페이지에 ND 틀')
  // PD-US, PD-US-…, PD-USGov…만. PD-user(작성자 본인의 퍼블릭 도메인 공개)는 여기에 들지 않는다.
  if (/\{\{\s*PD-US(?:Gov|[-|}\s])/i.test(wikitext)) return no('PD-US(미국에서만 퍼블릭 도메인)')
  // 건물·조각 같은 찍힌 대상이 퍼블릭 도메인이어도 사진 자체의 라이선스는 따로 있다. 그때 LicenseShortName은 대상 쪽을 보여 준다.
  const subjectLicensed = /Licensed-FoP|\{\{\s*PD-structure|\{\{\s*FoP-/i.test(wikitext)
  let shortName = meta.LicenseShortName ?? ''
  if (pick.license) {
    const code = toCode(pick.license)
    const aliases = /^cc0/i.test(pick.license) ? ['cc0', 'cc-zero'] : [code]
    if (!licences.some((t) => aliases.some((a) => t.toLowerCase().includes(a)))) return no(`원본 페이지에 ${pick.license} 틀이 없음`)
    shortName = pick.license
  } else if (subjectLicensed) {
    return no('찍힌 대상과 사진의 라이선스가 따로 있음 — 원본 페이지를 읽고 picks에 license를 적을 것')
  }
  const v = pick.license ? licenceVerdict({ shortName }) : licenceVerdict({ shortName, license: meta.License, usageTerms: meta.UsageTerms })
  if (!v.ok) return v
  const fromFlickr = /flickr\.com/i.test(wikitext)
  if (fromFlickr && !flickrReviewed(wikitext) && !pick.flickr_checked)
    return no('Flickr에서 옮긴 파일인데 통과한 라이선스 검토가 없음 — Flickr 원 라이선스를 확인하고 picks에 flickr_checked를 적을 것')
  return { ok: true, licence: v.licence, licenceUrl: (!pick.license && meta.LicenseUrl) || licenceUrlOf(v.licence), flickr: fromFlickr }
}
