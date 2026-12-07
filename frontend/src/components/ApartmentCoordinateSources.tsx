function SourceLink({ href, children }: { href: string; children: string }) {
  return (
    <a href={href} target="_blank" rel="noopener noreferrer">
      {children} <span className="sr-only">(새 탭에서 열림)</span>
    </a>
  )
}

export default function ApartmentCoordinateSources() {
  return (
    <>
      <p>
        서울특별시 <SourceLink href="https://data.seoul.go.kr/dataList/OA-15818/S/1/datasetView.do">서울시 공동주택 아파트 정보</SourceLink>
        (OA-15818, 2026년 12월 1일 수집본)의 단지 좌표를 거래 지번과 먼저 연결했습니다.
      </p>
      <p>
        남은 아파트는 행정안전부 <SourceLink href="https://business.juso.go.kr/jst/jstAddressDownload?menu=7">도로명주소 건물DB</SourceLink>
        (2026년 10월 서울 전체분)의 기본지번으로 도로명주소와 거래 지번을 연결하고, 일치한 서울시 단지의 좌표를 사용했습니다.
      </p>
    </>
  )
}
