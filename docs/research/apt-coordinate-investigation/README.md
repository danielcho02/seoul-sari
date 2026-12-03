# #17 조사 재현 코드

조사 보고서: [2026-12-03](../2026-12-03-apt-coordinate-investigation.md). 제품 코드/배치가 아니라 로컬 연구용 파일이다. 이전 조사 ZIP에서 PNU를 직접 사용했던 잘못된 D 및 통합 스크립트는 재사용하지 않았다. 기존 B/E 및 초기 진단, 수정 D/C/GIS 및 최종 집계만 보존했다. 원천 및 실데이터 후보별 CSV는 이 폴더에 넣지 않는다.

## 환경과 입력

- Windows PowerShell, 프로젝트 `backend`의 기존 uv 환경, `sari.data.snapshot.read_snapshot`, openpyxl(E 조사만).
- 로컬 PostGIS `sari-postgis-local`, DB `sari_dev`, 사용자 `postgres`. 기존 `building`, `apt_complex`, `adm_beop_map`, `adm_dong` 실데이터 필요. SQL은 기본 읽기 전용 트랜잭션으로 실행한다. 이전 조사 기준 아파트 3,130개/기존 좌표 873개. 재실행 시 `load_unit`의 OA·아파트 건물·행정동·법정동 매핑 스냅샷과 체크섬을 확인한다. 아파트 건물의 적재 스냅샷에 포함된 계약 기간과 OA 체크섬을 기록하며, 원본 OA 경로와 적재 기록 또는 OA·건물 체크섬이 다르면 중단한다.
- OA-15818: `backend/data/raw/seoul-apt/2026-12-01/` (적재 당시 보존한 manifest와 원본). 적재 기록은 경로와 DB 내용 체크섬을 담는다. 로컬 OA manifest의 파일 해시는 재실행의 입력을 식별한다. 동일 경로에 덮어쓴 원본이 실제 적재에 사용됐는지는 기존 DB 체크섬만으로 확인할 수 없다.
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

## 빠른 검증: 같은 실행의 후보·도형 CSV 사용

프로젝트 루트에서 실행한다. CSV는 Git 제외된 로컬 `backend/data/derived/apt-match-investigation/`에 있어야 한다. 요약은 대용량 원본·DB·AWS에 접근하지 않는다. 도형 CSV의 `.inputs.json`에 기록된 후보·도형 CSV SHA-256과 건물별 도형 분류·선택 건수를 확인한다. 아래 파일명은 실행에서 출력한 이름으로 바꾼다.

```powershell
cd backend
$script = '../docs/research/apt-coordinate-investigation'
$folder = 'data/derived/apt-match-investigation'
uv run --locked --no-sync python "$script/07_summary.py" "$folder/<후보 CSV 파일명>" "$folder/<도형 CSV 파일명>"
cd ..
```

SHA-256이 없는 최초 조사 CSV는 결과 확인용으로만 `--legacy-unverified` 옵션을 붙여 읽는다. 도형 분류와 선택 건수가 일치하더라도 두 파일이 같은 실행에서 생성됐는지 확인할 수 없다. 최초 집계는 보고서 6장에 기록돼 있다.

## 원천부터 재현(필요한 경우만)

기존 DB에서 읽기 전용 쿼리로 실행한다. 새 스냅샷 적재는 하지 않는다. 스크립트를 직접 경로로 실행할 때 backend의 모듈 탐색을 위해 `$env:PYTHONPATH = '.'`를 현재 작업 환경에 설정한다. 이전 환경 변수를 복원한다. 05와 06은 출력 CSV와 같은 이름의 `.inputs.json`을 생성한다. 각각 CSV와 같은 폴더에 둔다. 05의 후보 파일에는 DB 적재 기록·로컬 OA manifest·GIS ZIP·C/D 주소 원천의 지문을 포함한다. 06은 후보 파일, GIS ZIP, 도형을 읽을 때의 DB 적재 기록을 05와 대조한다. 07은 06의 메타데이터로 후보·도형 파일의 해시를 검증한다. 08은 05의 메타데이터로 후보 파일과 C 건물DB 기본·관련지번 파일의 해시를 대조한다. SHP 검사에서는 PNU별 WKB를 SQL 입력으로 전달하므로 대량의 메모리 사용 가능성이 있다.

```powershell
# 프로젝트 루트
$script = (Resolve-Path 'docs/research/apt-coordinate-investigation').Path
foreach ($name in @('01_missing_jibun.sql','02_name_matching.sql')) {
    Get-Content "$script/$name" -Raw -Encoding UTF8 -ErrorAction Stop |
        docker exec -i -e PGCLIENTENCODING=UTF8 -e 'PGOPTIONS=-c default_transaction_read_only=on' sari-postgis-local psql -X -U postgres -d sari_dev -v ON_ERROR_STOP=1
    if ($LASTEXITCODE -ne 0) { throw "SQL failed: $name ($LASTEXITCODE)" }
}
& "$script/03_oa_road_fields.ps1"
cd backend
$oldPythonPath = $env:PYTHONPATH
try {
    $env:PYTHONPATH = '.'
    uv run --locked --no-sync python "$script/04_name_kapt.py"
    if ($LASTEXITCODE -ne 0) { throw "04 failed ($LASTEXITCODE)" }
    uv run --locked --no-sync python "$script/05_gis_c_d_candidates.py"
    if ($LASTEXITCODE -ne 0) { throw "05 failed ($LASTEXITCODE)" }
    # 위 출력의 Candidate CSV 경로를 정확히 지정한다.
    $candidate = Read-Host 'Candidate CSV path'
    uv run --locked --no-sync python "$script/06_gis_geometry.py" $candidate
    if ($LASTEXITCODE -ne 0) { throw "06 failed ($LASTEXITCODE)" }
    # 위 출력의 Geometry quality CSV 경로를 정확히 지정한다.
    $geometry = Read-Host 'Geometry quality CSV path'
    uv run --locked --no-sync python "$script/07_summary.py" $candidate $geometry
    if ($LASTEXITCODE -ne 0) { throw "07 failed ($LASTEXITCODE)" }
    uv run --locked --no-sync python "$script/08_juso_evidence.py" $candidate
    if ($LASTEXITCODE -ne 0) { throw "08 failed ($LASTEXITCODE)" }
} finally {
    $env:PYTHONPATH = $oldPythonPath
    cd ..
}
```

07은 기존 OA 좌표, 공동주택 GIS 도형·경계 통과, C 기본 지번 단일 매칭을 건물 키별로 한 번씩 집계하고, C/D 통합 집계도 출력한다. 08은 주소 근거를 집계한다.

합성 회귀 검증은 위와 같은 백엔드 환경과 `PYTHONPATH`에서 `uv run --locked --no-sync python "$script/test_investigation.py"`로 실행한다.

## 보안·검증

대용량 원본과 CSV(좌표·건물 식별자 포함)는 로컬의 Git 제외 `data/raw/`, `data/derived/`에 보관하거나 원래 다운로드 위치에서 읽는다. 파일을 Git에 추가하지 않는다. 카카오/VWorld 지도 확인 좌표를 저장하지 않는다. 스크립트는 로컬 데이터 조회 외에는 AWS를 호출하거나 서비스 DB를 변경하지 않는다. 조사 코드는 서비스 린트·테스트 경로 밖에 배치한다. 합성 입력으로 중복 OA 단지, OA·건물 적재 기록 충돌, 후보·도형 CSV 혼용과 실패 전파, 제안 범위 집계를 검증했다. 정리된 스크립트의 전체 실데이터 재실행은 대기 중이다.
