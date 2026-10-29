"""S6a 테스트 공용 합성 데이터.

apt_row는 서울시 공동주택 아파트 정보(OA-15818, 서비스 OpenAptInfo) 한 행 모양이다. 필드 48개와
값의 모양은 2026-10-19 샘플 API(/sample/json/OpenAptInfo/1/5/) 응답 2번째 행을 그대로 옮겼다.

작은 세계: 가로로 붙은 0.02도 정사각형 행정동 3개(위도 37.57~37.59). 법정동 청운동은 가동·나동이
함께 쓰고(공유 법정동), 신교동은 나동, 소공동은 다동에만 있다. 월세 계약은 S1b 적재기(load_rent)로
넣으므로 load_unit에 원본 스냅샷 경로가 남는다(S6a가 지번구분을 거기서 읽는다).
"""

import itertools
import json
from collections import defaultdict
from datetime import date
from pathlib import Path

from sari.data.snapshot import write_snapshot
from tests.test_rent_clean import raw_row

APT_SOURCE = "seoul-apt"
RENT_SOURCE = "seoul-rent"
COLLECTED = date(2026, 10, 19)  # 통계 기간 2025-09-01 ~ 2026-08-31(최근 2개월 제외)
STATS_MONTHS = [f"2025-{m:02d}" for m in range(9, 13)] + [f"2026-{m:02d}" for m in range(1, 9)]

GA, NA, DA = "1111051500", "1111052000", "1114052000"
DONGS = [  # (adm_cd10, adm_cd8, 구, 동, 왼쪽 경도)
    (GA, "11010515", "종로구", "가동", 126.97),
    (NA, "11010520", "종로구", "나동", 126.99),
    (DA, "11020520", "중구", "다동", 127.01),
]
LAT0, SIZE = 37.57, 0.02
CHEONGUN, SINGYO, SOGONG = "1111010100", "1111010200", "1114010300"
BEOP_MAP = [
    (GA, CHEONGUN, "청운동"),
    (NA, CHEONGUN, "청운동"),
    (NA, SINGYO, "신교동"),
    (DA, SOGONG, "소공동"),
]
APT, OFF, ROW, DET = "아파트", "오피스텔", "연립다세대", "단독다가구"

# 건물 키(PNU 19자리 + 유형)
A1 = "1111010100100120003-apt"  # 청운동(공유) 12-3, 단지 좌표가 나동 안
A2 = "1111010200108570000-apt"  # 신교동 857, DADDR이 "…857번지"
A3 = "1114010300101000000-apt"  # 소공동 100, OA-15818에 없음
A4 = "1114010300102000001-apt"  # 소공동 200-1, 분양·임대 단지 둘(약 21m)
A5 = "1114010300103000000-apt"  # 소공동 300, 단지 좌표가 가동 안(법정동 밖)
A6 = "1114010300105000000-apt"  # 소공동 500, 같은 지번 두 단지가 1km 넘게 떨어짐
O1 = "1111010100100120003-off"  # A1과 같은 지번의 오피스텔
R1 = "1111010200100450000-row"  # 신교동 45, 이름이 지번뿐
R2 = "1111010200200450000-row"  # 신교동 산45
R3 = "1111010200100040005-row"  # 신교동 4-5(이으면 45처럼 보인다)
R4 = "1114010300100070000-row"  # 월세 2 + 전세 2 → 후보 아님
R5 = "1114010300100080000-row"  # 기간 안 2 + 기간 전 1 → 후보 아님
R6 = "1114010300100100000-row"  # 월세 3건이 면적 구간 셋에 1·1·1 → 통계가 없어 후보 아님


def seed_dongs(conn) -> None:
    for code10, code8, gu, name, x0 in DONGS:
        conn.execute(
            "INSERT INTO adm_dong (adm_cd10, adm_cd8, sgg_cd5, gu_name, dong_name, geom,"
            " rep_point, code_base_date) VALUES (%s, %s, %s, %s, %s,"
            " ST_Multi(ST_MakeEnvelope(%s, %s, %s, %s, 4326)),"
            " ST_SetSRID(ST_MakePoint(%s, %s), 4326), DATE '2026-07-01')",
            (code10, code8, code10[:5], gu, name, x0, LAT0, x0 + SIZE, LAT0 + SIZE,
             x0 + SIZE / 2, LAT0 + SIZE / 2),
        )  # fmt: skip
    with conn.cursor() as cur:
        cur.executemany("INSERT INTO adm_beop_map VALUES (%s, %s, %s, DATE '2026-07-01')", BEOP_MAP)
    conn.commit()


