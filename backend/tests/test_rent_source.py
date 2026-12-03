"""전월세 원본 페이지 및 대상 계약월 검증."""

import json
from datetime import date

import pytest

from sari.data.rent import iter_month_pages
from sari.data.rent_clean import API_KEY
from sari.data.rent_source import (
    MissingContractMonthsError,
    inspect_snapshot,
    iter_complete_months,
    iter_requested_months,
    parse_api_page,
)
from sari.data.snapshot import (
    read_manifest,
    write_snapshot,
)
from tests.test_rent_clean import raw_row

SOURCE = "seoul-rent-backfill-2026-09-2026-10"


def make_page(days: list[str], total: int) -> bytes:
    body = {
        API_KEY: {
            "RESULT": {"CODE": "INFO-000"},
            "list_total_count": total,
            "row": [raw_row(CTRT_DAY=day) for day in days],
        }
    }

    return json.dumps(
        body,
        ensure_ascii=False,
    ).encode("utf-8")


def make_snapshot(
    tmp_path,
    pages: dict[str, bytes],
    row_count: int,
    source: str = SOURCE,
    collected: date = date(2026, 11, 23),
):
    return write_snapshot(
        root=tmp_path,
        source=source,
        collected=collected,
        files=pages,
        source_url="https://data.seoul.go.kr/",
        base_date=collected.isoformat(),
        row_count=row_count,
    )


@pytest.mark.parametrize("has_latest", [True, False])
def test_inspect_monthly_snapshot_requires_and_reports_all_requested_months(
    tmp_path, capsys, has_latest
):
    days = (["20261120"] if has_latest else []) + ["20261015", "20260915", "20260831"]
    folder = make_snapshot(
        tmp_path,
        {"page_000001.json": make_page(days, len(days))},
        len(days),
        source="seoul-rent-backfill-2026-09-2026-11",
        collected=date(2026, 12, 1),
    )
    path = folder / "manifest.json"
    manifest = read_manifest(folder) | {"collection_mode": "monthly_refresh"}
    path.write_text(json.dumps(manifest), encoding="utf-8")

    if not has_latest:
        with pytest.raises(MissingContractMonthsError, match="2026-11"):
            inspect_snapshot(folder)
        assert "원본 스냅샷 검증: 통과" not in capsys.readouterr().out
        return

    inspect_snapshot(folder)
    output = capsys.readouterr().out
    assert all(f"{month}: 원본 1건" in output for month in ("2026-11", "2026-10", "2026-09"))
    assert "완료된 계약월: 3" in output


def test_inspect_monthly_snapshot_rejects_source_months_that_disagree_with_collection_date(
    tmp_path, capsys
):
    days = ["20261120", "20261015", "20260915", "20260831"]
    folder = make_snapshot(
        tmp_path,
        {"page_000001.json": make_page(days, len(days))},
        len(days),
        source="seoul-rent-backfill-2026-08-2026-10",
        collected=date(2026, 12, 1),
    )
    path = folder / "manifest.json"
    manifest = read_manifest(folder) | {"collection_mode": "monthly_refresh"}
    path.write_text(json.dumps(manifest), encoding="utf-8")

    with pytest.raises(ValueError, match="월간 갱신의 계약월 범위"):
        inspect_snapshot(folder)
    assert not capsys.readouterr().out


def test_monthly_manifest_with_legacy_source_cannot_use_legacy_page_parser(tmp_path):
    days = ["20260915"]
    folder = make_snapshot(
        tmp_path, {"2026-09_1.json": make_page(days, len(days))}, len(days), source="seoul-rent"
    )
    manifest = read_manifest(folder) | {"collection_mode": "monthly_refresh"}

    with pytest.raises(ValueError, match="월간 갱신 스냅샷의 출처"):
        list(iter_month_pages(folder, manifest))


def test_request_only_old_month(tmp_path):
    """11·10·9·8월에서 요청한 9월만 반환."""

    data = make_page(
        [
            "20261120",
            "20261015",
            "20260915",
            "20260831",
        ],
        4,
    )

    folder = make_snapshot(
        tmp_path,
        {"page_000001.json": data},
        4,
        source="seoul-rent-backfill-2026-09-2026-09",
    )

    manifest = read_manifest(folder)

    result = list(
        iter_requested_months(
            folder,
            manifest,
            "2026-09",
            "2026-09",
        )
    )

    assert [month for month, _ in result] == ["2026-09"]

    # 실제 적재기의 백필 판독 경로도 동일하게 동작
    staged = list(iter_month_pages(folder, manifest))

    assert [month for month, _ in staged] == ["2026-09"]


