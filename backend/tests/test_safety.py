import csv
import hashlib
import io
import json
from dataclasses import replace

import psycopg
import pytest

from sari.data.adm_dong import LoadHeldError
from sari.data.safety import (
    BELL_SOURCE,
    CCTV_PURPOSES,
    CCTV_SOURCE,
    REFERENCE_FIELDS,
    IntegratedFacilityEvidence,
    _replace_safety_kind,
    address_scope,
    canonical_reference_value,
    clean_facilities,
    compare_safety_reference,
    deduplicate_same_kind,
    error_share,
    merge_integrated_facilities,
    normalize_key,
    parse_facility,
    parse_page,
    validate_pages,
)

CODE = "3000000"
CODES = frozenset({CODE})


def raw_page(
    page=1,
    total=2,
    count=2,
    code=CODE,
):
    return json.dumps(
        {
            "response": {
                "header": {
                    "resultCode": "0",
                },
                "body": {
                    "pageNo": page,
                    "totalCount": total,
                    "items": {
                        "item": [
                            {
                                "OPN_ATMY_GRP_CD": code,
                                "MNG_NO": str(i),
                            }
                            for i in range(count)
                        ]
                    },
                },
            },
        }
    ).encode()


def test_parse_page():
    total, rows = parse_page(raw_page(), CODE, 1)

    assert total == 2
    assert len(rows) == 2


def test_reject_wrong_district():
    with pytest.raises(ValueError, match="수집 범위"):
        parse_page(
            raw_page(code="3010000"),
            CODE,
            1,
        )


def test_reject_wrong_page():
    with pytest.raises(ValueError, match="페이지 불일치"):
        parse_page(raw_page(), CODE, 2)


def test_reject_wrong_row_count():
    with pytest.raises(ValueError, match="행 수"):
        parse_page(raw_page(count=1), CODE, 1)


def test_complete_pages():
    rows, report = validate_pages(
        {f"{CODE}_0001.json": raw_page()},
        expected_codes=CODES,
    )

    assert len(rows) == 2
    assert report["structural_complete"]


def test_missing_page():
    files = {
        f"{CODE}_0001.json": raw_page(
            total=101,
            count=100,
        )
    }

    with pytest.raises(ValueError, match="미완성"):
        validate_pages(files, expected_codes=CODES)

    _, report = validate_pages(
        files,
        expected_codes=CODES,
        require_complete=False,
    )

    assert report["missing_pages"] == {CODE: [2]}
    assert not report["structural_complete"]


def test_changed_total():
    files = {
        f"{CODE}_0001.json": raw_page(
            total=101,
            count=100,
        ),
        f"{CODE}_0002.json": raw_page(
            page=2,
            total=102,
            count=2,
        ),
    }

    with pytest.raises(ValueError, match="전체 행 수 변경"):
        validate_pages(files, expected_codes=CODES)


def test_missing_district():
    with pytest.raises(ValueError, match="미완성"):
        validate_pages(
            {f"{CODE}_0001.json": raw_page()},
            expected_codes=frozenset(
                {
                    CODE,
                    "3010000",
                }
            ),
        )


def cctv_row(**changes):
    row = {
        "OPN_ATMY_GRP_CD": "3000000",
        "MNG_INST_NM": "서울시 종로구",
        "MNG_NO": "CCTV-001",
        "INSTL_PRPS_SE_NM": "생활방범",
        "LCTN_ROAD_NM_ADDR": "서울시 종로구 테스트로 1",
        "WGS84_LOT": "126.98",
        "WGS84_LAT": "37.57",
        "CAM_CNTOM": "3",
        "DAT_CRTR_YMD": "2026-11-27",
    }

    row.update(changes)

    return row


def test_normalize_key():
    assert normalize_key(" 서울시  종로구 ") == (normalize_key("서울시종로구"))


def test_clean_cctv():
    facility, reason = parse_facility(
        cctv_row(),
        CCTV_SOURCE,
        CCTV_PURPOSES,
    )

    assert reason is None
    assert facility is not None
    assert facility.kind == "cctv"
    assert facility.camera_count == 3
    assert facility.lon == 126.98
    assert facility.lat == 37.57


@pytest.mark.parametrize("purpose", ["생활방범", "차량방범"])
def test_keep_crime_prevention_purpose(purpose):
    facility, reason = parse_facility(
        cctv_row(INSTL_PRPS_SE_NM=purpose),
        CCTV_SOURCE,
        CCTV_PURPOSES,
    )

    assert facility is not None
    assert reason is None


