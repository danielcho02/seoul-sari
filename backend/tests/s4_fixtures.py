"""S4 테스트 공용 합성 데이터: 실제 역 좌표를 쓴 작은 지하철 그래프와 행정동 12개.

값은 그럴듯하게 만든 것이다(실측 아님). 가격 수준은 관악 < 종로·서대문 < 서초 < 강남 순이고,
대학동은 표본이 적어 구 값으로 대체되며 가장 가까운 역이 1km 넘게 멀다(D4 표시).
"""

import hashlib
from dataclasses import dataclass
from datetime import date, timedelta

import psycopg

from sari.commute.calc import DongWalk, dong_station_walk
from sari.commute.graph import Graph, parse_graph
from sari.data.rent import SOURCE, refresh_rent_stats

AS_OF = date(2026, 10, 19)  # 통계 기간 2025-09-01 ~ 2026-08-31

# (id, 이름, 위도, 경도, 노선)
STATIONS = [
    ("SIN", "신림", 37.4842, 126.9297, ["2"]),
    ("SNU", "서울대입구", 37.4812, 126.9527, ["2"]),
    ("NAK", "낙성대", 37.4769, 126.9637, ["2"]),
    ("SAD", "사당", 37.4765, 126.9816, ["2", "4"]),
    ("GYO", "교대", 37.4934, 127.0141, ["2", "3"]),
    ("GN", "강남", 37.4979, 127.0276, ["2"]),
    ("YS", "역삼", 37.5006, 127.0364, ["2"]),
    ("JR3", "종로3가", 37.5704, 126.9921, ["3", "5"]),
    ("GHM", "광화문", 37.5710, 126.9768, ["5"]),
    ("SDM", "서대문", 37.5658, 126.9666, ["5"]),
    ("SEO", "서울역", 37.5547, 126.9707, ["4"]),
]
EDGES = [
    ("SIN", "SNU", "2", 3, 1.7),
    ("SNU", "NAK", "2", 2, 1.0),
    ("NAK", "SAD", "2", 3, 1.7),
    ("SAD", "GYO", "2", 6, 3.9),
    ("GYO", "GN", "2", 2, 1.2),
    ("GN", "YS", "2", 2, 0.8),
    ("GYO", "JR3", "3", 20, 9.5),
    ("JR3", "GHM", "5", 3, 1.4),
    ("GHM", "SDM", "5", 2, 1.0),
    ("SAD", "SEO", "4", 16, 8.9),
]
HEADWAYS = {"2": 3, "3": 6, "4": 5, "5": 6}


@dataclass(frozen=True)
class Dong:
    adm_cd10: str
    gu: str
    name: str
    lat: float
    lng: float
    rent: int  # ≤33㎡ 월세 수준(만원). 33~60㎡는 +15
    deposit: int  # ≤33㎡ 보증금 수준(만원). 33~60㎡는 ×1.5
    n: int = 40  # 면적 구간마다 계약 수
    amenity: float | None = 50.0  # None이면 dong_score 행이 없다
    transit: float | None = 50.0
    period_edges: bool = False  # 통계 기간 양 끝 날짜와 그 바깥 날짜의 계약을 더한다

    @property
    def beop_cd10(self) -> str:
        return self.adm_cd10[:8] + "00"