def test_rejects_invalid_date_used_as_month_boundary(tmp_path):
    data = make_page(["2026-11-20", "2026-10-15", "2026-09-15", "202608311"], 4)
    folder = make_snapshot(tmp_path, {"page_000001.json": data}, 4)

    with pytest.raises(ValueError, match="1페이지 계약일 오류"):
        list(iter_month_pages(folder, read_manifest(folder)))


@pytest.mark.parametrize("total", [True, 1.0, 1.7, "1.7", None])
def test_api_page_rejects_non_integer_total(total):
    body = json.loads(make_page(["20261120"], 1))
    body[API_KEY]["list_total_count"] = total
    with pytest.raises(ValueError, match="전체 건수 오류"):
        parse_api_page(body, 1)


def test_api_page_accepts_decimal_integer_string():
    body = json.loads(make_page(["20261120"], 1))
    body[API_KEY]["list_total_count"] = "1"
    total, _, _ = parse_api_page(body, 1)
    assert total == 1


def test_rejects_short_pages(tmp_path):
    """API 총건수 4000, 각 페이지 1건이면 거부."""

    days = [
        "20261120",
        "20261015",
        "20260915",
        "20260831",
    ]

    pages = {
        f"page_{number:06d}.json": make_page(
            [day],
            4000,
        )
        for number, day in enumerate(days, 1)
    }

    folder = make_snapshot(
        tmp_path,
        pages,
        4,
    )

    with pytest.raises(
        ValueError,
        match="1페이지 행 수 불일치",
    ):
        list(
            iter_requested_months(
                folder,
                read_manifest(folder),
                "2026-09",
                "2026-10",
            )
        )


def test_first_page_must_be_one(tmp_path):
    folder = make_snapshot(
        tmp_path,
        {
            "page_000002.json": make_page(
                ["20261120"],
                1,
            )
        },
        1,
    )

    with pytest.raises(
        ValueError,
        match="첫 페이지는 1",
    ):
        list(
            iter_complete_months(
                folder,
                read_manifest(folder),
            )
        )


def test_rejects_missing_middle_page(tmp_path):
    pages = {
        "page_000001.json": make_page(
            ["20261120"] * 1000,
            3000,
        ),
        "page_000003.json": make_page(
            ["20260915"] * 1000,
            3000,
        ),
    }

    folder = make_snapshot(
        tmp_path,
        pages,
        2000,
    )

    with pytest.raises(
        ValueError,
        match="원본 페이지 누락",
    ):
        list(
            iter_complete_months(
                folder,
                read_manifest(folder),
            )
        )


def test_valid_partial_final_page(tmp_path):
    """총 1001건이면 1000건 + 1건이 정상."""

    pages = {
        "page_000001.json": make_page(
            ["20261120"] * 1000,
            1001,
        ),
        "page_000002.json": make_page(
            ["20261015"],
            1001,
        ),
    }

    folder = make_snapshot(
        tmp_path,
        pages,
        1001,
    )

    # 두 계약월 모두 경계가 확인되지 않아 반환 없음.
    assert (
        list(
            iter_complete_months(
                folder,
                read_manifest(folder),
            )
        )
        == []
    )


def test_rejects_changed_total(tmp_path):
    pages = {
        "page_000001.json": make_page(
            ["20261120"] * 1000,
            3000,
        ),
        "page_000002.json": make_page(
            ["20261015"] * 1000,
            2001,
        ),
    }

    folder = make_snapshot(
        tmp_path,
        pages,
        2000,
    )

    with pytest.raises(
        ValueError,
        match="전체 건수가 다르다",
    ):
        list(
            iter_complete_months(
                folder,
                read_manifest(folder),
            )
        )


def test_later_page_is_still_checked(tmp_path):
    """요청한 9월이 완성되어도 뒤 페이지를 검증."""

    pages = {
        "page_000001.json": make_page(
            ["20261120"] * 1000,
            3000,
        ),
        "page_000002.json": make_page(
            ["20260915"] * 1000,
            3000,
        ),
        "page_000003.json": make_page(
            ["20260831"],
            3000,
        ),
    }

    folder = make_snapshot(
        tmp_path,
        pages,
        2001,
        source="seoul-rent-backfill-2026-09-2026-09",
    )

    with pytest.raises(
        ValueError,
        match="3페이지 행 수 불일치",
    ):
        list(
            iter_month_pages(
                folder,
                read_manifest(folder),
            )
        )
