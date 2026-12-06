"""전월세 원본 백필 → 실제 PostgreSQL 계약 적재 통합 테스트."""

import json
import shutil
from datetime import date
from io import BytesIO

import psycopg
import pytest

from sari.data import rent, rent_backfill, rent_collect
from sari.data.buildings import load_lot_kinds
from sari.data.rent import RentLoadError, iter_month_pages, stage_rent_contracts
from sari.data.rent_clean import API_KEY, natural_key
from sari.data.snapshot import read_manifest, write_snapshot
from tests.test_rent_clean import raw_row

SOURCE = "seoul-rent-backfill-2026-09-2026-10"
COLLECTED = date(2026, 11, 23)


def api_page(rows):
    body = {
        API_KEY: {
            "RESULT": {"CODE": "INFO-000"},
            "list_total_count": len(rows),
            "row": rows,
        }
    }
    return json.dumps(body, ensure_ascii=False).encode("utf-8")


def make_snapshot(tmp_path, *, include_older=True):
    """원본 일관성 표기가 없는 기존 백필 스냅샷."""
    days = ["20261120", "20261015", "20260915"]
    if include_older:
        days.append("20260831")
    rows = [raw_row(CTRT_DAY=day) for day in days]

    return write_snapshot(
        root=tmp_path,
        source=SOURCE,
        collected=COLLECTED,
        files={"page_000001.json": api_page(rows)},
        source_url="https://data.seoul.go.kr/",
        base_date=COLLECTED.isoformat(),
        row_count=len(rows),
    )


def test_backfill_fixture_has_valid_page_and_month_boundaries(tmp_path):
    """테스트용 스냅샷도 실제 API 페이지 검증을 통과해야 한다."""
    folder = make_snapshot(tmp_path)
    manifest = read_manifest(folder)

    months = list(iter_month_pages(folder, manifest))

    assert [(month, len(rows)) for month, rows in months] == [
        ("2026-10", 1),
        ("2026-09", 1),
    ]


def test_real_db_load_and_reload_is_idempotent(migrated_db, tmp_path, monkeypatch, capsys):
    folder = make_snapshot(tmp_path)

    with psycopg.connect(migrated_db) as conn:
        first = stage_rent_contracts(conn, folder)

        assert first.rows == 2
        assert first.replaced == ["2026-10", "2026-09"]
        assert first.source_consistency is None

        actual = dict(
            conn.execute(
                "SELECT contract_month, count(*) FROM rent_contract GROUP BY contract_month"
            ).fetchall()
        )
        assert actual == {
            "2026-09": 1,
            "2026-10": 1,
        }

        units = dict(
            conn.execute(
                "SELECT unit, row_count FROM load_unit WHERE source = 'seoul-rent'"
            ).fetchall()
        )
        assert units == actual

        # 운영 CLI에서 같은 기존 스냅샷을 다시 적재한다.
        monkeypatch.setenv("DATABASE_URL", migrated_db)
        rent.main(["stage-contracts", str(folder)])
        assert "source_consistency): 미기록" in capsys.readouterr().out

        count = conn.execute("SELECT count(*) FROM rent_contract").fetchone()[0]

        assert count == 2

        # 계약만 적재하는 명령이 통계를 자동으로 만들지 않는지
        stats = conn.execute("SELECT count(*) FROM rent_stats").fetchone()[0]

        assert stats == 0


