import json
from collections import defaultdict
from datetime import date

import psycopg
import pytest
from psycopg.conninfo import make_conninfo

import sari.data.rent as rent
import sari.data.rent_bench as rent_bench
from sari.data.adm_dong import LoadHeldError
from sari.data.rent import SOURCE, load_rent, refresh_rent_stats
from sari.data.rent import main as rent_main
from sari.data.rent_clean import parse_row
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


def _other_bands(day: str = "20260515") -> list[dict]:
    """33~60㎡·60㎡ 초과 아파트 월세 1건씩. 모든 동 × 구간의 'all' 값이 서울 대체로라도 생긴다."""
    return [
        contract("1114010300", day, 90, area="45", BLDG_USG="아파트"),
        contract("1114010300", day, 150, area="84", BLDG_USG="아파트"),
    ]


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


def _load(conn, folder, **kw):
    """픽스처는 행정동 3개다(실데이터는 427개)."""
    return load_rent(conn, folder, **({"expected_dongs": 3} | kw))


def _count(conn, table: str) -> int:
    return conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0]  # noqa: S608


# 통계 기간의 다른 계약월은 앞선 적재가 남긴 것으로 둔다(2025-09 ~ 2026-09).
# COLLECTED와 2026-11-19 수집의 통계 기간을 모두 덮는다. 달마다 전세 계약 1건이라 월세 통계에는
# 들어가지 않고, 적재와 같은 경로(_replace_month)로 rent_contract와 load_unit(행 수·체크섬)을 쓴다.
PRIOR_MONTHS = [f"2025-{m:02d}" for m in range(9, 13)] + [f"2026-{m:02d}" for m in range(1, 10)]
LOADED_UNITS = "load_unit WHERE snapshot <> 'prior'"  # 이번 테스트가 적재한 단위
CONTRACTS = "rent_contract WHERE building_name IS DISTINCT FROM 'prior'"  # 이번 테스트의 계약


@pytest.fixture
def conn(migrated_db):
    with psycopg.connect(migrated_db) as c:
        _seed_dongs(c)
        for m in PRIOR_MONTHS:
            raw = contract("1114010300", f"{m.replace('-', '')}15", 0, 30000, BLDG_NM="prior")
            rent._replace_month(c, m, [parse_row(raw)], "prior")
        c.commit()
        yield c


ALL_MASK = 15  # 주거유형 4종 전체('all')


