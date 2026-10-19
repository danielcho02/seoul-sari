import json
from collections import defaultdict
from datetime import date

import psycopg
import pytest
from psycopg.conninfo import make_conninfo

from sari.data.rent import SOURCE, load_rent, refresh_rent_stats
from sari.data.rent import main as rent_main
from sari.data.snapshot import write_snapshot
from sari.db.migrate import ensure_login_role
from tests.test_rent_clean import raw_row

COLLECTED = date(2026, 10, 19)  # 통계 기간: 2025-09-01 ~ 2026-08-31(최근 2개월 제외)

# 행정동 3개·구 2개. 법정동 X는 가동·나동이 함께 쓴다.
DONGS = [
    ("1111051500", "11110515", "11110", "종로구", "가동"),
    ("1111052000", "11110520", "11110", "종로구", "나동"),
    ("1114052000", "11140520", "11140", "중구", "다동"),
]
BEOP_MAP = [
    ("1111051500", "1111010100", "X동"),
    ("1111052000", "1111010100", "X동"),
    ("1111052000", "1111010200", "Y동"),
    ("1114052000", "1114010300", "Z동"),
]


def _seed_dongs(conn: psycopg.Connection) -> None:
    for i, (cd10, cd8, sgg, gu, dong) in enumerate(DONGS):
        conn.execute(
            "INSERT INTO adm_dong (adm_cd10, adm_cd8, sgg_cd5, gu_name, dong_name, geom,"
            " rep_point, code_base_date) VALUES (%s, %s, %s, %s, %s,"
            " ST_Multi(ST_MakeEnvelope(%s, 37.5, %s, 37.51, 4326)),"
            " ST_SetSRID(ST_MakePoint(%s, 37.505), 4326), '2026-07-01')",
            (cd10, cd8, sgg, gu, dong, 127 + i / 100, 127.009 + i / 100, 127.005 + i / 100),
        )
    with conn.cursor() as cur:
        cur.executemany("INSERT INTO adm_beop_map VALUES (%s, %s, %s, '2026-07-01')", BEOP_MAP)


def contract(beop10: str, day: str, rent: int, deposit: int = 1000, area: str = "23", **kw) -> dict:
    # FLR로 행을 구분해 완전 중복 제거에 걸리지 않게 한다.
    contract.seq += 1
    return raw_row(
        CGG_CD=beop10[:5],
        STDG_CD=beop10[5:],
        CTRT_DAY=day,
        RTFE=str(rent),
        GRFE=str(deposit),
        RENT_AREA=area,
        FLR=str(contract.seq),
        **kw,
    )


contract.seq = 0


def _snapshot(tmp_path, rows: list[dict], months: list[str] | None = None, collected=COLLECTED):
    by_month: dict[str, list[dict]] = defaultdict(list)
    for m in months or []:
        by_month[m]
    for r in rows:
        day = r["CTRT_DAY"]
        by_month[f"{day[:4]}-{day[4:6]}"].append(r)
    files = {
        f"{m}_0001.json": json.dumps(
            {
                "tbLnOpendataRentV": {
                    "list_total_count": len(rs),
                    "RESULT": {"CODE": "INFO-000", "MESSAGE": "정상 처리되었습니다"},
                    "row": rs,
                }
            },
            ensure_ascii=False,
        ).encode()
        for m, rs in by_month.items()
    }
    return write_snapshot(
        tmp_path / collected.isoformat(),
        SOURCE,
        collected,
        files,
        source_url="https://example.com",
        base_date=collected.isoformat(),
        row_count=sum(len(rs) for rs in by_month.values()),
    )


@pytest.fixture
def conn(migrated_db):
    with psycopg.connect(migrated_db) as c:
        _seed_dongs(c)
        c.commit()
        yield c


def _stats(conn, htype="all"):
    return {
        (r[0], r[1]): r[2:]
        for r in conn.execute(
            "SELECT adm_cd10, area_band, fallback, n, shared_beop FROM rent_stats"
            " WHERE housing_type = %s",
            (htype,),
        ).fetchall()
    }


