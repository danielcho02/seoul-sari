"""실데이터 S6a 건물 특징을 S7a 모델 입력에 연결한다."""

from datetime import date

import numpy as np
import pandas as pd
import psycopg

from sari.commute.build import commute_paths, file_sha256
from sari.data.rent_model_release import (
    input_fingerprints,
    require_period,
)
from sari.model.dataset import Rates, build_frame


def prepare_frame(
    conn: psycopg.Connection,
    contracts: pd.DataFrame,
    rates: Rates,
    as_of: date,
) -> pd.DataFrame:
    """확정된 공간 스냅샷을 사용하고 미래 계약의 건축연도는 쓰지 않는다."""
    require_period(conn, as_of)

    graph, _ = commute_paths()
    graph_sha = file_sha256(graph)

    rows = conn.execute(
        """
        SELECT b.building_key, b.adm_cd10,
               min(w.walk_min)
                   FILTER (WHERE s.graph_sha256 = %s)
        FROM building b
        LEFT JOIN building_score s USING (building_key)
        LEFT JOIN building_station_walk w USING (building_key)
        GROUP BY b.building_key, b.adm_cd10
        ORDER BY b.building_key
        """,
        (graph_sha,),
    ).fetchall()

    if not rows:
        raise ValueError("S6a buildings are missing")

    features = pd.DataFrame(
        rows,
        columns=[
            "building_key",
            "adm_cd10",
            "station_walk_min",
        ],
    ).set_index("building_key")

    # 미래 계약의 건축연도를 과거 계약에 소급하지 않는다.
    features = features.assign(build_year=np.nan)

    adm_by_key = {
        key: adm
        for key, adm, _ in rows
    }

    unique = dict(
        conn.execute("""
            SELECT beop_cd10, min(adm_cd10)
            FROM adm_beop_map
            GROUP BY beop_cd10
            HAVING count(*) = 1
            """).fetchall()
    )

    eligible = set(
        conn.execute("""
            SELECT building_key, area_band
            FROM building_stats
            """).fetchall()
    )

    frame = build_frame(
        contracts,
        rates,
        features,
    )

    adm_codes: list[float] = []
    export_eligible: list[bool] = []

    for key, beop, band in frame[
        ["building_key", "beop_cd10", "area_band"]
    ].itertuples(index=False, name=None):
        adm = adm_by_key.get(key)

        if adm is None:
            adm = unique.get(beop)

        adm_codes.append(
            float(adm) if adm is not None else np.nan
        )

        export_eligible.append(
            (key, band) in eligible
        )

    frame = frame.assign(
        adm_code=np.asarray(
            adm_codes,
            dtype=np.float64,
        ),
        export_eligible=export_eligible,
    )

    frame.attrs["production"] = {
        "graph_sha256": graph_sha,
        "input_fingerprints": input_fingerprints(conn),
        "building_bands": len(eligible),
        "building_walk_count": sum(
            walk is not None
            for _, _, walk in rows
        ),
    }

    return frame