# ── 월세 계약(OA-21276 모양) ────────────────────────────────

_floor = itertools.count(1)  # 층을 모두 다르게 해 완전 중복 제거(S1b)에 걸리지 않게 한다


def contract(
    beop: str,
    htype: str,
    main: str,
    sub: str,
    *,
    name: str = "",
    rent: int = 50,
    deposit: int = 1000,
    area: str = "23",
    day: str = "20260510",
    lot: str = "1",
    **kw: str,
) -> dict:
    return raw_row(
        CGG_CD=beop[:5],
        STDG_CD=beop[5:],
        BLDG_USG=htype,
        MNO=main,
        SNO=sub,
        BLDG_NM=name,
        RTFE=str(rent),
        GRFE=str(deposit),
        RENT_AREA=area,
        CTRT_DAY=day,
        LOTNO_SE=lot,
        LOTNO_SE_NM="산" if lot == "2" else "대지",
        FLR=str(next(_floor)),
        **kw,
    )


def world_contracts() -> list[dict]:
    rows = []
    # A1: 본번·부번 표기가 셋 다 다르지만 한 건물이다.
    for main, sub, rent in [("0012", "0003", 90), ("12", "3", 100), ("012", "03", 110)]:
        rows.append(contract(CHEONGUN, APT, main, sub, name="청운아파트", rent=rent))
    # A2: 면적 구간 셋(4·1·1건). 모든 동 × 구간의 S1b 'all' 값도 이 계약으로 생긴다.
    a2 = [
        ("25", 80, 5000),
        ("25", 90, 6000),
        ("25", 100, 7000),
        ("25", 110, 7000),
        ("45", 120, 8000),
        ("84", 150, 10000),
    ]
    for area, rent, deposit in a2:
        rows.append(
            contract(SINGYO, APT, "0857", "0000", name="신교아파트", area=area, rent=rent,
                     deposit=deposit)
        )  # fmt: skip
    for main, sub, name in [
        ("0100", "0000", "소공아파트"),  # A3
        ("0200", "0001", "소공타워"),  # A4
        ("0300", "0000", "소공맨션"),  # A5
        ("0500", "0000", "소공파크"),  # A6
    ]:
        rows += [contract(SOGONG, APT, main, sub, name=name) for _ in range(3)]
    rows += [contract(CHEONGUN, OFF, "0012", "0003", name="청운오피스텔") for _ in range(4)]  # O1
    # R1: 부번 표기 넷, 이름은 지번뿐. 월세 40·50·60·70, 보증금 500·1000·1000·2000(분위수 손계산).
    for main, sub, name, rent, deposit in [
        ("0045", "0000", "45", 40, 500),
        ("45", "", "(45)", 50, 1000),
        ("45", "0", "45번지", 60, 1000),
        ("0045", "", "", 70, 2000),
    ]:
        rows.append(contract(SINGYO, ROW, main, sub, name=name, rent=rent, deposit=deposit))
    rows += [contract(SINGYO, ROW, "0045", "0000", name="산45", lot="2") for _ in range(3)]  # R2
    for main, sub, name in [  # R3: 본번 칸의 "4-5"도 같은 건물
        ("0004", "0005", "가나빌라"),
        ("4-5", "", "가나빌라"),
        ("4", "05", "가나 빌라"),
        ("0004", "5", "가나빌라"),
    ]:
        rows.append(contract(SINGYO, ROW, main, sub, name=name))
    rows += [contract(SOGONG, ROW, "0007", "0000", name="칠빌라") for _ in range(2)]  # R4 월세
    rows += [
        contract(SOGONG, ROW, "0007", "0000", name="칠빌라", rent=0, deposit=20000, RENT_SE="전세")
        for _ in range(2)
    ]
    rows += [contract(SOGONG, ROW, "0008", "0000", name="팔빌라") for _ in range(2)]  # R5
    rows.append(contract(SOGONG, ROW, "0008", "0000", name="팔빌라", day="20250815"))
    rows += [
        contract(SOGONG, ROW, "0010", "0000", name="십빌라", area=a) for a in ("25", "45", "84")
    ]
    rows += [contract(SOGONG, DET, "0009", "0000") for _ in range(3)]  # 단독다가구
    # 통계 기간 12개월에 모두 실제 계약이 있어야 S1b가 rent_stats를 만든다(빠진 달 검사).
    # 나머지 11개월은 단독다가구 1건씩으로 채운다. 건물 키가 없어(D2) 후보·뺀 사유 수에 안 든다.
    rows += [
        contract(SOGONG, DET, "0011", "0000", day=f"{m[:4]}{m[5:]}15")
        for m in STATS_MONTHS
        if m != "2026-05"
    ]
    return rows


