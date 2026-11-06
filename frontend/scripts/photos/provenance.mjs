// fetch originals가 고른 후보를 어떻게 다룰지(순수 함수, 시험: review-r4.test.mjs). 공공누리(manual) 후보는 Commons에 묻지 않는다.
// 'skip': 사람이 둔 원본 기록이 그 후보 것이라 그대로 둔다. 'manual': 사람이 원본 페이지에서 받아 둘 차례. 'commons': Commons에서 받는다.
export function originalsAction({ candidate, record, pickTitle }) {
  if (!candidate.sources.includes('manual')) return 'commons'
  return record?.title === pickTitle ? 'skip' : 'manual'
}

// 변환 결과가 지금 고른 파일에서 나왔는지(순수 함수, 시험: review-r1.test.mjs). apply.mjs가 저장소로 옮기기 전에 쓴다.
// pick: picks.json 항목, converted: <out>/converted/<adm>.json, staged: 작업 폴더 변환 파일의 sha1 { hero, thumb }(없으면 null),
// commonsSha1: 지금 Commons 파일의 sha1. 문제가 없으면 null, 있으면 이유(문자열).
export function stagedProblem({ pick, converted, staged, commonsSha1 }) {
  if (!converted) return '변환 기록 없음 — fetch·convert 먼저'
  if (converted.title !== pick.title) return `변환 기록의 파일(${converted.title})이 고른 파일(${pick.title})과 다름 — fetch·convert 다시`
  if (!staged.hero || !staged.thumb) return '변환 파일 없음 — convert 다시'
  if (staged.hero !== converted.hero_sha1 || staged.thumb !== converted.thumb_sha1) return '변환 파일이 변환 기록과 다름 — convert 다시'
  if (commonsSha1 !== converted.raw_sha1) return 'Commons 파일이 받은 뒤 바뀌었음(sha1 다름) — 다시 받아 확인할 것'
  return null
}