@pytest.mark.parametrize(
    "purpose",
    ["교통단속", "쓰레기단속", "다목적", "기타"],
)
def test_exclude_other_purpose(purpose):
    facility, reason = parse_facility(
        cctv_row(INSTL_PRPS_SE_NM=purpose),
        CCTV_SOURCE,
        CCTV_PURPOSES,
    )

    assert facility is None
    assert reason == "excluded_purpose"


@pytest.mark.parametrize("value", ["", "NaN", "inf", "999"])
def test_invalid_coordinate(value):
    facility, reason = parse_facility(
        cctv_row(WGS84_LAT=value),
        CCTV_SOURCE,
        CCTV_PURPOSES,
    )

    assert facility is None
    assert reason == "invalid_coordinate"


def test_reject_duplicate_source_id():
    with pytest.raises(ValueError, match="원천 ID 중복"):
        clean_facilities(
            [cctv_row(), cctv_row()],
            CCTV_SOURCE,
            CCTV_PURPOSES,
        )


@pytest.mark.parametrize(
    "errors, expected",
    [
        (5, 0.05),
        (6, 0.06),
    ],
)
def test_error_share_threshold(errors, expected):
    assert error_share(
        150,
        {
            "excluded_purpose": 50,
            "invalid_coordinate": errors,
        },
    ) == pytest.approx(expected)


def test_empty_error_denominator():
    assert (
        error_share(
            100,
            {"excluded_purpose": 100},
        )
        is None
    )


def fixture_facility():
    facility, reason = parse_facility(
        cctv_row(),
        CCTV_SOURCE,
        CCTV_PURPOSES,
    )

    assert reason is None
    assert facility is not None

    return facility


def test_same_kind_same_management_no(migrated_db):
    first = fixture_facility()

    second = replace(
        first,
        source_id="second",
    )

    with psycopg.connect(migrated_db) as conn:
        unique, merged = deduplicate_same_kind(
            conn,
            [(first, "11110"), (second, "11110")],
        )

    assert len(unique) == 1
    assert len(merged) == 1


def test_same_address_nearby(migrated_db):
    first = fixture_facility()

    second = replace(
        first,
        source_id="second",
        facility_no="CCTV-002",
        lat=first.lat + 0.00001,
    )

    with psycopg.connect(migrated_db) as conn:
        unique, _ = deduplicate_same_kind(
            conn,
            [(first, "11110"), (second, "11110")],
        )

    assert len(unique) == 1


def test_nearby_different_address(migrated_db):
    first = fixture_facility()

    second = replace(
        first,
        source_id="second",
        facility_no="CCTV-002",
        address="different-address",
    )

    with psycopg.connect(migrated_db) as conn:
        unique, _ = deduplicate_same_kind(
            conn,
            [(first, "11110"), (second, "11110")],
        )

    assert len(unique) == 2


def test_safety_replacement_idempotent(migrated_db):
    facility = fixture_facility()

    located = [(facility, "11110")]

    with psycopg.connect(migrated_db) as conn:
        first = _replace_safety_kind(
            conn,
            CCTV_SOURCE,
            located,
            "test-snapshot",
        )

        second = _replace_safety_kind(
            conn,
            CCTV_SOURCE,
            located,
            "test-snapshot",
        )

        row = conn.execute(
            """
            SELECT row_count, max_row_count, checksum
            FROM load_unit
            WHERE source = %s AND unit = 'cctv'
            """,
            (CCTV_SOURCE,),
        ).fetchone()

    assert first == second
    assert first[0] == 1
    assert row == (1, 1, first[1])


def test_safety_high_water_guard(migrated_db):
    facility = fixture_facility()

    located = [
        (
            replace(facility, source_id=f"test-{i}"),
            "11110",
        )
        for i in range(10)
    ]

    with psycopg.connect(migrated_db) as conn:
        original = _replace_safety_kind(
            conn,
            CCTV_SOURCE,
            located,
            "original",
        )

        with pytest.raises(LoadHeldError):
            with conn.transaction():
                _replace_safety_kind(
                    conn,
                    CCTV_SOURCE,
                    located[:1],
                    "reduced",
                )

        row = conn.execute(
            """
            SELECT row_count, checksum, snapshot
            FROM load_unit
            WHERE source = %s AND unit = 'cctv'
            """,
            (CCTV_SOURCE,),
        ).fetchone()

    assert row == (
        10,
        original[1],
        "original",
    )


def test_integrated_facility_confirmed(migrated_db):
    first = fixture_facility()

    bell = replace(
        first,
        source=BELL_SOURCE,
        source_id="bell-001",
        kind="bell",
        camera_count=None,
    )

    with psycopg.connect(migrated_db) as conn:
        kept, merged = merge_integrated_facilities(
            conn,
            [(first, "11110")],
            [(bell, "11110")],
            [
                IntegratedFacilityEvidence(
                    first.source_id,
                    bell.source_id,
                    "test registry reference",
                )
            ],
        )

    assert kept == []
    assert merged == {first.source_id: bell.source_id}


