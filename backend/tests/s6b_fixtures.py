"""S6b 테스트 공용 합성 데이터: S4 세계(행정동 12개·지하철 그래프) 위에 S6a 건물 표를 직접 넣는다.

S6a 적재기(원본 스냅샷 → 건물)를 다시 돌리지 않고 결과 표(building·building_dong·building_stats·
building_station_walk·building_score)에 바로 쓴다. 표의 CHECK 제약(D1: 좌표는 아파트만, 키와 열
일치 등)은 그대로 받는다. 값은 그럴듯하게 만든 것이다(실측 아님).

동마다 일반 건물 7개(GENERIC)를 두고, 시험할 경우마다 특수 건물을 더한다. 사직동은 건물이 없다.
"""

import json
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

import psycopg
import s4_fixtures as fx

from sari.commute.calc import dong_station_walk, haversine_km
from sari.data.snapshot import write_snapshot

GRAPH_SHA = "f" * 64  # 테스트의 "지금 그래프 파일" sha256
STALE_SHA = "0" * 64  # 예전 그래프로 계산한 건물 도보
CODES = {"아파트": "apt", "오피스텔": "off", "연립다세대": "row"}
APT, OFF, ROW = "아파트", "오피스텔", "연립다세대"
PERIOD = (date(2025, 9, 1), date(2026, 8, 31))
LATEST = date(2026, 8, 12)

CHEONGRYONG, NAKSEONGDAE, DAEHAK = "1162059500", "1162058500", "1162073500"
SAJIK, SOGONG = "1111053000", "1114052000"


@dataclass(frozen=True)
class Bld:
    adm: str
    htype: str
    main: int
    name: str
    rent: float  # le33 월세 중앙값. 33to60은 +15
    deposit: float  # le33 보증금 중앙값. 33to60은 × 1.5
    n: int = 8
    sub: int = 0
    san: bool = False
    point: tuple[float, float] | None = None  # (위도, 경도). D1: 아파트만
    bands: tuple[str, ...] = ("le33", "33to60")
    build_year: int | None = 2015
    area: float | None = 25.0  # le33 전용면적 중앙값. 33to60은 +20
    sha: str = GRAPH_SHA  # building_station_walk.graph_sha256
    score: tuple[float, float] | None = (60.0, 70.0)  # building_score(생활편의, 교통). 좌표 건물만
    extra_dongs: tuple[str, ...] = field(default_factory=tuple)  # 있으면 shared_beop

    @property
    def beop(self) -> str:
        return self.adm[:8] + "00"

    @property
    def key(self) -> str:
        lot = f"{2 if self.san else 1}{self.main:04d}{self.sub:04d}"
        return f"{self.beop}{lot}-{CODES[self.htype]}"

    def band_values(self, band: str) -> tuple[float, float, float | None]:
        if band == "le33":
            return self.rent, self.deposit, self.area
        if band == "33to60":
            return self.rent + 15, self.deposit * 1.5, None if self.area is None else self.area + 20
        return self.rent + 60, self.deposit * 3, None if self.area is None else self.area + 60


def _generic(d: fx.Dong) -> list[Bld]:
    """동 가격 수준(fx.Dong.rent·deposit)을 따라가는 일반 건물 7개."""
    up, down = (d.lat + 0.001, d.lng + 0.001), (d.lat - 0.001, d.lng - 0.001)
    return [
        Bld(d.adm_cd10, APT, 10, f"{d.name} 일아파트", d.rent - 6, d.deposit, point=up),
        Bld(d.adm_cd10, APT, 20, f"{d.name} 이아파트", d.rent - 2, d.deposit, n=12,
            point=down, build_year=2008),
        Bld(d.adm_cd10, OFF, 30, f"{d.name} 삼오피스텔", d.rent - 4, d.deposit * 0.8, n=6,
            build_year=2018, area=21.5),
        Bld(d.adm_cd10, OFF, 40, f"{d.name} 사오피스텔", d.rent, d.deposit, n=3, build_year=2012),
        Bld(d.adm_cd10, ROW, 50, f"{d.name} 오빌라", d.rent - 10, d.deposit * 0.5, n=5,
            build_year=1995, area=30.0),
        Bld(d.adm_cd10, ROW, 60, f"{d.name} 육빌라", d.rent + 25, d.deposit, n=4),
        Bld(d.adm_cd10, ROW, 70, f"{d.name} 칠빌라", d.rent, d.deposit, bands=("gt60",)),
    ]  # fmt: skip


# 특수 건물
SINLIM_APT = Bld(  # 대학동이지만 좌표가 신림역 앞이다: 건물 기준 통근이 동 대표점보다 훨씬 짧다
    DAEHAK, APT, 100, "신림역앞아파트", 38, 400, point=(37.4836, 126.9302), score=(90.0, 95.0)
)
STALE_APT = Bld(  # 좌표는 있지만 도보를 예전 그래프로 계산했다 → 동 기준
    CHEONGRYONG, APT, 110, "옛그래프아파트", 45, 700, point=(37.4795, 126.9505), sha=STALE_SHA
)
NO_SCORE_APT = Bld(  # 좌표·도보는 있지만 building_score 행이 없다 → 편의시설은 동 기준
    CHEONGRYONG, APT, 120, "점수없는아파트", 47, 800, point=(37.4785, 126.9495), score=None
)
SHARED_ROW = Bld(  # 법정동이 두 동에 걸쳐 판정하지 않았다(shared_beop) → 두 동 모두에 나온다
    CHEONGRYONG, ROW, 130, "공유빌라", 44, 600, extra_dongs=(NAKSEONGDAE,)
)
SAN_ROW = Bld(  # 산 지번. S7a 키에는 산 여부가 없어 같은 번호의 일반 지번 예측을 쓰지 않는다
    CHEONGRYONG, ROW, 10, "산빌라", 43, 600, san=True, build_year=None
)
SPECIAL = [SINLIM_APT, STALE_APT, NO_SCORE_APT, SHARED_ROW, SAN_ROW]
BUILDINGS = [b for d in fx.DONGS if d.adm_cd10 != SAJIK for b in _generic(d)] + SPECIAL
BY_KEY = {b.key: b for b in BUILDINGS}


