import type { AreaMeta } from '../api/types'
import { FACILITY_COORDINATE_NOTE, SAFETY_PROXY_NOTE } from '../lib/safety'
import { CREDITS_PAGE } from '../media/media'
import ApartmentCoordinateSources from './ApartmentCoordinateSources'

// public/data/adm_dong_20260701.geojson의 attribution과 같아야 한다(App.test가 확인).
export const GEO_ATTRIBUTION =
  '행정동 경계: vuski/admdongkor ver20260701 (CC BY 4.0), 원자료 통계청 SGIS 행정구역 경계(공공누리 제1유형)'

// public/data/subway_osm.geojson의 attribution과 같아야 한다(App.test가 확인).
export const SUBWAY_ATTRIBUTION =
  '지하철 노선·역 위치: © OpenStreetMap contributors (ODbL 1.0). 노선색: 서울교통공사 공식 색. 역 사이는 직선으로 이은 개략도'

// 데이터 안내 모달의 내용. 결과 머리줄과 바닥글에서 연다.
// 예시 데이터(isSample)일 때는 시세·통근 원자료 출처를 들지 않는다. 지어낸 숫자에 실제 출처를 붙이지 않기 위해서다.
export default function DataGuide({ meta, isSample }: { meta: AreaMeta | null; isSample: boolean }) {
  const rate = isSample ? undefined : meta?.sources.conversion_rate
  return (
    <dl className="guide">
      <div>
        <dt>시세</dt>
        {isSample ? (
          <dd>예시 데이터입니다. 화면을 보여 주려고 만든 숫자이고 실제 시세가 아닙니다.</dd>
        ) : (
          <dd>
            과거 실거래 기반 추정 시세(관리비 별도). 신규 계약 12개월 중앙값
            {meta && ` · ${meta.rent_period} · 기준일 ${meta.sources.rent}`}
          </dd>
        )}
      </div>
      {rate && (
        <div>
          <dt>전월세전환율</dt>
          {rate.as_of !== null && rate.rate_pct !== null ? (
            <dd>
              현재 응답: {rate.as_of} 기준 {rate.rate_pct}%{rate.stale && ' · 이전 기준월 값 사용'}. 적용 기준은
              한국부동산원 R-ONE 서울 연립·다세대(A_2024_00160)의 규모별 전환율을 모든 주거유형의 공통 대리값으로 쓰는 것입니다.
              33㎡ 이하에는 원천 통계의 30㎡ 이하 요율을 적용합니다.
            </dd>
          ) : (
            <dd>전월세전환율 자료가 없습니다.</dd>
          )}
        </div>
      )}
      <div>
        <dt>표본 부족</dt>
        <dd>동 표본이 30건보다 적으면 구 값, 구도 적으면 서울 값으로 대신합니다. 목록과 상세에 표시합니다.</dd>
      </div>
      <div>
        <dt>통근</dt>
        <dd>통근시간은 지하철 기준(도보 포함). 버스는 준비 중이고, 역에서 1km 넘게 먼 동은 따로 표시합니다.</dd>
      </div>
      <div>
        <dt>안심 · 방범시설</dt>
        <dd>
          {SAFETY_PROXY_NOTE} 범죄 위험이 높다고 판단해 시설을 더 설치한 곳은 개소 수가 많을 수 있습니다.
          추천 카드와 상세의 개소 수는 기준 위치에서 600m 안의 시설을 세므로 이웃 동의 시설도 포함됩니다.
          지도에는 선택한 행정동 경계 안의 시설 위치와 개소 수를 표시합니다.
          실데이터 출처는 행정안전부 CCTV·안전비상벨 정보(이용허락범위 제한 없음)입니다.
          {isSample ? ' 예시 지도의 시설 위치는 시연용 가상 자료입니다.' : ' ' + FACILITY_COORDINATE_NOTE}
        </dd>
      </div>
      <div>
        <dt>출처</dt>
        <dd>
          {!isSample && (
            <>
              서울 열린데이터광장 전월세가 정보·국토교통부 전월세 실거래가, 서울교통공사·서울 열린데이터광장 역·시간표(공공누리 제1유형).
              <br />
            </>
          )}
          {GEO_ATTRIBUTION}
          <br />
          {SUBWAY_ATTRIBUTION}{' '}
          <a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noopener noreferrer">
            OSM 저작권
          </a>
        </dd>
      </div>
      {!isSample && (
        <div>
          <dt>아파트 좌표 출처</dt>
          <dd><ApartmentCoordinateSources /></dd>
        </div>
      )}
      <div>
        <dt>사진</dt>
        <dd>
          공개 라이선스 사진을 필요하면 16:10으로 자르고 WebP로 바꿨습니다.{' '}
          <a href={CREDITS_PAGE} target="_blank" rel="noopener noreferrer">
            사진 출처 <span className="sr-only">(새 탭에서 열림)</span>
          </a>
        </dd>
      </div>
      <div>
        <dt>글꼴</dt>
        <dd>
          {/* 글꼴 파일을 번들에 넣어 배포하므로 OFL-1.1 고지를 함께 둔다. */}
          Pretendard — Copyright (c) 2021 Kil Hyung-jin, with Reserved Font Name Pretendard.{' '}
          <a href="https://openfontlicense.org" target="_blank" rel="noopener noreferrer">
            SIL Open Font License 1.1
          </a>{' '}
          ·{' '}
          <a href="https://github.com/orioncactus/pretendard" target="_blank" rel="noopener noreferrer">
            원본
          </a>
        </dd>
      </div>
    </dl>
  )
}
