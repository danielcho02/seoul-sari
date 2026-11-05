// 서울 경계 상자. S4 sari.commute.build.SEOUL_BBOX(위도 최소·최대, 경도 최소·최대)와 같은지 contract.test가 스냅숏으로 확인한다.
// 목업 검증(목적지)과 지도 핀(저장 좌표·지오코딩 결과)이 같이 쓴다.
export const SEOUL_BBOX = [37.413, 37.715, 126.734, 127.27] as const

export function inSeoul({ lat, lng }: { lat: number; lng: number }): boolean {
  const [lat0, lat1, lng0, lng1] = SEOUL_BBOX
  return lat >= lat0 && lat <= lat1 && lng >= lng0 && lng <= lng1
}