def rent_snapshot(root: Path, rows: list[dict], collected: date = COLLECTED) -> Path:
    by_month: dict[str, list[dict]] = defaultdict(list)
    for r in rows:
        by_month[f"{r['CTRT_DAY'][:4]}-{r['CTRT_DAY'][4:6]}"].append(r)
    files = {
        f"{month}_0001.json": json.dumps(
            {
                "tbLnOpendataRentV": {
                    "list_total_count": len(month_rows),
                    "RESULT": {"CODE": "INFO-000", "MESSAGE": "정상 처리되었습니다"},
                    "row": month_rows,
                }
            },
            ensure_ascii=False,
        ).encode()
        for month, month_rows in by_month.items()
    }
    return write_snapshot(
        root,
        RENT_SOURCE,
        collected,
        files,
        source_url="https://example.com",
        base_date=collected.isoformat(),
        row_count=len(rows),
    )


# ── 아파트 단지(OA-15818 모양) ─────────────────────────────


def apt_row(**overrides: str) -> dict:
    row = {
        "SN": 2.0,
        "APT_CD": "A13876112",
        "APT_NM": "송파파인타운13단지",
        "CMPX_CLSF": "아파트",
        "APT_STDG_ADDR": "",
        "APT_RDN_ADDR": "서울특별시 송파구 송파대로8길 10",
        "CTPV_ADDR": "서울",
        "SGG_ADDR": "송파구",
        "EMD_ADDR": "장지동",
        "DADDR": "857",
        "RDN_ADDR": "송파대로8길",
        "ROAD_DADDR": "10",
        "TELNO": "024002658",
        "FXNO": "024002668",
        "APT_CMPX": "",
        "APT_ATCH_FILE": "",
        "HH_TYPE": "분양",
        "MNG_MTHD": "위탁관리",
        "ROAD_TYPE": "계단식",
        "MN_MTHD": "개별난방",
        "WHOL_DONG_CNT": 4.0,
        "TNOHSH": 197.0,
        "BLDR": "양우건설(주)",
        "DVLR": "SH공사",
        "USE_APRV_YMD": "2011-01-27 00:00:00.0",
        "GFA": 30646.0,
        "RSDT_XUAR": 16720.0,
        "MNCO_LEVY_AREA": 22520.0,
        "XUAR_HH_STTS60": "0.0",
        "XUAR_HH_STTS85": "197.0",
        "XUAR_HH_STTS135": "0.0",
        "XUAR_HH_STTS136": "",
        "HMPG": "",
        "REG_YMD": "",
        "MDFCN_YMD": "2026-10-18 06:04:08.0",
        "EPIS_MNG_NO": "***",
        "EPS_MNG_FORM": "위탁",
        "HH_ELCT_CTRT_MTHD": "단일계약",
        "CLNG_MNG_FORM": "위탁",
        "BDAR": 0.0,
        "PRK_CNTOM": 225.0,
        "SE_CD": "의무",
        "CMPX_APRV_DAY": "2013-06-17 19:03:30.0",
        "USE_YN": "Y",
        "MNCO_ULD_YN": "N",
        "XCRD": "127.1291789",
        "YCRD": "37.4768967",
        "CMPX_APLD_DAY": "2013-03-07 09:46:59.0",
    }
    return row | overrides


def _complex(code: str, name: str, sgg: str, emd: str, daddr: str, x, y, **kw: str) -> dict:
    return apt_row(
        APT_CD=code, APT_NM=name, SGG_ADDR=sgg, EMD_ADDR=emd, DADDR=daddr, XCRD=str(x),
        YCRD=str(y), **kw,
    )  # fmt: skip