def _stats(conn, mask=ALL_MASK):
    return {
        (r[0], r[1]): r[2:]
        for r in conn.execute(
            "SELECT adm_cd10, area_band, fallback, n, shared_beop FROM rent_stats"
            " WHERE type_mask = %s",
            (mask,),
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
    _load(conn, _snapshot(tmp_path, _boundary_rows()))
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
    _load(conn, _snapshot(tmp_path, _boundary_rows()), min_n=5)

    assert _stats(conn)[("1114052000", "le33")] == ("dong", 5, False)


def test_percentiles_match_hand_computation(conn, tmp_path):
    rows = [
        contract("1114010300", "20260510", rent, deposit)
        for rent, deposit in [(40, 500), (50, 1000), (60, 1000), (70, 2000)]
    ]
    rows.append(contract("1114010300", "20260510", 0, 30000))  # 전세는 월세 통계에서 뺀다
    _load(conn, _snapshot(tmp_path, rows + _other_bands()), min_n=4)

    got = conn.execute(
        "SELECT rent_p25, rent_p50, rent_p75, deposit_p25, deposit_p50, deposit_p75, n"
        " FROM rent_stats WHERE adm_cd10 = '1114052000' AND type_mask = 4"  # 연립다세대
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
    _load(conn, _snapshot(tmp_path, rows + _other_bands()), min_n=1)

    got = conn.execute(
        "SELECT n, rent_p50, period_start::text, period_end::text FROM rent_stats"
        " WHERE adm_cd10 = '1114052000' AND type_mask = 15 AND area_band = 'le33'"
    ).fetchone()

    assert got == (2, 55, "2025-09-01", "2026-08-31")
    assert _count(conn, CONTRACTS) == 6


def test_reload_same_snapshot_is_idempotent(conn, tmp_path):
    folder = _snapshot(tmp_path, _boundary_rows() + [contract("1111010100", "20260601", 55)])

    first = _load(conn, folder)
    units1 = conn.execute(
        f"SELECT unit, row_count, checksum FROM {LOADED_UNITS} ORDER BY unit"  # noqa: S608
    ).fetchall()
    stats1 = conn.execute("SELECT * FROM rent_stats ORDER BY 1, 2, 3").fetchall()
    second = _load(conn, folder)
    units2 = conn.execute(
        f"SELECT unit, row_count, checksum FROM {LOADED_UNITS} ORDER BY unit"  # noqa: S608
    ).fetchall()
    stats2 = conn.execute("SELECT * FROM rent_stats ORDER BY 1, 2, 3").fetchall()

    assert first.rows == second.rows == 38
    assert units1 == units2
    assert [u[:2] for u in units1] == [("2026-05", 37), ("2026-06", 1)]
    assert [s[:-1] for s in stats1] == [s[:-1] for s in stats2]  # computed_at 빼고 같다
    assert _count(conn, CONTRACTS) == 38


def test_cli_rejects_an_older_stats_period_and_rolls_back_contracts(
    conn, migrated_db, tmp_path, monkeypatch
):
    monkeypatch.setenv("DATABASE_URL", migrated_db)
    current = _snapshot(tmp_path, _boundary_rows(), collected=date(2026, 11, 19))
    rent_main(["load", str(current), "--expected-dongs", "3"])

    queries = (
        "SELECT * FROM rent_contract ORDER BY natural_key",
        "SELECT * FROM load_unit ORDER BY source, unit",
        "SELECT * FROM rent_stats ORDER BY adm_cd10, type_mask, area_band",
    )
    before = [conn.execute(query).fetchall() for query in queries]
    conn.commit()
    older = _snapshot(tmp_path, [contract("1114010300", "20261010", 60)])

    with pytest.raises(rent.RentLoadError, match="운영 통계 기간을 과거로 변경할 수 없다") as exc:
        rent_main(["load", str(older), "--expected-dongs", "3"])

    assert exc.value.code == "stale_stats_period"
    assert [conn.execute(query).fetchall() for query in queries] == before


@pytest.mark.parametrize("legacy", [False, True])
def test_older_collection_keeps_newer_contract_month_in_same_stats_period(conn, tmp_path, legacy):
    newer = date(2026, 10, 20)
    _load(conn, _snapshot(tmp_path, _boundary_rows(), collected=newer))
    if legacy:
        conn.execute(
            "UPDATE load_unit SET snapshot_collected = NULL, snapshot_sha256 = NULL"
            " WHERE unit = '2026-05'"
        )

    may_query = "SELECT * FROM rent_contract WHERE contract_month = '2026-05' ORDER BY natural_key"
    before = conn.execute(may_query).fetchall()
    # 늘 있던 5월 행 수를 그대로 유지해 급감 가드로는 오래된 자료를 막을 수 없다.
    older_rows = [dict(row, RTFE="500") for row in _boundary_rows()]
    older_rows.append(contract("1114010300", "20261010", 60))
    result = _load(conn, _snapshot(tmp_path, older_rows))

    assert result.replaced == ["2026-10"]
    assert result.stats.period_end == date(2026, 8, 31)
    assert conn.execute(may_query).fetchall() == before


def test_rollback_loader_write_does_not_leave_an_earlier_fingerprint(conn, tmp_path):
    _load(conn, _snapshot(tmp_path, _boundary_rows(), collected=date(2026, 10, 20)))
    # 이전 적재기의 UPDATE는 최신 경로와 계약 체크섬만 기록한다.
    conn.execute(
        "UPDATE load_unit SET snapshot = %s, checksum = %s WHERE source = %s AND unit = %s",
        ("raw/seoul-rent/2026-10-22", "rollback-writer", "seoul-rent", "2026-05"),
    )
    conn.commit()
    query = (
        "SELECT snapshot, snapshot_collected, snapshot_sha256 FROM load_unit"
        " WHERE source = 'seoul-rent' AND unit = '2026-05'"
    )
    current = ("raw/seoul-rent/2026-10-22", None, None)
    assert conn.execute(query).fetchone() == current

    delayed = _snapshot(tmp_path, _boundary_rows(), collected=date(2026, 10, 21))
    assert "2026-05" not in _load(conn, delayed).replaced
    assert conn.execute(query).fetchone() == current


def test_rollback_replacing_the_same_day_rows_clears_the_old_fingerprint(conn, tmp_path):
    month = "2026-05"
    original = _snapshot(tmp_path, _boundary_rows())
    _load(conn, original)
    unit = "SELECT checksum, snapshot_sha256 FROM load_unit WHERE unit = %s"
    checksum, digest = conn.execute(unit, (month,)).fetchone()
    assert digest

    conn.execute(
        f"CREATE TEMP TABLE rollback_rows ON COMMIT DROP AS SELECT {rent._COLUMNS}"  # noqa: S608
        " FROM rent_contract WHERE contract_month = %s",
        (month,),
    )
    # 이전 적재기와 같은 DELETE·재삽입으로 natural_key에 없는 준공연도를 바꾼다.
    conn.execute("UPDATE rollback_rows SET build_year = 1981")
    conn.execute("DELETE FROM rent_contract WHERE contract_month = %s", (month,))
    conn.execute(
        f"INSERT INTO rent_contract ({rent._COLUMNS}) SELECT * FROM rollback_rows"  # noqa: S608
    )
    conn.commit()

    assert conn.execute(unit, (month,)).fetchone() == (checksum, None)
    assert month not in _load(conn, original).replaced
    result = conn.execute(
        "SELECT DISTINCT build_year FROM rent_contract WHERE contract_month = %s", (month,)
    ).fetchall()
    assert result == [(1981,)]


def test_same_day_changed_contract_month_rolls_back_other_months(conn, tmp_path):
    rows = _boundary_rows()
    _load(conn, _snapshot(tmp_path / "first", rows))
    query = "SELECT * FROM load_unit ORDER BY source, unit"
    before = conn.execute(query).fetchall()
    corrected = [dict(row, RTFE="500") for row in rows]
    corrected.append(contract("1114010300", "20260410", 60))

    with pytest.raises(rent.RentLoadError, match="같은 수집일") as exc:
        _load(conn, _snapshot(tmp_path / "changed", corrected))

    assert exc.value.code == "snapshot_conflict"
    assert conn.execute(query).fetchall() == before


def test_same_day_separate_month_snapshot_can_publish_the_same_period(conn, tmp_path):
    _load(conn, _snapshot(tmp_path / "first", _boundary_rows()))
    second = _snapshot(tmp_path / "second", [contract("1114010300", "20261010", 60)])

    result = _load(conn, second)

    assert result.replaced == ["2026-10"]
    assert result.stats.period_end == date(2026, 8, 31)


def test_month_that_drops_by_more_than_half_is_held_and_raises_after_commit(conn, tmp_path):
    may = [contract("1114010300", "20260510", 50) for _ in range(10)] + _other_bands()
    _load(conn, _snapshot(tmp_path, may))

    june = [contract("1114010300", "20260610", 60) for _ in range(3)]
    with pytest.raises(LoadHeldError) as exc:
        _load(conn, _snapshot(tmp_path, may[:4] + june, collected=date(2026, 11, 19)))

    assert exc.value.result.held == ["2026-05"]
    assert exc.value.result.replaced == ["2026-06"]
    query = f"SELECT contract_month, count(*) FROM {CONTRACTS} GROUP BY 1"  # noqa: S608
    months = dict(conn.execute(query).fetchall())
    assert months == {"2026-05": 12, "2026-06": 3}  # 6월은 커밋됐고 5월은 직전 그대로다


def test_repeated_small_drops_cannot_ratchet_below_high_water_mark(conn, tmp_path):
    def may(n_le33: int) -> list[dict]:
        return [contract("1114010300", "20260510", 50) for _ in range(n_le33)] + _other_bands()

    _load(conn, _snapshot(tmp_path / "1", may(8)))  # 10건
    _load(conn, _snapshot(tmp_path / "2", may(4), collected=date(2026, 10, 20)))  # 6건
    # 4건은 직전 6건 기준이면 통과하지만 최고 10건의 절반 미만이라 막는다.
    with pytest.raises(LoadHeldError):
        _load(conn, _snapshot(tmp_path / "3", may(2), collected=date(2026, 10, 21)))

    got = conn.execute(
        "SELECT row_count, max_row_count FROM load_unit WHERE source = %s AND unit = '2026-05'",
        (SOURCE,),
    ).fetchone()
    assert got == (6, 10)


@pytest.mark.parametrize(
    ("sizes", "totals"),
    [
        pytest.param([3], [4], id="missing-page"),
        pytest.param([2, 1], [3, 4], id="total-changed-between-pages"),
        pytest.param([3], [None], id="no-total"),
    ],
)
def test_rows_must_match_api_total_per_month(conn, tmp_path, sizes, totals):
    rows = [contract("1114010300", "20260510", 50), *_other_bands()]
    files, start = {}, 0
    for page, (size, total) in enumerate(zip(sizes, totals, strict=True), 1):
        payload: dict = {"RESULT": {"CODE": "INFO-000"}, "row": rows[start : start + size]}
        if total is not None:
            payload["list_total_count"] = total
        body = {"tbLnOpendataRentV": payload}
        files[f"2026-05_{page:04d}.json"] = json.dumps(body, ensure_ascii=False).encode()
        start += size
    folder = write_snapshot(
        tmp_path,
        SOURCE,
        COLLECTED,
        files,
        source_url="https://example.com",
        base_date="2026-10-19",
        row_count=len(rows),
    )

    with pytest.raises(ValueError, match="list_total_count") as exc:
        _load(conn, folder)

    assert exc.value.code == "total_mismatch"
    assert _count(conn, LOADED_UNITS) == 0


def test_month_that_cleans_to_zero_rows_is_rejected(conn, tmp_path):
    # 6월은 갱신 계약뿐이라 정제 후 0행, 7월은 빈 페이지다. 첫 적재라 급감 가드도 기준이 없다.
    renewals = [contract("1114010300", "20260610", 50, NEW_UPDT_YN="갱신")]
    folder = _snapshot(tmp_path, _other_bands() + renewals, months=["2026-07"])

    with pytest.raises(ValueError, match="0행") as exc:
        _load(conn, folder)

    assert exc.value.code == "empty_month"
    assert "2026-06" in str(exc.value) and "2026-07" in str(exc.value)
    assert _count(conn, LOADED_UNITS) == 0


def test_rows_outside_file_month_are_dropped(conn, tmp_path):
    folder = _snapshot(tmp_path, [contract("1114010300", "20260510", 50), *_other_bands()])
    page = folder / "2026-05_0001.json"
    body = json.loads(page.read_text(encoding="utf-8"))
    payload = body["tbLnOpendataRentV"]
    payload["row"].append(contract("1114010300", "20260610", 50))
    payload["list_total_count"] = len(payload["row"])
    folder = write_snapshot(
        tmp_path / "b",
        SOURCE,
        COLLECTED,
        {page.name: json.dumps(body, ensure_ascii=False).encode()},
        source_url="https://example.com",
        base_date="2026-10-19",
        row_count=4,
    )

    result = _load(conn, folder)

    assert result.rows == 3
    assert result.report.out_of_period == 1


def test_rejects_manifest_row_count_mismatch_and_error_pages(conn, tmp_path):
    good = {
        "tbLnOpendataRentV": {
            "list_total_count": 1,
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
            _load(conn, folder)
    assert _count(conn, CONTRACTS) == 0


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
        _load(conn, folder)


def test_refresh_stats_alone_reports_fallback_counts(conn, tmp_path):
    _load(conn, _snapshot(tmp_path, _boundary_rows()))

    with conn.transaction():
        result = refresh_rent_stats(conn, COLLECTED, expected_dongs=3)

    assert result.levels["dong"] >= 1
    assert sum(result.levels.values()) == _count(conn, "rent_stats")


def test_api_role_reads_rent_tables_but_cannot_write(migrated_db):
    with psycopg.connect(migrated_db) as c:
        ensure_login_role(c, "sari_api", "sari_read", "test-only-password")
        c.commit()
    api_dsn = make_conninfo(migrated_db, user="sari_api", password="test-only-password")
    with psycopg.connect(api_dsn, autocommit=True) as c:
        for table in ("rent_contract", "rent_stats", "conversion_rate"):
            assert _count(c, table) == 0
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                c.execute(f"DELETE FROM {table}")  # noqa: S608


def test_gu_fallback_uses_dong_code_prefix_not_sgg_column(conn, tmp_path):
    conn.execute("UPDATE adm_dong SET sgg_cd5 = '11999' WHERE adm_cd10 = '1111051500'")
    conn.commit()
    _load(conn, _snapshot(tmp_path, _boundary_rows()))

    assert _stats(conn)[("1111051500", "le33")] == ("gu", 30, False)


def test_unmapped_beop_contracts_are_counted_below_threshold(conn, tmp_path):
    rows = [
        contract("1114010300", "20260510", 50),
        *_other_bands(),
        contract("1111099900", "20260510", 50),  # 매핑표에 없는 법정동
        contract("1111099900", "20260910", 50),  # 통계 기간 밖
    ]

    result = _load(conn, _snapshot(tmp_path, rows), min_n=1, max_unmapped_share=0.5)

    assert result.unmapped == 1  # 기간 안 월세 4건 중 1건(25%)
    assert _stats(conn)[("1114052000", "le33")] == ("dong", 1, False)


def test_unmapped_share_over_threshold_rolls_back(conn, tmp_path):
    rows = [contract("1114010300", "20260510", 50), *_other_bands()]
    rows.append(contract("1111099900", "20260510", 50))  # 25% > 기본 상한 1%

    with pytest.raises(ValueError, match="매핑") as exc:
        _load(conn, _snapshot(tmp_path, rows))

    assert exc.value.code == "unmapped_share"
    for table in (CONTRACTS, "rent_stats", LOADED_UNITS):
        assert _count(conn, table) == 0


def test_missing_dong_band_stats_roll_back_the_load(conn, tmp_path):
    only_le33 = [contract("1114010300", "20260510", 50)]  # 다른 구간의 'all' 값이 없다

    with pytest.raises(ValueError, match="rent_stats") as exc:
        _load(conn, _snapshot(tmp_path / "a", only_le33))
    assert exc.value.code == "stats_coverage"
    for table in (CONTRACTS, "rent_stats", LOADED_UNITS):
        assert _count(conn, table) == 0

    # 기본값은 실데이터 427개 행정동을 기대한다. 픽스처의 3개로는 통과하지 않는다.
    with pytest.raises(ValueError, match="rent_stats") as exc:
        load_rent(conn, _snapshot(tmp_path / "b", _boundary_rows()))
    assert exc.value.code == "stats_coverage"


def test_held_month_keeps_previous_stats_and_cli_fails_loudly(
    conn, migrated_db, tmp_path, monkeypatch
):
    monkeypatch.setenv("DATABASE_URL", migrated_db)
    may = [contract("1114010300", "20260510", 50) for _ in range(10)] + _other_bands()
    rent_main(["load", str(_snapshot(tmp_path, may)), "--expected-dongs", "3"])

    later = date(2026, 11, 19)
    june = [contract("1114010300", "20260610", 60) for _ in range(3)]
    folder = _snapshot(tmp_path, may[:4] + june, collected=later)
    # CLI는 잡지 않고 넘기므로 `python -m sari.data.rent`의 종료 코드는 1이다.
    with pytest.raises(LoadHeldError):
        rent_main(["load", str(folder), "--expected-dongs", "3"])

    # 5월은 직전 10건 그대로, 6월 3건이 더해져 서울 값 n = 13
    assert _stats(conn)[("1114052000", "le33")] == ("seoul", 13, False)


def _with_invalid(n_good: int, n_bad: int) -> list[dict]:
    """le33 정상 n_good건 + 다른 구간 2건 + 형식 오류(주거유형 '상가') n_bad건."""
    good = [contract("1114010300", "20260510", 50) for _ in range(n_good)]
    bad = [contract("1114010300", "20260510", 50, BLDG_USG="상가") for _ in range(n_bad)]
    return good + _other_bands() + bad


def test_snapshot_over_invalid_share_is_rejected_without_partial_load(conn, tmp_path):
    folder = _snapshot(tmp_path, _with_invalid(16, 2))  # 2/20 = 10% > 기본 상한 1%

    with pytest.raises(ValueError, match="형식 오류 비율") as exc:
        _load(conn, folder)

    assert exc.value.code == "invalid_share"
    assert (exc.value.report.invalid, exc.value.report.total) == (2, 20)
    for table in (CONTRACTS, "rent_stats", LOADED_UNITS):
        assert _count(conn, table) == 0


def test_invalid_share_at_threshold_loads(conn, tmp_path):
    result = _load(conn, _snapshot(tmp_path, _with_invalid(97, 1)))  # 1/100 = 정확히 1%

    assert (result.report.invalid, result.rows) == (1, 99)


def test_invalid_share_threshold_is_configurable(conn, tmp_path):
    result = _load(conn, _snapshot(tmp_path, _with_invalid(16, 2)), max_invalid_share=0.2)

    assert (result.report.invalid, result.rows) == (2, 18)


def test_renamed_api_field_fails_instead_of_loading_zero_rows(conn, tmp_path):
    rows = [contract("1114010300", "20260510", 50) for _ in range(3)]
    for r in rows:
        r["NEW_UPDT_SE"] = r.pop("NEW_UPDT_YN")  # 필드 이름이 바뀐 응답

    with pytest.raises(ValueError, match="형식 오류 비율") as exc:
        _load(conn, _snapshot(tmp_path, rows))

    assert exc.value.code == "invalid_share"
    assert _count(conn, CONTRACTS) == 0


def test_jeonse_rows_are_left_out_of_rent_stats(conn, tmp_path):
    jeonse = [contract("1114010300", "20260510", 0, 30000, RENT_SE="전세") for _ in range(3)]
    wolse = [contract("1114010300", "20260510", 50, BLDG_USG="아파트"), *_other_bands()]

    _load(conn, _snapshot(tmp_path, jeonse + wolse), min_n=1)

    assert _count(conn, CONTRACTS) == 6
    # 연립다세대는 전세뿐이라 통계가 없고, 'all' le33은 아파트 월세 1건만 센다.
    assert _stats(conn, 4) == {}
    assert _stats(conn)[("1114052000", "le33")] == ("dong", 1, False)


def test_blank_new_flag_rows_load_only_when_included(conn, tmp_path):
    rows = [contract("1114010300", "20260510", 50), contract("1114010300", "20260510", 60)]
    rows[1]["NEW_UPDT_YN"] = ""
    folder = _snapshot(tmp_path, rows + _other_bands())

    default = _load(conn, folder)
    included = _load(conn, folder, include_blank_flag=True)

    assert (default.rows, default.report.blank_flag) == (3, 1)
    assert included.rows == 4
    assert _count(conn, "rent_contract WHERE new_renewal IS NULL") == 1


def _subset_stats(conn, mask: int, band: str = "le33"):
    return conn.execute(
        "SELECT rent_p25, rent_p50, rent_p75, n FROM rent_stats"
        " WHERE adm_cd10 = '1114052000' AND type_mask = %s AND area_band = %s",
        (mask, band),
    ).fetchone()


def test_stats_cover_every_type_subset_by_bitmask(conn, tmp_path):
    rows = [
        contract("1114010300", "20260510", 40, BLDG_USG="오피스텔"),
        contract("1114010300", "20260510", 60, BLDG_USG="오피스텔"),
        contract("1114010300", "20260510", 50),  # 연립다세대
        contract("1114010300", "20260510", 70),  # 연립다세대
        *_other_bands(),  # 아파트 33~60㎡·60㎡ 초과
    ]
    _load(conn, _snapshot(tmp_path, rows), min_n=1)

    office_or_row = rent.type_mask(["오피스텔", "연립다세대"])
    assert (office_or_row, rent.ALL_TYPES) == (6, 15)
    # 부분집합 값은 유형별 값을 합친 것이 아니라 합집합 계약의 분위수다(손 계산).
    assert [float(v) for v in _subset_stats(conn, office_or_row)] == [47.5, 55, 62.5, 4]
    assert [float(v) for v in _subset_stats(conn, rent.TYPE_BITS["오피스텔"])] == [45, 50, 55, 2]
    # le33에 아파트 계약이 없으니 아파트를 더한 부분집합(7)도 같은 값이다.
    assert _subset_stats(conn, office_or_row | rent.TYPE_BITS["아파트"]) == _subset_stats(conn, 6)
    # le33 값은 오피스텔·연립다세대 중 하나라도 포함하는 부분집합 12개에만 있다.
    masks = {
        r[0] for r in conn.execute("SELECT type_mask FROM rent_stats WHERE area_band = 'le33'")
    }
    assert masks == {m for m in range(1, 16) if m & office_or_row}


def test_type_mask_rejects_empty_or_unknown_types():
    assert rent.type_mask(rent.TYPE_BITS) == rent.ALL_TYPES
    with pytest.raises(ValueError, match="하나 이상"):
        rent.type_mask([])
    with pytest.raises(ValueError, match="상가"):
        rent.type_mask(["상가"])


# S4가 요청마다 계산할 예산 안 거래 비율의 쿼리 모양. 이 모양이면 커버링 부분 인덱스만 읽는다.
BUDGET_QUERY = """
SELECT m.adm_cd10,
       count(*) FILTER (WHERE c.deposit_man <= %(deposit)s AND c.rent_man <= %(rent)s), count(*)
FROM rent_contract c JOIN adm_beop_map m USING (beop_cd10)
WHERE c.rent_kind = 'wolse' AND c.area_band = %(band)s AND c.housing_type = ANY(%(types)s)
  AND c.contract_date BETWEEN %(start)s AND %(end)s
GROUP BY m.adm_cd10
"""


def test_budget_query_reads_only_the_covering_partial_index(conn, tmp_path):
    _load(conn, _snapshot(tmp_path, _boundary_rows()))
    # 픽스처가 작아 순차 스캔이 싸다. 끄고도 인덱스만으로 답할 수 있는지(덮는지)를 본다.
    conn.execute("SET enable_seqscan = off")
    conn.execute("SET enable_bitmapscan = off")
    params = {
        "deposit": 1000,
        "rent": 60,
        "band": "le33",
        "types": ["오피스텔", "연립다세대"],
        "start": date(2025, 9, 1),
        "end": date(2026, 8, 31),
    }

    plan = "\n".join(r[0] for r in conn.execute("EXPLAIN " + BUDGET_QUERY, params).fetchall())

    assert "Index Only Scan using rent_contract_wolse_budget_idx" in plan
    # (beop_cd10, contract_date) 인덱스는 쓰는 쿼리가 없어 지웠다.
    assert conn.execute("SELECT to_regclass('rent_contract_beop_date_idx')").fetchone()[0] is None


def test_loader_streams_one_contract_month_at_a_time(conn, tmp_path, monkeypatch):
    rows = [
        *[contract("1114010300", "20260510", 50) for _ in range(2)],
        *_other_bands(),
        contract("1114010300", "20260610", 50),
        contract("1114010300", "20260710", 50),
    ]
    folder = _snapshot(tmp_path, rows)
    real = rent.iter_month_pages
    seen = []

    def counting(*args, **kwargs):
        # 다음 달 페이지를 읽기 직전에 이미 적재된 행 수를 센다(같은 트랜잭션이라 보인다).
        for month, raws in real(*args, **kwargs):
            seen.append((month, _count(conn, CONTRACTS)))
            yield month, raws

    monkeypatch.setattr(rent, "iter_month_pages", counting)
    _load(conn, folder)

    assert seen == [("2026-05", 0), ("2026-06", 4), ("2026-07", 5)]


def test_stats_window_with_unloaded_months_rolls_back(conn, tmp_path):
    # 12개월 중 6~8월 3개월만 적재했다. 서울 대체값으로 커버리지는 채워지지만 12개월 통계가 아니다.
    conn.execute("DELETE FROM load_unit")
    conn.execute("DELETE FROM rent_contract")
    conn.commit()
    rows = [contract("1114010300", f"2026{m:02d}10", 50) for m in (6, 7, 8)]

    with pytest.raises(ValueError, match="적재하지 않은 계약월") as exc:
        _load(conn, _snapshot(tmp_path, rows + _other_bands("20260610")))

    assert exc.value.code == "missing_months"
    assert "2025-09" in str(exc.value) and "2026-05" in str(exc.value)
    assert "2026-06" not in str(exc.value)
    for table in ("rent_contract", "rent_stats", "load_unit"):
        assert _count(conn, table) == 0


def test_rent_bench_runs_on_small_synthetic_data(empty_db, capsys):
    rent_bench.run(empty_db, rows=3000, repeats=1)

    out = capsys.readouterr().out
    assert "refresh_rent_stats s:" in out and "budget query ms" in out


def test_loaded_month_with_zero_rows_counts_as_missing(conn, tmp_path):
    conn.execute("DELETE FROM rent_contract WHERE contract_month = '2025-09'")
    conn.execute("UPDATE load_unit SET row_count = 0 WHERE unit = '2025-09'")
    conn.commit()

    with pytest.raises(ValueError, match="2025-09") as exc:
        _load(conn, _snapshot(tmp_path, _boundary_rows()))

    assert exc.value.code == "missing_months"
