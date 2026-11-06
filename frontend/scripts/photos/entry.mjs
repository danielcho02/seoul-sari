// apply.mjs가 credits.json에 적는 동 항목과 변경 표시 문구(순수 함수, 시험: review-r2.test.mjs).

// 실제로 한 손질만 적는다(CC BY-SA 변경 표시): 원본이 이미 16:10이면 자르지 않았고, 자른 가로가 960이면 줄이지 않았다.
export function editsOf({ focus: [fx, fy], crop, source }) {
  const cut = !source || crop[0] !== source[0] || crop[1] !== source[1]
  return [cut && `16:10 ${fx === 0.5 && fy === 0.5 ? '가운데 맞춤 ' : ''}자르기`, crop[0] > 960 && '960×600 축소', 'WebP 변환'].filter(Boolean).join(', ')
}

// page: Commons imageinfo(descriptionurl, url), verdict: pageVerdict 결과, converted: <out>/converted/<adm>.json,
// webp: 저장소에 옮긴 두 파일의 sha1 { hero, thumb }.
export function creditEntry({ adm, name, title, page, verdict, author, converted, webp, revid, date, reviewer, pick }) {
  return {
    label: name,
    downloaded: true,
    adm_cd10: adm,
    source_page: page.descriptionurl,
    // Commons가 붙이는 추적용 ?utm_… 꼬리는 뗀다.
    file_url: page.url.split('?')[0],
    file_sha1: converted.raw_sha1,
    webp_sha1: webp.hero,
    thumb_sha1: webp.thumb,
    author,
    license: verdict.licence,
    license_url: verdict.licenceUrl,
    subject: title.replace(/^File:/, ''),
    edited: editsOf(converted),
    revision_id: String(revid),
    checked_at: date,
    reviewer,
    ...(pick.flickr_checked ? { flickr_checked: pick.flickr_checked } : {}),
  }
}
