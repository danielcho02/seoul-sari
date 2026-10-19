import io
import zipfile
from datetime import date

import psycopg
import pytest

from sari.data.adm_dong import LoadHeldError
from sari.data.kikmix import ARCHIVE_FILE, MEMBER, load_beop_map
from sari.data.snapshot import write_snapshot

HEADER = "행정동코드 시도명 시군구명 읍면동명 법정동코드 동리명 생성일자 말소일자 "


def _line(h: str, region: str, b: str, beop_name: str, deleted: str = "") -> str:
    return f"{h} {region}          {b} {beop_name}          20081101 {deleted}         "


LINES = [
    _line("1100000000", "서울특별시", "1100000000", "서울특별시"),
    _line("1111000000", "서울특별시 종로구", "1111000000", "종로구"),
    _line("1111000001", "서울특별시 종로구 가동", "1111010100", "청운동"),
    _line("1111000001", "서울특별시 종로구 가동", "1111010200", "신교동"),
    _line("1111000002", "서울특별시 종로구 나동", "1111010200", "신교동"),
    _line("1114000001", "서울특별시 중구 다동", "1114010100", "무교동"),
    _line("1114000001", "서울특별시 중구 다동", "1114010900", "옛동", deleted="20200101"),
    _line("2611000001", "부산광역시 중구 부산동", "2611010100", "영주동"),
]


def _archive(lines: list[str]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr(MEMBER, "\r\n".join([HEADER, *lines]).encode("cp949"))
    return buf.getvalue()


def _snapshot(tmp_path, lines=LINES, base_date="2026-07-01", collected=date(2026, 10, 19)):
    return write_snapshot(
        tmp_path,
        "kikmix",
        collected,
        {ARCHIVE_FILE: _archive(lines)},
        source_url="https://example.com",
        base_date=base_date,
        row_count=len(lines),
    )


@pytest.fixture
def dong_db(migrated_db):
    with psycopg.connect(migrated_db) as conn:
        for code, code8, sgg, gu, dong in [
            ("1111000001", "11010001", "11110", "종로구", "가동"),
            ("1111000002", "11010002", "11110", "종로구", "나동"),
            ("1114000001", "11020001", "11140", "중구", "다동"),
        ]:
            conn.execute(
                "INSERT INTO adm_dong (adm_cd10, adm_cd8, sgg_cd5, gu_name, dong_name, geom,"
                " rep_point, code_base_date) VALUES (%s, %s, %s, %s, %s,"
                " ST_Multi(ST_MakeEnvelope(127, 37, 127.01, 37.01, 4326)),"
                " ST_SetSRID(ST_MakePoint(127.005, 37.005), 4326), '2026-07-01')",
                (code, code8, sgg, gu, dong),
            )
    return migrated_db


def _load(conn, folder, beop=3):
    return load_beop_map(conn, folder, expected_beop=beop)


def test_loads_seoul_dong_level_mapping_only(dong_db, tmp_path):
    with psycopg.connect(dong_db) as conn:
        result = _load(conn, _snapshot(tmp_path))
        rows = conn.execute(
            "SELECT adm_cd10, beop_cd10, beop_name FROM adm_beop_map ORDER BY 1, 2"
        ).fetchall()

    assert (result.rows, result.beop_count) == (4, 3)
    assert rows == [
        ("1111000001", "1111010100", "청운동"),
        ("1111000001", "1111010200", "신교동"),
        ("1111000002", "1111010200", "신교동"),
        ("1114000001", "1114010100", "무교동"),
    ]


def test_reload_is_idempotent(dong_db, tmp_path):
    folder = _snapshot(tmp_path)
    with psycopg.connect(dong_db) as conn:
        first = _load(conn, folder)
        second = _load(conn, folder)
        count = conn.execute("SELECT count(*) FROM adm_beop_map").fetchone()[0]
        stored = conn.execute("SELECT checksum FROM load_unit WHERE source = 'kikmix'").fetchone()[
            0
        ]

    assert first.checksum == second.checksum == stored
    assert count == 4


def test_rejects_wrong_base_date(dong_db, tmp_path):
    with psycopg.connect(dong_db) as conn:
        with pytest.raises(ValueError, match="기준일"):
            _load(conn, _snapshot(tmp_path, base_date="2026-01-01"))


def test_rejects_unknown_dong_code(dong_db, tmp_path):
    extra = _line("1117000001", "서울특별시 용산구 라동", "1117010100", "후암동")
    with psycopg.connect(dong_db) as conn:
        with pytest.raises(ValueError, match="adm_dong에 없는"):
            _load(conn, _snapshot(tmp_path, lines=[*LINES, extra]), beop=4)


def test_rejects_dong_without_mapping(dong_db, tmp_path):
    without_nadong = [line for line in LINES if not line.startswith("1111000002")]
    with psycopg.connect(dong_db) as conn:
        with pytest.raises(ValueError, match="매핑 없는 행정동"):
            _load(conn, _snapshot(tmp_path, lines=without_nadong))


def test_rejects_unexpected_beop_count(dong_db, tmp_path):
    with psycopg.connect(dong_db) as conn:
        with pytest.raises(ValueError, match="법정동 수"):
            _load(conn, _snapshot(tmp_path), beop=467)


def test_rejects_malformed_seoul_line(dong_db, tmp_path):
    broken = "1111000003 서울특별시 종로구 마동 이상한줄"
    with psycopg.connect(dong_db) as conn:
        with pytest.raises(ValueError, match="형식"):
            _load(conn, _snapshot(tmp_path, lines=[*LINES, broken]))


def test_sharp_drop_is_held(dong_db, tmp_path):
    with psycopg.connect(dong_db) as conn:
        _load(conn, _snapshot(tmp_path))
        conn.execute("UPDATE load_unit SET row_count = 1000 WHERE source = 'kikmix'")
        conn.commit()
        with pytest.raises(LoadHeldError):
            _load(conn, _snapshot(tmp_path, collected=date(2026, 10, 20)))
        assert conn.execute("SELECT count(*) FROM adm_beop_map").fetchone()[0] == 4