# 표본 경계: 낙성대동은 30건(MIN_SAMPLE, 동 값), 사직동은 29건(구 값으로 대체)이다.
DONGS = [
    Dong(
        "1162059500",
        "관악구",
        "청룡동",
        37.4790,
        126.9500,
        48,
        800,
        amenity=80,
        transit=90,
        period_edges=True,
    ),  # fmt: skip
    Dong(
        "1162058500", "관악구", "낙성대동", 37.4760, 126.9600, 46, 700, n=30, amenity=60, transit=85
    ),
    Dong("1162064500", "관악구", "서원동", 37.4830, 126.9320, 45, 600, amenity=70, transit=80),
    Dong(
        "1162073500", "관악구", "대학동", 37.4700, 126.9370, 40, 400, n=10, amenity=30, transit=20
    ),
    Dong("1159062000", "동작구", "사당1동", 37.4840, 126.9780, 58, 1000, amenity=65, transit=88),
    Dong("1168064000", "강남구", "역삼1동", 37.4950, 127.0330, 80, 2000, amenity=95, transit=95),
    Dong("1165052000", "서초구", "서초2동", 37.4920, 127.0250, 75, 1800, amenity=85, transit=92),
    Dong("1165051000", "서초구", "서초1동", 37.4890, 127.0140, 65, 1500, amenity=55, transit=75),
    Dong(
        "1111053000", "종로구", "사직동", 37.5750, 126.9700, 65, 1500, n=29, amenity=60, transit=82
    ),
    Dong("1111061500", "종로구", "종로1·2·3·4가동", 37.5720, 126.9900, 60, 1200, amenity=75),
    Dong("1141056500", "서대문구", "충현동", 37.5620, 126.9640, 55, 1000, amenity=50, transit=70),
    Dong("1114052000", "중구", "소공동", 37.5600, 126.9750, 70, 1500, amenity=None, transit=None),
]
BY_CODE = {d.adm_cd10: d for d in DONGS}
HOUSING_TYPES = ["아파트", "오피스텔", "연립다세대", "단독다가구"]
CONVERSION = {"le30": 5.8, "30to60": 5.2, "gt60": 4.6}  # 2026-07 서울

# 부록 B 페르소나(목적지는 역 좌표)
P1 = {
    "destination": {"lat": 37.4812, "lng": 126.9527},
    "budget": {"max_deposit": 1000, "max_rent": 60},
    "max_commute_min": 40,
    "mode": "subway",
    "weights": {"cost": 40, "commute": 35, "station": 15, "amenity": 10},
    "area_band": "le33",
    "housing_types": ["apartment", "officetel", "rowhouse", "detached"],
    "limit": 10,
}
P2 = {
    **P1,
    "destination": {"lat": 37.4979, "lng": 127.0276},
    "budget": {"max_deposit": 3000, "max_rent": 80},
    "max_commute_min": 45,
    "weights": {"cost": 20, "commute": 50, "station": 20, "amenity": 10},
    "area_band": "33to60",
}
P3 = {
    **P1,
    "destination": {"lat": 37.5710, "lng": 126.9768},
    "budget": {"max_deposit": 2000, "max_rent": 70},
    "max_commute_min": 50,
    "weights": {"cost": 25, "commute": 25, "station": 25, "amenity": 25},
}
PERSONAS = {"P1": P1, "P2": P2, "P3": P3}


@dataclass(frozen=True)
class Contract:
    beop_cd10: str
    housing_type: str
    area_m2: float
    deposit_man: int
    rent_man: int
    contract_date: date

    @property
    def band(self) -> str:
        return "le33" if self.area_m2 <= 33 else "33to60" if self.area_m2 <= 60 else "gt60"


def _contracts(d: Dong) -> list[Contract]:
    out = []
    for band_area, rent, deposit in (
        (25.0, d.rent, d.deposit),
        (45.0, d.rent + 15, d.deposit * 1.5),
    ):
        for i in range(d.n):
            out.append(
                Contract(
                    d.beop_cd10,
                    HOUSING_TYPES[i % 4],
                    band_area,
                    int(deposit * (0.5, 1.0, 1.5, 2.0)[i % 4]),
                    rent + (i * 7) % 31 - 15,
                    date(2025, 10, 1) + timedelta(days=(i * 11) % 300),
                )
            )
    # 걸러져야 하는 행: 기간 밖의 싼 월세, 기간 안의 전세(월세 0)
    for i in range(3):
        out.append(Contract(d.beop_cd10, "오피스텔", 25.0, 0, 1, date(2025, 6, 15)))
        out.append(Contract(d.beop_cd10, "오피스텔", 25.0, 100, 0, date(2026, 3, 1 + i)))
    if d.period_edges:  # 기간은 양 끝을 포함한다(BETWEEN)
        for day in (date(2025, 9, 1), date(2026, 8, 31)):
            out.append(Contract(d.beop_cd10, "아파트", 25.0, d.deposit, d.rent, day))
        for day in (date(2025, 8, 31), date(2026, 9, 1)):
            out.append(Contract(d.beop_cd10, "아파트", 25.0, 0, 1, day))
    return out


