// 사진 라이선스 판정(plan: .claude/plans/dong-photos-2026-11-06.plan.md).
// 허용: CC0, 퍼블릭 도메인, CC BY(모든 판), CC BY-SA(모든 판), 공공누리 제1유형.
// 제외: NC, ND, GFDL 단독, 공공누리 2~4유형, 알 수 없음.
// 이 판정은 1차 거르기다. 쓰기 전에 사람이 원본 페이지에서 라이선스를 다시 읽는다(Flickr 경유는 Flickr 원 라이선스도).

const NC = /\bnc\b|non-?commercial|비영리/i
const ND = /\bnd\b|no-?deriv|변경\s*금지/i
const KOGL = /kogl|공공누리/i
const KOGL_TYPE = /type\s*([1-4])|제?\s*([1-4])\s*유형/i
const FREE = [/^cc0\b/i, /^(public domain|pd\b|pd-)/i, /^cc[- ]by(-sa)?[- ]\d/i]

// shortName: Commons extmetadata LicenseShortName, license: License(기계용 코드), usageTerms: UsageTerms.
export function licenceVerdict({ shortName, license, usageTerms } = {}) {
  const fields = [shortName, license, usageTerms].map((s) => (s ?? '').trim()).filter(Boolean)
  const all = fields.join(' | ')
  if (NC.test(all)) return { ok: false, reason: 'NC(비영리 한정)' }
  if (ND.test(all)) return { ok: false, reason: 'ND(변경 금지)' }
  const name = fields[0] ?? ''
  if (KOGL.test(all)) {
    const [, a, b] = all.match(KOGL_TYPE) ?? []
    const type = a ?? b
    return type === '1' ? { ok: true, licence: '공공누리 제1유형' } : { ok: false, reason: `공공누리 ${type ?? '유형 불명'}유형` }
  }
  if (fields.some((f) => FREE.some((re) => re.test(f)))) return { ok: true, licence: name }
  if (/gfdl/i.test(all)) return { ok: false, reason: 'GFDL 단독' }
  return { ok: false, reason: `알 수 없음(${name || '없음'})` }
}