def test_stage_cli_refuses_empty_monthly_snapshot_without_changing_db(
    migrated_db, tmp_path, monkeypatch, capsys
):
    full = make_snapshot(tmp_path)
    empty = write_snapshot(
        root=tmp_path,
        source=rent.SOURCE,
        collected=COLLECTED,
        files={},
        source_url="https://data.seoul.go.kr/",
        base_date=COLLECTED.isoformat(),
        row_count=0,
    )
    queries = (
        "SELECT * FROM rent_contract ORDER BY natural_key",
        "SELECT * FROM load_unit ORDER BY source, unit",
    )
    with psycopg.connect(migrated_db) as conn:
        stage_rent_contracts(conn, full)
        before = [conn.execute(query).fetchall() for query in queries]

    monkeypatch.setenv("DATABASE_URL", migrated_db)
    with pytest.raises(RentLoadError, match="계약월 원본 파일이 없는"):
        rent.main(["stage-contracts", str(empty)])
    assert "적재 완료" not in capsys.readouterr().out
    with psycopg.connect(migrated_db) as conn:
        assert [conn.execute(query).fetchall() for query in queries] == before


@pytest.mark.parametrize("bad_total", [True, 1.9])
def test_stage_refuses_non_integer_monthly_total_and_preserves_db(migrated_db, tmp_path, bad_total):
    rows = [raw_row(CTRT_DAY="20260915"), raw_row(CTRT_DAY="20260916")]
    good_page = api_page(rows)
    bad_page = json.loads(api_page(rows[:1]))
    bad_page[API_KEY]["list_total_count"] = bad_total

    def snapshot(collected, page, rows):
        return write_snapshot(
            root=tmp_path,
            source=rent.SOURCE,
            collected=collected,
            files={"2026-09_0001.json": page},
            source_url="https://data.seoul.go.kr/",
            base_date=collected.isoformat(),
            row_count=rows,
        )

    good = snapshot(COLLECTED, good_page, 2)
    bad = snapshot(date(2026, 11, 24), json.dumps(bad_page).encode("utf-8"), 1)
    with psycopg.connect(migrated_db) as conn:
        assert stage_rent_contracts(conn, good).rows == 2
        contracts = "SELECT * FROM rent_contract ORDER BY natural_key"
        units = "SELECT * FROM load_unit ORDER BY source, unit"
        expected_contracts = conn.execute(contracts).fetchall()
        expected_units = conn.execute(units).fetchall()

        with pytest.raises(RentLoadError, match="list_total_count 형식 오류"):
            stage_rent_contracts(conn, bad)

        assert conn.execute(contracts).fetchall() == expected_contracts
        assert conn.execute(units).fetchall() == expected_units


def test_incomplete_month_rolls_back(migrated_db, tmp_path):
    folder = make_snapshot(
        tmp_path,
        include_older=False,
    )

    with psycopg.connect(migrated_db) as conn:
        with pytest.raises(RentLoadError, match="계약월 누락"):
            stage_rent_contracts(conn, folder)

        count = conn.execute("SELECT count(*) FROM rent_contract").fetchone()[0]

        assert count == 0


def test_older_backfill_preserves_newer_month_and_can_supply_missing_month(migrated_db, tmp_path):
    backfill = make_snapshot(tmp_path)
    collected = date(2026, 11, 24)
    current = write_snapshot(
        tmp_path,
        rent.SOURCE,
        collected,
        {"2026-10_0001.json": api_page([raw_row(CTRT_DAY="20261016")])},
        source_url="https://data.seoul.go.kr/",
        base_date=collected.isoformat(),
        row_count=1,
    )
    with psycopg.connect(migrated_db) as conn:
        assert stage_rent_contracts(conn, current).replaced == ["2026-10"]
        assert stage_rent_contracts(conn, backfill).replaced == ["2026-09"]
        assert stage_rent_contracts(conn, backfill).replaced == ["2026-09"]
        actual = conn.execute(
            "SELECT contract_month, contract_date FROM rent_contract ORDER BY contract_month"
        ).fetchall()
        assert actual == [("2026-09", date(2026, 9, 15)), ("2026-10", date(2026, 10, 16))]