def test_integrated_facility_without_evidence(migrated_db):
    first = fixture_facility()

    bell = replace(
        first,
        source=BELL_SOURCE,
        source_id="bell-001",
        kind="bell",
        camera_count=None,
    )

    with psycopg.connect(migrated_db) as conn:
        kept, merged = merge_integrated_facilities(
            conn,
            [(first, "11110")],
            [(bell, "11110")],
            [],
        )

    assert len(kept) == 1
    assert merged == {}


def test_integrated_facility_too_far(migrated_db):
    first = fixture_facility()

    bell = replace(
        first,
        source=BELL_SOURCE,
        source_id="bell-001",
        kind="bell",
        camera_count=None,
        lat=first.lat + 0.01,
    )

    with psycopg.connect(migrated_db) as conn:
        with pytest.raises(ValueError, match="거리"):
            merge_integrated_facilities(
                conn,
                [(first, "11110")],
                [(bell, "11110")],
                [
                    IntegratedFacilityEvidence(
                        first.source_id,
                        bell.source_id,
                        "test registry reference",
                    )
                ],
            )


@pytest.mark.parametrize(
    ("first", "second", "same"),
    [
        ("2024-12", "202412", True),
        ("2019-01", "201901", True),
        ("2024-12", "202411", False),
        ("2024-01", "202401", True),
        ("2024-13", "202413", False),
        ("2024-12-01", "202412", False),
    ],
)
def test_reference_install_month(first, second, same):
    assert (
        canonical_reference_value("INSTL_YM", first)
        == canonical_reference_value("INSTL_YM", second)
    ) is same


def _reference_csv(rows):
    mapping = REFERENCE_FIELDS[CCTV_SOURCE]

    output = io.StringIO(newline="")
    writer = csv.DictWriter(
        output,
        fieldnames=list(mapping),
    )

    writer.writeheader()

    for row in rows:
        writer.writerow({header: row[field] for header, field in mapping.items()})

    return output.getvalue().encode("cp949")


def test_compare_safety_reference():
    row = {field: "" for field in REFERENCE_FIELDS[CCTV_SOURCE].values()}

    row.update(
        {
            "OPN_ATMY_GRP_CD": "3000000",
            "MNG_NO": "CCTV-001",
            "MNG_INST_NM": "서울특별시 종로구",
            "INSTL_YM": "2024-12",
            "WGS84_LAT": "37.57",
            "WGS84_LOT": "126.98",
        }
    )

    reference = _reference_csv([{**row, "INSTL_YM": "202412"}])

    sha = hashlib.sha256(reference).hexdigest()

    assert (
        compare_safety_reference(
            CCTV_SOURCE,
            [row],
            reference,
            sha,
        )
        == 1
    )

    with pytest.raises(ValueError, match="체크섬"):
        compare_safety_reference(
            CCTV_SOURCE,
            [row],
            reference,
            "0" * 64,
        )

    with pytest.raises(ValueError, match="ID 집합"):
        compare_safety_reference(
            CCTV_SOURCE,
            [{**row, "MNG_NO": "CCTV-002"}],
            reference,
            sha,
        )

    with pytest.raises(ValueError, match="내용 불일치"):
        compare_safety_reference(
            CCTV_SOURCE,
            [{**row, "INSTL_YM": "2024-11"}],
            reference,
            sha,
        )

    with pytest.raises(ValueError, match="내용 불일치"):
        compare_safety_reference(
            CCTV_SOURCE,
            [{**row, "WGS84_LAT": "37.58"}],
            reference,
            sha,
        )


@pytest.mark.parametrize(
    "address",
    [
        "길동 123",
        "천호2동 123",
        "고덕2동 123",
        "상일1동 123",
    ],
)
def test_gangdong_local_address(address):
    row = cctv_row(
        OPN_ATMY_GRP_CD="3240000",
        LCTN_ROAD_NM_ADDR="",
        LCTN_LOTNO_ADDR=address,
    )

    assert address_scope(row) == "gangdong"


def test_local_address_in_other_source():
    row = cctv_row(
        OPN_ATMY_GRP_CD="3000000",
        LCTN_ROAD_NM_ADDR="",
        LCTN_LOTNO_ADDR="길동 123",
    )

    assert address_scope(row) == "unknown"


def test_explicit_outside_address_not_overridden():
    row = cctv_row(
        OPN_ATMY_GRP_CD="3240000",
        LCTN_ROAD_NM_ADDR="경기도 하남시 테스트로 1",
        LCTN_LOTNO_ADDR="길동 123",
    )

    assert address_scope(row) == "outside"
