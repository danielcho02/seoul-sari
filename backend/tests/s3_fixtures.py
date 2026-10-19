"""S3 테스트 공용 합성 데이터: 가로로 붙은 정사각형 행정동 3개(한 변 0.02도, 약 1.8×2.2km)."""

import csv
import io
from datetime import date

from sari.data.snapshot import write_snapshot

# (adm_cd10, adm_cd8, 왼쪽 아래 경도). 위도는 모두 37.57~37.59, 대표점은 정사각형 중심.
DONGS = [
    ("1111000001", "11010001", 126.97),
    ("1111000002", "11010002", 126.99),
    ("1114000001", "11020001", 127.01),
]
LAT0 = 37.57
SIZE = 0.02


def center(adm_cd10: str) -> tuple[float, float]:
    x0 = next(x for code, _, x in DONGS if code == adm_cd10)
    return (x0 + SIZE / 2, LAT0 + SIZE / 2)


def insert_dongs(conn) -> None:
    for code10, code8, x0 in DONGS:
        cx, cy = x0 + SIZE / 2, LAT0 + SIZE / 2
        conn.execute(
            "INSERT INTO adm_dong (adm_cd10, adm_cd8, sgg_cd5, gu_name, dong_name, geom,"
            " rep_point, code_base_date) VALUES (%s, %s, %s, '구', '동',"
            " ST_Multi(ST_MakeEnvelope(%s, %s, %s, %s, 4326)),"
            " ST_SetSRID(ST_MakePoint(%s, %s), 4326), DATE '2026-07-01')",
            (code10, code8, code10[:5], x0, LAT0, x0 + SIZE, LAT0 + SIZE, cx, cy),
        )
    conn.commit()


SBIZ_HEADER = [
    "상가업소번호",
    "상호명",
    "상권업종중분류명",
    "상권업종소분류코드",
    "상권업종소분류명",
    "경도",
    "위도",
]
BUS_HEADER = ["노드 ID", "정류소번호", "정류소명", "X좌표", "Y좌표", "정류소 타입"]


def csv_bytes(header: list[str], rows: list[list], encoding: str = "utf-8-sig") -> bytes:
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(header)
    writer.writerows(rows)
    return buf.getvalue().encode(encoding)


# 코드 → (중분류명, 소분류명). 실파일처럼 이름 열을 채운다.
CLASS_NAMES = {
    "G20405": ("종합 소매업", "편의점"),
    "G20404": ("종합 소매업", "슈퍼마켓"),
    "I21201": ("비알코올 음료점업", "카페"),
    "G21501": ("의약품, 의료용 기구, 화장품 및 방향제 소매업", "약국"),
    "I20101": ("한식 음식점업", "백반/한정식"),
    "I21101": ("주점업", "일반 유흥 주점"),
    "Q10201": ("의원", "내과/소아과 의원"),
}


def sbiz_csv(rows: list[tuple], encoding: str = "utf-8-sig") -> bytes:
    """rows: (상가업소번호, 상호명, 소분류코드, 경도, 위도). 분류명은 CLASS_NAMES로 채운다."""
    out = []
    for store_id, name, code, lon, lat in rows:
        mid, sub = CLASS_NAMES.get(code, ("기타", "기타"))
        out.append([store_id, name, mid, code, sub, lon, lat])
    return csv_bytes(SBIZ_HEADER, out, encoding)


def snapshot(tmp_path, source: str, name: str, raw: bytes, collected=date(2026, 10, 19)):
    return snapshot_files(tmp_path, source, {name: raw}, collected)


def snapshot_files(tmp_path, source: str, files: dict, collected=date(2026, 10, 19)):
    return write_snapshot(
        tmp_path,
        source,
        collected,
        files,
        source_url="https://example.com",
        base_date="2026-06-30",
        row_count=sum(raw.count(b"\n") - 1 for raw in files.values()),
    )