@pytest.mark.parametrize(
    "relative",
    [
        f"renamed/{SOURCE}/{COLLECTED}",
        f"raw/seoul-rent/{COLLECTED}",
        f"raw/{SOURCE}/2026-11-22",
    ],
)
@pytest.mark.parametrize("load", [stage_rent_contracts, rent.load_rent])
def test_renamed_snapshot_preserves_staged_contracts_and_units(
    migrated_db, tmp_path, relative, load
):
    folder = make_snapshot(tmp_path)
    renamed = shutil.copytree(folder, tmp_path / relative)

    with psycopg.connect(migrated_db) as conn:
        stage_rent_contracts(conn, folder)
        contracts = "SELECT * FROM rent_contract ORDER BY natural_key"
        units = "SELECT * FROM load_unit ORDER BY source, unit"
        before_contracts = conn.execute(contracts).fetchall()
        before_units = conn.execute(units).fetchall()

        with pytest.raises(RentLoadError) as caught:
            load(conn, renamed)

        assert caught.value.code == "snapshot_path"
        assert conn.execute(contracts).fetchall() == before_contracts
        assert conn.execute(units).fetchall() == before_units


def test_corrupted_snapshot_rolls_back(migrated_db, tmp_path):
    folder = make_snapshot(tmp_path)

    # manifest 작성 이후 원본 변경
    (folder / "page_000001.json").write_bytes(b"corrupted")
    with psycopg.connect(migrated_db) as conn:
        with pytest.raises(ValueError, match="sha256"):
            stage_rent_contracts(conn, folder)

        count = conn.execute("SELECT count(*) FROM rent_contract").fetchone()[0]

        assert count == 0


def test_staged_backfill_snapshot_can_be_read_by_building_loader(
    migrated_db,
    tmp_path,
    monkeypatch,
    capsys,
):
    """HTTP 응답부터 백필 확정·계약 적재·건물 지번구분 판독까지 연결한다."""
    september = raw_row(CTRT_DAY="20260915", LOTNO_SE="2", LOTNO_SE_NM="산")
    october = raw_row(CTRT_DAY="20261015")
    page = api_page(
        [raw_row(CTRT_DAY="20261120"), october, september, raw_row(CTRT_DAY="20260831")]
    )

    class Response(BytesIO):
        headers = {"Content-Type": "application/json"}

    class CollectionDate(date):
        @classmethod
        def today(cls):
            return COLLECTED

    requests = []

    def open_page(url, *, timeout):
        requests.append(url)
        return Response(page)

    monkeypatch.setenv("SEOUL_OPEN_API_KEY", "test-key")
    monkeypatch.setenv("SARI_ALLOW_INSECURE_SEOUL_API", "1")
    monkeypatch.setattr(rent_collect._get_opener(), "open", open_page)
    monkeypatch.setattr(rent_backfill, "date", CollectionDate)
    rent_backfill.collect("2026-09", "2026-10", 1, tmp_path)
    assert len(requests) == 2 and requests[0] == requests[1]
    folder = tmp_path / "raw" / SOURCE / COLLECTED.isoformat()

    with psycopg.connect(migrated_db) as conn:
        result = stage_rent_contracts(conn, folder)
        assert result.source_consistency == "two_pass_checked_not_atomic"
        assert result.replaced == ["2026-10", "2026-09"]
        assert result.rows == 2

        # 계약월 적재 기록에 신규 백필 경로가 저장되어야 한다.
        snapshots = conn.execute(
            "SELECT DISTINCT snapshot FROM load_unit WHERE source = %s AND unit = ANY(%s)",
            ("seoul-rent", ["2026-09", "2026-10"]),
        ).fetchall()

        expected_path = folder.relative_to(tmp_path).as_posix()

        assert snapshots == [(expected_path,)]

        # 건물 적재기에서 동일한 경로를 다시 읽는다.
        kinds = load_lot_kinds(
            conn,
            tmp_path,
            {"2026-09", "2026-10"},
        )

    assert kinds == {natural_key(september): "2", natural_key(october): "1"}

    monkeypatch.setenv("DATABASE_URL", migrated_db)
    rent.main(["stage-contracts", str(folder)])
    assert "source_consistency): two_pass_checked_not_atomic" in capsys.readouterr().out