def _boundary_rows() -> list[dict]:
    rows = [contract("1111010100", "20260510", 50) for _ in range(29)]  # X: 가동·나동 공유
    rows.append(contract("1111010200", "20260511", 50))  # Y: 나동만
    rows += [contract("1114010300", "20260512", 70) for _ in range(5)]  # Z: 다동
    rows.append(contract("1114010300", "20260513", 80, area="45"))
    rows.append(contract("1111010200", "20260514", 120, area="84", BLDG_USG="아파트"))
    return rows


def test_every_dong_and_band_has_all_type_value_with_fallback_at_n30(conn, tmp_path):
    load_rent(conn, _snapshot(tmp_path, _boundary_rows()))
    stats = _stats(conn)

    assert len(stats) == 3 * 3
    # 나동: X 29 + Y 1 = 30건이라 동 값(경계 포함), 공유 법정동 표시
    assert stats[("1111052000", "le33")] == ("dong", 30, True)
    # 가동: 29건 → 종로구 30건으로 대체
    assert stats[("1111051500", "le33")] == ("gu", 30, False)
    # 다동: 5건, 중구도 5건 → 서울 35건
    assert stats[("1114052000", "le33")] == ("seoul", 35, False)
    assert stats[("1111051500", "gt60")] == ("seoul", 1, False)


def test_fallback_threshold_is_configurable(conn, tmp_path):
    load_rent(conn, _snapshot(tmp_path, _boundary_rows()), min_n=5)

    assert _stats(conn)[("1114052000", "le33")] == ("dong", 5, False)


def test_percentiles_match_hand_computation(conn, tmp_path):
    rows = [
        contract("1114010300", "20260510", rent, deposit)
        for rent, deposit in [(40, 500), (50, 1000), (60, 1000), (70, 2000)]
    ]
    rows.append(contract("1114010300", "20260510", 0, 30000))  # 전세는 월세 통계에서 뺀다
    load_rent(conn, _snapshot(tmp_path, rows), min_n=4)

    got = conn.execute(
        "SELECT rent_p25, rent_p50, rent_p75, deposit_p25, deposit_p50, deposit_p75, n"
        " FROM rent_stats WHERE adm_cd10 = '1114052000' AND housing_type = '연립다세대'"
        " AND area_band = 'le33'"
    ).fetchone()

    assert [float(v) for v in got] == [47.5, 55, 62.5, 875, 1000, 1250, 4]


def test_stats_window_excludes_recent_two_months_and_old_rows(conn, tmp_path):
    rows = [
        contract("1114010300", "20260831", 50),  # 기간 끝
        contract("1114010300", "20250901", 60),  # 기간 시작
        contract("1114010300", "20260901", 999),  # 최근 2개월(9·10월) 제외
        contract("1114010300", "20250831", 999),  # 12개월보다 오래됨
    ]
    load_rent(conn, _snapshot(tmp_path, rows), min_n=1)

    got = conn.execute(
        "SELECT n, rent_p50, period_start::text, period_end::text FROM rent_stats"
        " WHERE adm_cd10 = '1114052000' AND housing_type = 'all' AND area_band = 'le33'"
    ).fetchone()

    assert got == (2, 55, "2025-09-01", "2026-08-31")
    assert conn.execute("SELECT count(*) FROM rent_contract").fetchone()[0] == 4