def world_complexes() -> list[dict]:
    """ok 7, no_jibun 1, unknown_dong 1, bad_coord 2, inactive 1."""
    return [
        _complex("A10000001", "청운아파트", "종로구", "청운동", "12-3", 127.003, 37.581),
        _complex(
            "A10000002",
            "신교아파트",
            "종로구",
            "신교동",
            "서울시 종로구 신교동 857번지",
            126.995,
            37.575,
        ),  # fmt: skip
        _complex("A10000003", "소공타워", "중구", "소공동", "200-1", 127.0200, 37.5800),
        _complex("A10000004", "소공타워(임대)", "중구", "소공동", "200-1", 127.0202, 37.5801),
        _complex("A10000005", "소공맨션", "중구", "소공동", "300", 126.980, 37.580),
        _complex("A10000006", "소공파크1", "중구", "소공동", "500", 127.015, 37.575),
        _complex("A10000007", "소공파크2", "중구", "소공동", "500", 127.025, 37.585),
        _complex("A10000008", "우리유앤미", "중구", "소공동", "우리유앤미아파트", 127.02, 37.58),
        _complex("A10000009", "없는아파트", "중구", "없는동", "1", 127.02, 37.58),
        _complex("A10000010", "좌표없음", "중구", "소공동", "2", "", ""),
        _complex("A10000011", "폐지단지", "중구", "소공동", "3", 127.02, 37.58, USE_YN="N"),
        _complex("A10000012", "서울밖", "중구", "소공동", "4", 126.5, 37.3),
    ]


def apt_page(rows: list[dict], total: int | None = None) -> bytes:
    """OpenAptInfo 응답 한 페이지. total은 list_total_count(기본: 이 페이지 행 수)."""
    body = {
        "OpenAptInfo": {
            "list_total_count": len(rows) if total is None else total,
            "RESULT": {"CODE": "INFO-000", "MESSAGE": "정상 처리되었습니다"},
            "row": rows,
        }
    }
    return json.dumps(body, ensure_ascii=False).encode()


def apt_snapshot(tmp_path: Path, rows: list[dict], collected=COLLECTED, page_size=1000) -> Path:
    pages = [rows[i : i + page_size] for i in range(0, len(rows), page_size)] or [[]]
    files = {f"{i:04d}.json": apt_page(p, total=len(rows)) for i, p in enumerate(pages, 1)}
    return write_snapshot(
        tmp_path,
        APT_SOURCE,
        collected,
        files,
        source_url="http://openapi.seoul.go.kr:8088/(키)/json/OpenAptInfo",
        base_date=collected.isoformat(),
        row_count=len(rows),
    )


# ── 점수 입력: 작은 지하철 그래프, 시설, 정류장 ───────────────

STATIONS = [  # (id, 이름, 위도, 경도, 노선)
    ("S1", "청운", 37.5815, 127.0040, ["1"]),
    ("S2", "소공", 37.5805, 127.0210, ["1", "2"]),
    ("S3", "가동", 37.5850, 126.9750, ["2"]),
]


def write_graph(path: Path) -> Path:
    graph = {
        "version": 1,
        "lines": [{"id": "1", "name": "1", "headway_min": 4}, {"id": "2", "name": "2"}],
        "stations": [
            {"id": i, "name": n, "lat": la, "lng": lo, "lines": ls} for i, n, la, lo, ls in STATIONS
        ],
        "edges": [
            {"from": "S1", "to": "S2", "line": "1", "minutes": 4, "km": 1.5},
            {"from": "S2", "to": "S3", "line": "2", "minutes": 9, "km": 4.2},
        ],
    }
    path.write_bytes(json.dumps(graph, ensure_ascii=False).encode())
    return path


def seed_amenity_and_bus(conn) -> None:
    """A1 옆에 편의점·카페·정류장, A4 옆에 편의점. 나머지 카테고리는 서울 전체에 없다."""
    for i, (category, lon, lat) in enumerate(
        [
            ("convenience_store", 127.0035, 37.5810),
            ("cafe", 127.0030, 37.5815),
            ("convenience_store", 127.0205, 37.5802),
        ]
    ):
        conn.execute(
            "INSERT INTO amenity (source, source_id, category, name, geom, base_date)"
            " VALUES ('test', %s, %s, 'x', ST_SetSRID(ST_MakePoint(%s, %s), 4326),"
            " DATE '2026-06-30')",
            (f"t{i}", category, lon, lat),
        )
    conn.execute(
        "INSERT INTO bus_stop (id, name, geom, base_date) VALUES ('b1', 'b',"
        " ST_SetSRID(ST_MakePoint(127.0032, 37.5812), 4326), DATE '2026-06-30')"
    )
    conn.commit()