CONTRACTS = [c for d in DONGS for c in _contracts(d)] + [
    # S1b는 모든 (동 × 면적 구간) 'all' 값이 있어야 통계를 받아들인다(서울 단위 대체 포함).
    # 페르소나가 쓰지 않는 60㎡ 초과 구간에도 서울 값이 생기도록 몇 건만 둔다.
    Contract(DONGS[0].beop_cd10, "아파트", 75.0, 5000, 150, date(2026, 2, 1 + i))
    for i in range(3)
]


def build_graph() -> Graph:
    return parse_graph(
        {
            "version": 1,
            "lines": [{"id": k, "name": k, "headway_min": v} for k, v in HEADWAYS.items()],
            "stations": [
                {"id": i, "name": n, "lat": la, "lng": lo, "lines": ls}
                for i, n, la, lo, ls in STATIONS
            ],
            "edges": [
                {"from": a, "to": b, "line": ln, "minutes": m, "km": km}
                for a, b, ln, m, km in EDGES
            ],
        }
    )


def build_dong_walk(graph: Graph) -> dict[str, DongWalk]:
    return dong_station_walk({d.adm_cd10: (d.lat, d.lng) for d in DONGS}, graph.stations.values())


def seed(conn: psycopg.Connection) -> None:
    """행정동·매핑·정제 거래·rent_stats·전환율·dong_score를 넣고 커밋한다."""
    h = 0.005
    for d in DONGS:
        conn.execute(
            "INSERT INTO adm_dong (adm_cd10, adm_cd8, sgg_cd5, gu_name, dong_name, geom,"
            " rep_point, code_base_date) VALUES (%s, %s, %s, %s, %s,"
            " ST_Multi(ST_MakeEnvelope(%s, %s, %s, %s, 4326)),"
            " ST_SetSRID(ST_MakePoint(%s, %s), 4326), DATE '2026-07-01')",
            (d.adm_cd10, d.adm_cd10[:8], d.adm_cd10[:5], d.gu, d.name,
             d.lng - h, d.lat - h, d.lng + h, d.lat + h, d.lng, d.lat),
        )  # fmt: skip
        conn.execute(
            "INSERT INTO adm_beop_map VALUES (%s, %s, %s, DATE '2026-07-01')",
            (d.adm_cd10, d.beop_cd10, d.name),
        )
        if d.amenity is not None:
            conn.execute(
                "INSERT INTO dong_score (adm_cd10, amenity_score, transit_score, amenity_counts,"
                " transit_inputs, inputs_version) VALUES (%s, %s, %s, %s, '{}', 'test')",
                (d.adm_cd10, d.amenity, d.transit, '{"convenience_store": 12, "cafe": 20}'),
            )
    with conn.cursor() as cur:
        cur.executemany(
            "INSERT INTO rent_contract (natural_key, contract_month, beop_cd10, housing_type,"
            " area_m2, deposit_man, rent_man, contract_date, new_renewal)"
            " VALUES (%s, %s, %s, %s, %s, %s, %s, %s, '신규')",
            [
                (
                    hashlib.sha256(f"{i}".encode()).hexdigest(),
                    c.contract_date.strftime("%Y-%m"),
                    c.beop_cd10,
                    c.housing_type,
                    c.area_m2,
                    c.deposit_man,
                    c.rent_man,
                    c.contract_date,
                )
                for i, c in enumerate(CONTRACTS)
            ],
        )
        cur.executemany(
            "INSERT INTO conversion_rate (month, size_band, rate_pct, snapshot)"
            " VALUES (DATE '2026-07-01', %s, %s, 'test')",
            list(CONVERSION.items()),
        )
    # S1b: 통계 기간 12개월이 모두 적재(load_unit, 행 수 > 0)돼 있어야 rent_stats를 만든다.
    conn.execute(
        "INSERT INTO load_unit (source, unit, row_count, checksum, snapshot)"
        " SELECT %s, to_char(m, 'YYYY-MM'),"
        " (SELECT count(*) FROM rent_contract WHERE contract_month = to_char(m, 'YYYY-MM')),"
        " '', 'test'"
        " FROM generate_series(DATE '2025-09-01', DATE '2026-08-01', interval '1 month') m",
        (SOURCE,),
    )
    refresh_rent_stats(conn, AS_OF, expected_dongs=len(DONGS))
    conn.commit()