def _dongs_of(b: Bld) -> list[str]:
    return [b.adm, *b.extra_dongs]


def seed_buildings(conn: psycopg.Connection) -> None:
    """fx.seed 뒤에 부른다. 건물 표를 채우고 커밋한다."""
    graph = fx.build_graph()
    with conn.cursor() as cur:
        for b in BUILDINGS:
            shared = bool(b.extra_dongs)
            has_point = b.point is not None
            cur.execute(
                "INSERT INTO building (building_key, beop_cd10, san, main_no, sub_no, housing_type,"
                " display_name, adm_cd10, adm_source, geom, match_method, match_confidence,"
                " match_miss) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s,"
                " CASE WHEN %s THEN ST_SetSRID(ST_MakePoint(%s, %s), 4326) END, %s, %s, %s)",
                (
                    b.key, b.beop, b.san, b.main, b.sub, b.htype, b.name,
                    None if shared else b.adm,
                    "shared_beop" if shared else "beop_map_unique",
                    has_point,
                    b.point[1] if b.point else None,
                    b.point[0] if b.point else None,
                    "oa15818_jibun" if has_point else None,
                    "high" if has_point else None,
                    "no_complex" if b.htype == APT and not has_point else None,
                ),
            )  # fmt: skip
            cur.executemany(
                "INSERT INTO building_dong (building_key, adm_cd10) VALUES (%s, %s)",
                [(b.key, adm) for adm in _dongs_of(b)],
            )
            for band in b.bands:
                rent, deposit, area = b.band_values(band)
                cur.execute(
                    "INSERT INTO building_stats (building_key, area_band, rent_p25, rent_p50,"
                    " rent_p75, deposit_p25, deposit_p50, deposit_p75, n, latest_contract,"
                    " build_year, period_start, period_end, area_m2_p50)"
                    " VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
                    (b.key, band, rent - 5, rent, rent + 5, deposit * 0.8, deposit, deposit * 1.2,
                     b.n, LATEST, b.build_year, *PERIOD, area),
                )  # fmt: skip
            if b.point is None:
                continue
            walk = dong_station_walk({b.key: b.point}, graph.stations.values())[b.key]
            cur.executemany(
                "INSERT INTO building_station_walk (building_key, rank, station_id, walk_min,"
                " straight_km, graph_sha256) VALUES (%s, %s, %s, %s, %s, %s)",
                [
                    (b.key, rank, sid, minutes,
                     haversine_km(*b.point, graph.stations[sid].lat, graph.stations[sid].lng),
                     b.sha)
                    for rank, (sid, minutes) in enumerate(walk.stations, 1)
                ],
            )  # fmt: skip
            if b.score is not None:
                cur.execute(
                    "INSERT INTO building_score (building_key, amenity_score, transit_score,"
                    " amenity_counts, transit_inputs, inputs_version)"
                    " VALUES (%s, %s, %s, %s, '{}', 'test')",
                    (b.key, *b.score, json.dumps({"convenience_store": 3, "cafe": 7})),
                )
    conn.commit()


# ── S7a 내보내기(derived/rent-model/<수집일>/predictions.csv) ─────────

MODEL_AS_OF = date(2026, 10, 19)
MODEL_BASE = "2026-08-31"
HEADER = "building_key,beop_cd10,housing_type,area_band,deposit_man,rent_pred_man,source"
DEPOSIT_STEPS = (500, 1000, 2000, 3000, 5000)


def s7a_key(b: Bld) -> str:
    """S7a(sari.model.dataset.building_key) 모양: 법정동-본번-부번-유형(산 여부 없음)."""
    return f"{b.beop}-{b.main:04d}-{b.sub:04d}-{b.htype}"


def prediction_rows(b: Bld, band: str = "le33", source: str = "model") -> list[str]:
    """보증금이 오르면 예상 월세가 내린다(S7a 단조 제약)."""
    base, _, _ = b.band_values(band)
    return [
        f"{s7a_key(b)},{b.beop},{b.htype},{band},{dep},{round(base + 8 - dep / 250, 1)},{source}"
        for dep in DEPOSIT_STEPS
    ]


def write_predictions(root: Path, rows: list[str], header: str = HEADER) -> Path:
    data = ("\n".join([header, *rows]) + "\n").encode()
    return write_snapshot(
        root,
        "rent-model",
        MODEL_AS_OF,
        {"predictions.csv": data, "evaluation.json": b"{}"},
        source_url="test",
        base_date=MODEL_BASE,
        row_count=len(rows),
        area="derived",
    )