def test_reload_same_snapshot_is_idempotent(conn, tmp_path):
    folder = _snapshot(tmp_path, _boundary_rows() + [contract("1111010100", "20260601", 55)])

    first = load_rent(conn, folder)
    units1 = conn.execute(
        "SELECT unit, row_count, checksum FROM load_unit ORDER BY unit"
    ).fetchall()
    stats1 = conn.execute("SELECT * FROM rent_stats ORDER BY 1, 2, 3").fetchall()
    second = load_rent(conn, folder)
    units2 = conn.execute(
        "SELECT unit, row_count, checksum FROM load_unit ORDER BY unit"
    ).fetchall()
    stats2 = conn.execute("SELECT * FROM rent_stats ORDER BY 1, 2, 3").fetchall()

    assert first.rows == second.rows == 38
    assert units1 == units2
    assert [u[:2] for u in units1] == [("2026-05", 37), ("2026-06", 1)]
    assert [s[:-1] for s in stats1] == [s[:-1] for s in stats2]  # computed_at 빼고 같다
    assert conn.execute("SELECT count(*) FROM rent_contract").fetchone()[0] == 38


def test_month_that_drops_by_more_than_half_is_held(conn, tmp_path):
    may = [contract("1114010300", "20260510", 50) for _ in range(10)]
    load_rent(conn, _snapshot(tmp_path, may))

    later = date(2026, 11, 19)
    new_may = may[:4]
    june = [contract("1114010300", "20260610", 60) for _ in range(3)]
    result = load_rent(conn, _snapshot(tmp_path, new_may + june, collected=later))

    assert result.held == ["2026-05"]
    assert result.replaced == ["2026-06"]
    months = dict(
        conn.execute("SELECT contract_month, count(*) FROM rent_contract GROUP BY 1").fetchall()
    )
    assert months == {"2026-05": 10, "2026-06": 3}


def test_empty_month_file_still_counts_as_a_unit(conn, tmp_path):
    load_rent(conn, _snapshot(tmp_path, [contract("1114010300", "20260510", 50)]))

    result = load_rent(
        conn, _snapshot(tmp_path, [], months=["2026-05"], collected=date(2026, 11, 1))
    )

    assert result.held == ["2026-05"]


def test_rows_outside_file_month_are_dropped(conn, tmp_path):
    folder = _snapshot(tmp_path, [contract("1114010300", "20260510", 50)])
    page = folder / "2026-05_0001.json"
    body = json.loads(page.read_text(encoding="utf-8"))
    body["tbLnOpendataRentV"]["row"].append(contract("1114010300", "20260610", 50))
    files = {page.name: json.dumps(body, ensure_ascii=False).encode()}
    folder = write_snapshot(
        tmp_path / "b",
        SOURCE,
        COLLECTED,
        files,
        source_url="https://example.com",
        base_date="2026-10-19",
        row_count=2,
    )

    result = load_rent(conn, folder)

    assert result.rows == 1
    assert result.report.out_of_period == 1


def test_rejects_manifest_row_count_mismatch_and_error_pages(conn, tmp_path):
    good = {
        "tbLnOpendataRentV": {
            "RESULT": {"CODE": "INFO-000"},
            "row": [contract("1114010300", "20260510", 50)],
        }
    }
    bad = {"RESULT": {"CODE": "ERROR-500", "MESSAGE": "서버 오류"}}
    for name, body, count, msg in [
        ("a", good, 2, "행 수"),
        ("b", bad, 0, "ERROR-500"),
    ]:
        folder = write_snapshot(
            tmp_path / name,
            SOURCE,
            COLLECTED,
            {"2026-05_0001.json": json.dumps(body, ensure_ascii=False).encode()},
            source_url="https://example.com",
            base_date="2026-10-19",
            row_count=count,
        )
        with pytest.raises(ValueError, match=msg):
            load_rent(conn, folder)
    assert conn.execute("SELECT count(*) FROM rent_contract").fetchone()[0] == 0


def test_rejects_unexpected_file_name(conn, tmp_path):
    folder = write_snapshot(
        tmp_path,
        SOURCE,
        COLLECTED,
        {"page1.json": b"{}"},
        source_url="https://example.com",
        base_date="2026-10-19",
        row_count=0,
    )
    with pytest.raises(ValueError, match="파일 이름"):
        load_rent(conn, folder)


