function SourceLink({ href, children }: { href: string; children: string }) {
  return (
    <a href={href} target="_blank" rel="noopener noreferrer">
      {children} <span className="sr-only">(새 탭에서 열림)</span>
    </a>
  )
}

// 2026-12-05 건물 발행본에 사용한 원천과 가공 경로.
export default function ApartmentCoordinateSources() {
  return (
    <>
      <p>
        서울특별시 <SourceLink href="https://data.seoul.go.kr/dataList/OA-15818/S/1/datasetView.do">서울시 공동주택 아파트 정보</SourceLink>
        (OA-15818, 2026년 12월 1일 수집본)의 단지 좌표를 거래 지번과 먼저 연결했습니다.
      </p>
      <p>
        연결되지 않은 아파트는 국토교통부 <SourceLink href="https://www.data.go.kr/data/15083092/fileData.do">GIS건물통합정보</SourceLink>
        (서울, 2026년 11월 9일 자료)의 공동주택 도형에서 지번별 대표점을 계산했습니다.
        공공데이터포털은 2026년 8월 9일 자료의 이용조건을 <SourceLink href="https://www.kogl.or.kr/info/licenseType1.do">공공누리 제1유형(출처표시)</SourceLink>으로 안내합니다.
      </p>
      <p>
        남은 아파트는 행정안전부 <SourceLink href="https://business.juso.go.kr/jst/jstAddressDownload?menu=7">도로명주소 건물DB</SourceLink>
        (2026년 10월 서울 전체분)의 기본지번으로 도로명주소와 거래 지번을 연결하고, 일치한 서울시 단지의 좌표를 사용했습니다.
      </p>
    </>
  )
}
