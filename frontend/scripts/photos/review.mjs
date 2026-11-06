// 검수표: 고른 사진·라이선스·원본 링크·다른 후보를 한 장의 로컬 HTML로 모은다(사용자 승인용, 저장소 밖).
// usage: node scripts/photos/review.mjs --out <dir> --picks <picks.json> --title <이름> [--empty <empty.json>]
// empty.json: { "<adm_cd10>": { "reason": "버린 이유", "checked": ["wikidata", "commons-category", "commons-geo", "공공누리"] } }
// 고른 사진은 파일째(data URI) 넣어 파일 하나로 보낼 수 있게 한다. 다른 후보는 Commons 작은 사진 주소로 건다.
import { existsSync, readFileSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import { ADM, arg, CREDITS, DONG_DIR, dongs, outsideRepo } from './common.mjs'
import { escapeHtml } from './safe.mjs'

const out = outsideRepo(arg('out'))
const picks = JSON.parse(readFileSync(arg('picks'), 'utf8'))
const empty = arg('empty') ? JSON.parse(readFileSync(arg('empty'), 'utf8')) : {}
const title = arg('title', 'review')
const { slots } = JSON.parse(readFileSync(CREDITS, 'utf8'))
const NAMES = new Map(dongs().map((d) => [d.adm_cd10, d.name]))

const esc = escapeHtml
const isHttps = (href) => /^https:\/\//.test(href ?? '')
const link = (href, text) => (isHttps(href) ? `<a href="${esc(href)}" target="_blank" rel="noopener noreferrer">${esc(text)}</a>` : esc(text))
const readJson = (p) => (existsSync(p) ? JSON.parse(readFileSync(p, 'utf8')) : null)

function picked(adm, pick) {
  const c = slots[`dong/${adm}`]
  // 지금 고른 파일의 변환 결과를 먼저 보인다(다시 고른 동에서 옛 사진이 보이지 않게). 없으면 저장소 사진.
  const file = [join(out, 'converted', `${adm}.webp`), join(DONG_DIR, `${adm}.webp`)].find(existsSync) ?? ''
  // 저장소 항목이 다른 파일을 가리키면(다시 고른 동, apply 전) 알린다.
  const mismatch = c?.subject && `File:${c.subject}` !== pick.title
  const img = existsSync(file) ? `<img src="data:image/webp;base64,${readFileSync(file).toString('base64')}" width="480" height="300" alt="">` : '<p class="bad">변환한 파일 없음</p>'
  const recheck = readJson(join(out, 'recheck', `${adm}.json`))
  const candidate = (readJson(join(out, 'candidates', `${adm}.json`))?.candidates ?? []).find((x) => x.title === pick.title)
  const others = (readJson(join(out, 'candidates', `${adm}.json`))?.candidates ?? [])
    .filter((x) => x.title !== pick.title && isHttps(x.source_page) && isHttps(x.thumb_url))
    .slice(0, 8)
  return `<section><h2>${esc(NAMES.get(adm))} <small>${adm}</small></h2>
  ${mismatch ? `<p class="bad">credits.json 항목(${esc(c.subject)})이 지금 고른 파일과 다름 — apply 전이거나 거절됨</p>` : ''}
  <div class="row">${img}<dl>
    <dt>파일</dt><dd>${link(c?.source_page, pick.title)}</dd>
    ${candidate?.location === 'unverified' ? '<dt>위치</dt><dd class="bad">위치 미확인(파일 좌표 없음) — 그 동인지 사람이 확인</dd>' : ''}
    <dt>저작자</dt><dd>${esc(c?.author ?? '(credits.json에 아직 없음)')}</dd>
    <dt>라이선스</dt><dd>${link(c?.license_url, c?.license ?? '')}</dd>
    <dt>원본 페이지의 라이선스 틀</dt><dd>${esc(recheck?.templates?.join(' ') || '(다시 읽지 않음)')}</dd>
    <dt>판정</dt><dd${recheck?.verdict?.ok === false ? ' class="bad"' : ''}>${esc(recheck ? (recheck.verdict.ok ? '통과' : `거절: ${recheck.verdict.reason}`) : '(apply 전)')}</dd>
    ${recheck?.verdict?.notes?.length ? `<dt>사람이 볼 경고</dt><dd class="bad">${esc(recheck.verdict.notes.join(' '))}</dd>` : ''}
    <dt>판 · 확인</dt><dd>${esc(c?.revision_id)} · ${esc(c?.checked_at)} · ${esc(c?.reviewer)}</dd>
    <dt>손질</dt><dd>${esc(c?.edited)}</dd>
    ${c?.flickr_checked ? `<dt>Flickr 원 라이선스</dt><dd>${esc(c.flickr_checked)}</dd>` : ''}
  </dl></div>
  ${others.length ? `<p class="muted">다른 후보</p><div class="others">${others.map((o) => `<a href="${esc(o.source_page)}" target="_blank" rel="noopener noreferrer"><img src="${esc(o.thumb_url)}" width="160" height="100" alt="" loading="lazy"><span>${esc(o.license)}</span></a>`).join('')}</div>` : ''}
</section>`
}

const rows = Object.entries(picks).filter(([adm, p]) => ADM.test(adm) && p).map(([adm, p]) => picked(adm, p))
const emptyRows = Object.entries(empty).map(
  ([adm, e]) => `<tr><td>${esc(NAMES.get(adm))}</td><td>${esc((e.checked ?? []).join(', '))}</td><td>${esc(e.reason)}</td></tr>`,
)
const html = `<!doctype html><html lang="ko"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>검수표 ${esc(title)}</title><style>
body{font:14px/1.5 system-ui,'Malgun Gothic',sans-serif;margin:0 auto;max-width:1100px;padding:16px;color:#111827;background:#f3f4f6}
section{background:#fff;border-radius:12px;padding:16px;margin:12px 0}h2{margin:0 0 8px;font-size:17px}small{color:#565d6a;font-weight:400}
.row{display:flex;gap:16px;flex-wrap:wrap}.row img{max-width:100%;height:auto;border-radius:8px}dl{margin:0;flex:1;min-width:280px}
dt{font-size:12px;color:#565d6a}dd{margin:0 0 6px;overflow-wrap:anywhere}.others{display:flex;gap:8px;flex-wrap:wrap}
.others a{display:grid;font-size:11px;color:#0f766e}.others img{border-radius:6px;object-fit:cover}.muted{color:#565d6a;margin:12px 0 4px}
.bad{color:#8b1c1c}table{width:100%;border-collapse:collapse;background:#fff}td,th{border-bottom:1px solid #e5e7eb;padding:6px;text-align:left;vertical-align:top}
</style></head><body><h1>검수표 ${esc(title)}</h1>
<p>사진 있는 동 ${rows.length} · 빈 동 ${emptyRows.length}</p>${rows.join('\n')}
${emptyRows.length ? `<h2>빈 동(실루엣으로 둠)</h2><table><thead><tr><th>동</th><th>찾아본 출처</th><th>버린 이유</th></tr></thead><tbody>${emptyRows.join('')}</tbody></table>` : ''}
</body></html>`
const dest = join(out, `review-${title.replace(/[^\w-]/g, '_')}.html`)
writeFileSync(dest, html)
console.log(dest)