def test_refresh_stats_alone_reports_fallback_counts(conn, tmp_path):
    load_rent(conn, _snapshot(tmp_path, _boundary_rows()))

    with conn.transaction():
        result = refresh_rent_stats(conn, COLLECTED)

    assert result.levels["dong"] >= 1
    assert (
        sum(result.levels.values()) == conn.execute("SELECT count(*) FROM rent_stats").fetchone()[0]
    )


def test_api_role_reads_rent_tables_but_cannot_write(migrated_db):
    with psycopg.connect(migrated_db) as c:
        ensure_login_role(c, "sari_api", "sari_read", "test-only-password")
        c.commit()
    api_dsn = make_conninfo(migrated_db, user="sari_api", password="test-only-password")
    with psycopg.connect(api_dsn, autocommit=True) as c:
        for table in ("rent_contract", "rent_stats", "conversion_rate"):
            assert c.execute(f"SELECT count(*) FROM {table}").fetchone()[0] == 0  # noqa: S608
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                c.execute(f"DELETE FROM {table}")  # noqa: S608


def test_gu_fallback_uses_dong_code_prefix_not_sgg_column(conn, tmp_path):
    conn.execute("UPDATE adm_dong SET sgg_cd5 = '11999' WHERE adm_cd10 = '1111051500'")
    conn.commit()
    load_rent(conn, _snapshot(tmp_path, _boundary_rows()))

    assert _stats(conn)[("1111051500", "le33")] == ("gu", 30, False)


def test_contracts_with_unmapped_beop_are_counted(conn, tmp_path):
    rows = [
        contract("1114010300", "20260510", 50),
        contract("1111099900", "20260510", 50),  # 매핑표에 없는 법정동
        contract("1111099900", "20260910", 50),  # 통계 기간 밖
    ]

    result = load_rent(conn, _snapshot(tmp_path, rows), min_n=1)

    assert result.unmapped == 1
    assert _stats(conn)[("1114052000", "le33")] == ("dong", 1, False)


def test_held_month_keeps_previous_stats_and_cli_exits_nonzero(
    conn, migrated_db, tmp_path, monkeypatch
):
    monkeypatch.setenv("DATABASE_URL", migrated_db)
    may = [contract("1114010300", "20260510", 50) for _ in range(10)]
    rent_main(["load", str(_snapshot(tmp_path, may))])

    later = date(2026, 11, 19)
    june = [contract("1114010300", "20260610", 60) for _ in range(3)]
    folder = _snapshot(tmp_path, may[:4] + june, collected=later)
    with pytest.raises(SystemExit) as exc:
        rent_main(["load", str(folder)])

    assert exc.value.code == 1
    # 5월은 직전 10건 그대로, 6월 3건이 더해져 서울 값 n = 13
    assert _stats(conn)[("1114052000", "le33")] == ("seoul", 13, False)


def test_jeonse_only_contracts_produce_no_stats(conn, tmp_path):
    rows = [contract("1114010300", "20260510", 0, 30000, RENT_SE="전세") for _ in range(3)]

    load_rent(conn, _snapshot(tmp_path, rows), min_n=1)

    assert conn.execute("SELECT count(*) FROM rent_contract").fetchone()[0] == 3
    assert conn.execute("SELECT count(*) FROM rent_stats").fetchone()[0] == 0


def test_blank_new_flag_rows_load_only_when_included(conn, tmp_path):
    rows = [contract("1114010300", "20260510", 50), contract("1114010300", "20260510", 60)]
    rows[1]["NEW_UPDT_YN"] = ""
    folder = _snapshot(tmp_path, rows)

    default = load_rent(conn, folder)
    included = load_rent(conn, folder, include_blank_flag=True)

    assert (default.rows, default.report.blank_flag) == (1, 1)
    assert included.rows == 2
    assert (
        conn.execute("SELECT count(*) FROM rent_contract WHERE new_renewal IS NULL").fetchone()[0]
        == 1
    )
