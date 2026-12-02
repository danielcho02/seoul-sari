# #17 조사 재현 코드

조사 보고서: [2026-12-03](../2026-12-03-apt-coordinate-investigation.md). 제품 코드/배치가 아니라 로컬 연구용 파일이다. 이전 조사 ZIP에서 PNU를 직접 사용했던 잘못된 D 및 통합 스크립트는 재사용하지 않았다. 기존 B/E 및 초기 진단, 수정 D/C/GIS 및 최종 집계만 보존했다. 원천 및 실데이터 후보별 CSV는 이 폴더에 넣지 않는다.

## 환경과 입력

- Windows PowerShell, 프로젝트 `backend`의 기존 uv 환경, `sari.data.snapshot.read_snapshot`, openpyxl(E 조사만).
- 로컬 PostGIS `sari-postgis-local`, DB `sari_dev`, 사용자 `postgres`. 기존 `building`, `apt_complex`, `adm_beop_map`, `adm_dong` 실데이터 필요. SQL은 기본 읽기 전용 트랜잭션으로 실행한다. 이전 조사 기준 아파트 3,130개/기존 좌표 873개. 최신 main으로 바꾸더라도 DB 스냅샷이 달라지면 결과가 달라진다.
- OA-15818: `backend/data/raw/seoul-apt/2026-12-01/` (manifest 포함).
- D: `$HOME/Downloads/한국부동산원_공동주택 단지 식별정보_기본정보_20260831.csv` (패턴 `*20260831.csv`, 하나만).
- E: `$HOME/Downloads/20261127_단지_기본정보.xlsx` (패턴 `20261127*.xlsx`, 하나만).
- C: `$HOME/Downloads/202610_건물DB_전체분/build_seoul.txt`, `jibun_seoul.txt`.
- GIS: `$HOME/Downloads/AL_D010_11_20261109.zip` (압축 해제 불필요). 동일 파일 이름이 Downloads 아래 복수이면 스크립트가 중단된다.

## 파일 목록

| 파일 | 설명 |
|---|---|
| 01_missing_jibun.sql | 초기 지번 부족 원인 |
| 02_name_matching.sql | B 이름 정규화 방식 비교 |
| 03_oa_road_fields.ps1 | OA 도로명/승인일 필드 조사 |
| 04_name_kapt.py | B/E 개별 후보, 기존 지번 일관성 |
| 05_gis_c_d_candidates.py | C 기본/관련지번, 수정 D, GIS 속성, 통합 후보 및 로컬 CSV |
| 06_gis_geometry.py | GIS DBF/SHP 매칭과 도형/대표점/경계 검사, 로컬 CSV |
| 07_summary.py | 두 CSV로 최종 상호 배타 분류 및 검토 플래그 산출 |
| 08_juso_evidence.py | 521개 도형 검사 전 미해결 후보의 건물DB 역조회 |
| inspect_*.py | 원본 구조 확인 |

초기 잘못된 D 집계는 보고서에서 과거 결과로만 기록했다. 오피스텔·연립다세대 GIS 초기 참고 수치는 이 아파트 전용 재현 스크립트에서 집계하지 않는다.

## 빠른 검증: 이미 저장된 CSV 사용

프로젝트 루트에서 실행한다. 기존 CSV는 Git 제외된 로컬 `backend/data/derived/apt-match-investigation/`에 있어야 한다. 요약은 대용량 원본·DB·AWS에 접근하지 않는다.

```powershell
cd backend
$script = '../docs/research/apt-coordinate-investigation'
$folder = 'data/derived/apt-match-investigation'
uv run --locked --no-sync python "$script/07_summary.py" "$folder/gis-c-d-candidates-20261203-030648.csv" "$folder/gis-geometry-quality-20261203-031651.csv"
cd ..
```

기존 파일을 사용하는 경우 기대 출력: existing 873, gis_residential 1323, cd_fallback 405, gis_other_pending 288, unmatched 241, 83.10% / 92.30%; 대표점 차이 >50m 311, 분포 >200m 202. 용도 누락 처리 결과(도형 전 기타 용도 291): 50 / 55 / 186.

## 원천부터 재현(필요한 경우만)

기존 DB에서 읽기 전용 쿼리로 실행한다. 새 스냅샷 적재는 하지 않는다. 스크립트를 직접 경로로 실행할 때 backend의 모듈 탐색을 위해 `$env:PYTHONPATH = '.'`를 현재 작업 환경에 설정한다. 이전 환경 변수를 복원한다. 생성되는 CSV 파일명은 timestamp 기반이므로 서로 같은 실행의 두 파일을 명시적으로 지정한다. SHP 검사에서는 PNU별 WKB를 SQL 입력으로 전달하므로 대량의 메모리 사용 가능성이 있다.

```powershell
# 프로젝트 루트
$script = (Resolve-Path 'docs/research/apt-coordinate-investigation').Path
foreach ($name in @('01_missing_jibun.sql','02_name_matching.sql')) {
    Get-Content "$script/$name" -Raw -Encoding UTF8 |
        docker exec -i -e PGCLIENTENCODING=UTF8 -e 'PGOPTIONS=-c default_transaction_read_only=on' sari-postgis-local psql -U postgres -d sari_dev -v ON_ERROR_STOP=1
}
& "$script/03_oa_road_fields.ps1"
cd backend
$oldPythonPath = $env:PYTHONPATH
try {
    $env:PYTHONPATH = '.'
    uv run --locked --no-sync python "$script/04_name_kapt.py"
    uv run --locked --no-sync python "$script/05_gis_c_d_candidates.py"
    # 위 출력의 Candidate CSV 경로를 정확히 지정한다.
    $candidate = Read-Host 'Candidate CSV path'
    uv run --locked --no-sync python "$script/06_gis_geometry.py" $candidate
    # 위 출력의 Geometry quality CSV 경로를 정확히 지정한다.
    $geometry = Read-Host 'Geometry quality CSV path'
    uv run --locked --no-sync python "$script/07_summary.py" $candidate $geometry
    uv run --locked --no-sync python "$script/08_juso_evidence.py" $candidate
} finally {
    $env:PYTHONPATH = $oldPythonPath
    cd ..
}
```

05의 NULL 문자 정규화는 기타 용도 분류를 수정하되 기존 PNU/02000 집계 기준을 바꾸지 않는다. 06은 기존 조건을 유지하고 레코드 길이 및 숫자 PNU 검사를 추가했다. 07은 기존 두 CSV에 대한 재집계에 파일 키 집합 일치 검사를 추가했다. 08의 결과는 주소 확인이지 좌표 정확도 검증이 아니다.

## 보안·검증

대용량 원본과 CSV(좌표·건물 식별자 포함)는 로컬의 Git 제외 `data/raw/`, `data/derived/`에 보관하거나 원래 다운로드 위치에서 읽는다. 파일을 Git에 추가하지 않는다. 카카오/VWorld 지도 확인 좌표를 저장하지 않는다. 스크립트는 로컬 데이터 조회 외에는 AWS를 호출하거나 서비스 DB를 변경하지 않는다. 조사 코드는 서비스 린트·테스트 경로 밖에 배치한다. PR용 파일의 문법 검사는 수행했으나 사용자의 실데이터 원본 및 로컬 DB에서 패키지 전체를 다시 실행하지 않았다.
