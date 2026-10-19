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


SBIZ_HEADER = ["상가업소번호", "상호명", "상권업종소분류코드", "경도", "위도"]
BUS_HEADER = ["노드 ID", "정류소번호", "정류소명", "X좌표", "Y좌표", "정류소 타입"]


def csv_bytes(header: list[str], rows: list[list], encoding: str = "utf-8-sig") -> bytes:
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(header)
    writer.writerows(rows)
    return buf.getvalue().encode(encoding)


def snapshot(tmp_path, source: str, name: str, raw: bytes, collected=date(2026, 10, 19)):
    return write_snapshot(
        tmp_path,
        source,
        collected,
        {name: raw},
        source_url="https://example.com",
        base_date="2026-06-30",
        row_count=raw.count(b"\n") - 1,
    )
