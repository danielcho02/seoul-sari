# 전월세 데이터 정제 및 편향 점검 (S1b / #11)

## 1. 목적

2025-09-30 계약분 전후의 공개 거래 표본 변화가
서울시 구별 월세 시세에 미치는 영향을 점검한다.

거래 건수는 표본 분포와 데이터 품질 확인에만 사용하며
지역의 인기 또는 추천 점수로 사용하지 않는다.

## 2. 검증 데이터

- 출처: 서울시 전월세가 정보 OA-21276
- 대상 계약월: 2024-10 ~ 2026-09
- 비교 기간 A: 2024-10-01 ~ 2025-09-30
- 비교 기간 B: 2025-10-01 ~ 2026-09-30
- 정제 기준: sari.data.rent_clean
- 데이터 스냅샷 SHA-256: 미확정
- 검증 코드 커밋: 미확정
- 검증 상태: 실측 대기

계약일 기준으로 동일한 길이의 12개월 구간을 비교한다.
계약일과 수집일을 혼동하지 않는다.

## 3. 정제 결과

| 항목 | 기간 A | 기간 B |
|---|---:|---:|
| 대상 계약월 원본 행 수 | 미측정 | 미측정 |
| 갱신 계약 제외 수 | 미측정 | 미측정 |
| 신규·갱신 빈 값 수 | 미측정 | 미측정 |
| 신규·갱신 빈 값 비율 | 미측정 | 미측정 |
| 알 수 없는 신규·갱신 값 | 미측정 | 미측정 |
| 완전 중복 제외 수 | 미측정 | 미측정 |
| 형식 오류 수 | 미측정 | 미측정 |
| 정제 후 계약 수 | 미측정 | 미측정 |

페이지 전체 행 수와 실제 대상 계약월의 행 수를 구분한다.
빈 값 비율은 CleanReport.blank_share 기준으로 보고한다.

## 4. 구별 월세 중앙값 변화

신규 월세 계약을 대상으로 법정동코드 앞 5자리의 자치구코드로
집계한다. 행정동 매핑으로 인한 거래 중복을 피한다.

다음 SQL은 정제 완료된 rent_contract에서 비교 결과를 산출한다.

```sql
WITH grouped AS (
    SELECT
        left(beop_cd10, 5) AS gu_code,
        CASE
            WHEN contract_date <= DATE '2025-09-30'
            THEN 'before'
            ELSE 'after'
        END AS period,
        count(*) AS n,
        percentile_cont(0.5)
            WITHIN GROUP (ORDER BY rent_man) AS rent_p50,
        percentile_cont(0.5)
            WITHIN GROUP (ORDER BY deposit_man) AS deposit_p50
    FROM rent_contract
    WHERE contract_date BETWEEN DATE '2024-10-01'
                            AND DATE '2026-09-30'
      AND new_renewal = '신규'
      AND rent_kind = 'wolse'
    GROUP BY 1, 2
)
SELECT
    coalesce(a.gu_code, b.gu_code) AS gu_code,
    a.n AS before_n,
    b.n AS after_n,
    a.rent_p50 AS before_rent_p50,
    b.rent_p50 AS after_rent_p50,
    b.rent_p50 - a.rent_p50 AS rent_change,
    a.deposit_p50 AS before_deposit_p50,
    b.deposit_p50 AS after_deposit_p50
FROM (
    SELECT * FROM grouped WHERE period = 'before'
) AS a
FULL OUTER JOIN (
    SELECT * FROM grouped WHERE period = 'after'
) AS b USING (gu_code)
ORDER BY gu_code;
```

실제 결과: 미측정.

월세와 보증금 중앙값을 함께 비교한다.
표본 구성, 주거유형, 면적, 계약 조건 및 시장 변화가 영향을
줄 수 있으므로 중앙값 변화만으로 공개 표본 감소의 인과관계를
확정하지 않는다.

## 5. 신규·갱신 빈 값 민감도

기존 clean_rows를 사용한다.

- 기준: include_blank_flag=False
- 비교: include_blank_flag=True
- 빈 값 비율이 10%를 초과하면 두 조건의 월세 및 보증금
  중앙값 차이를 비교한다.

동일한 원본 스냅샷과 계약월 범위를 사용하며
운영 rent_contract를 수정하지 않고 별도로 비교한다.

실측 및 규칙 유지 여부: 미확정.

## 6. 시세 통계 대체 비율

```sql
SELECT
    fallback,
    count(*) AS n,
    round(
        100.0 * count(*) / sum(count(*)) OVER (),
        2
    ) AS share_pct
FROM rent_stats
WHERE type_mask = 15
GROUP BY fallback
ORDER BY fallback;
```

전체 유형 기준 427개 행정동 × 3개 면적 구간,
총 1,281개 통계의 대체 수준별 분포를 보고한다.

실측 결과: 미측정.

## 7. 상식 범위 검사

관악구·광진구·동대문구의 33㎡ 이하 신규 월세 계약에 대해
중앙값 40~75만원 범위 충족 여부를 확인한다.

```sql
SELECT
    left(beop_cd10, 5) AS gu_code,
    count(*) AS n,
    percentile_cont(0.5)
        WITHIN GROUP (ORDER BY rent_man) AS rent_p50
FROM rent_contract
WHERE contract_date BETWEEN DATE '2025-10-01'
                        AND DATE '2026-09-30'
  AND rent_kind = 'wolse'
  AND new_renewal = '신규'
  AND area_band = 'le33'
  AND left(beop_cd10, 5) IN ('11620', '11215', '11230')
GROUP BY 1
ORDER BY 1;
```

| 자치구 | 월세 중앙값 | 판단 |
|---|---:|---|
| 관악구 | 미측정 | 대기 |
| 광진구 | 미측정 | 대기 |
| 동대문구 | 미측정 | 대기 |

## 8. 최종 판단

실데이터 검증 후 작성한다.

- 표본 감소 전후의 중앙값 변화
- 신규·갱신 빈 값 제외 정책 유지 여부
- 통계 대체 수준별 비율
- 상식 범위 검사 결과
- 예상 월세 모델 학습에 미치는 영향
- 데이터의 한계