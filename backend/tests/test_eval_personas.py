"""S8a 페르소나: 하드 조건만(D6), 시드 고정, 조정용·검증용 시드 분리, 목적지 역 이름 풀기."""

import dataclasses
import hashlib
import os
import re
from collections import Counter
from pathlib import Path

import pytest
import s4_fixtures as fx

from sari.commute.build import DEFAULT_OUT
from sari.commute.graph import load_graph, parse_graph
from sari.commute.sources import normalize_name
from sari.eval import protocol
from sari.eval.personas import (
    Budget,
    Persona,
    generate,
    heldout_destinations,
    min_split_gap_km,
    resolve_destinations,
    seed_digest,
)

GRAPH = fx.build_graph()
DESTS = resolve_destinations(GRAPH, ["서울대입구역", "강남", "광화문"])
BUDGETS = [Budget("le33", 1000, 60), Budget("33to60", 3000, 80), Budget("le33", 500, 45)]
# D6: 예산 상한, 최대 통근, 면적, 목적지만. 목적지는 역 id·이름·좌표로 들고 다닌다.
HARD_CONDITIONS = {
    "station", "station_name", "lat", "lng",
    "max_deposit", "max_rent", "max_commute_min", "area_band",
}  # fmt: skip
HELD = 2**40 + 12345  # 보관자가 secrets.randbits(64)로 고른 것 같은 큰 시드


def _make(split="tuning", seed=1, n=7, heldout=None):
    return generate(split, seed, n, DESTS, BUDGETS, (30, 45), heldout_sha256=heldout)


def test_persona_has_only_hard_conditions_and_no_preference_weights():
    fields = {f.name for f in dataclasses.fields(Persona)}

    assert fields == {"id"} | HARD_CONDITIONS
    assert not [f for f in fields if "weight" in f or f in {"cost", "commute", "amenity"}]


def test_same_seed_gives_the_same_personas_and_another_seed_differs():
    assert _make(seed=3) == _make(seed=3)
    assert _make(seed=3) != _make(seed=4)


def test_values_come_only_from_the_given_pools():
    stations = {(s.id, s.name, s.lat, s.lng) for s in DESTS}

    for p in _make(n=40):
        assert Budget(p.area_band, p.max_deposit, p.max_rent) in BUDGETS
        assert p.max_commute_min in (30, 45)
        assert (p.station, p.station_name, p.lat, p.lng) in stations


def test_destinations_are_spread_evenly():
    counts = Counter(p.station for p in _make(n=7))  # 조정용은 DESTS[0]·DESTS[1]만 본다

    assert sorted(counts.values()) == [3, 4]


def test_heldout_destinations_are_whole_spatial_clusters():
    # 목적지를 이름 붙인 공간 묶음으로 나누고 묶음째 검증용으로 뗀다(약 1/3).
    names = [n for cluster in protocol.DESTINATION_CLUSTERS.values() for n in cluster]
    assert sorted(names) == sorted(protocol.DESTINATIONS)  # 30곳이 빠짐·겹침 없이 묶음에 든다
    held = {n for c in protocol.HELDOUT_CLUSTERS for n in protocol.DESTINATION_CLUSTERS[c]}
    assert len(held) == 10

    # DESTS = 서울대입구(서남권), 강남(강남 묶음, 검증용), 광화문(도심)
    tuning = {p.station for p in _make(n=40)}
    heldout = {p.station for p in _make("heldout", seed=HELD, n=40, heldout=seed_digest(HELD))}
    assert tuning == {DESTS[0].id, DESTS[2].id}
    assert heldout == {DESTS[1].id}
    assert [d.id for d in heldout_destinations(DESTS)] == [DESTS[1].id]


def test_a_heldout_station_too_close_to_a_tuning_station_stops_generation():
    # 성수(조정용)를 강남(검증용)에서 약 0.6km에 두면 조정이 검증용 이웃을 사실상 조정한다.
    graph = _graph(
        [
            {"id": "GN", "name": "강남", "lat": 37.4979, "lng": 127.0276, "lines": ["2"]},
            {"id": "SS", "name": "성수", "lat": 37.5030, "lng": 127.0300, "lines": ["2"]},
            {"id": "SNU", "name": "서울대입구", "lat": 37.4812, "lng": 126.9527, "lines": ["2"]},
        ]
    )
    dests = resolve_destinations(graph, ["강남", "성수", "서울대입구"])

    with pytest.raises(ValueError, match="2.0km"):
        generate("tuning", 1, 5, dests, BUDGETS, (30,), heldout_sha256=None)


def test_real_destinations_keep_heldout_stations_far_from_tuning_stations():
    # 좌표는 기억이 아니라 저장소가 만든 통근 그래프(역사마스터 OA-21232)에서 읽는다.
    path = Path(os.environ.get("SARI_COMMUTE_GRAPH", DEFAULT_OUT))
    if not path.exists():
        pytest.skip(f"실데이터 통근 그래프가 없다({path}). 실행기(generate)가 같은 검사로 멈춘다")
    graph = load_graph(path)
    dests = resolve_destinations(graph, protocol.DESTINATIONS)

    assert min_split_gap_km(dests) >= protocol.HELDOUT_MIN_GAP_KM


def test_ids_are_unique_and_name_the_split():
    personas = _make(n=12)

    assert len({p.id for p in personas}) == 12
    assert all(p.id.startswith("tuning-") for p in personas)


# ── 조정용·검증용 시드 분리 ─────────────────────────────────


def test_tuning_path_refuses_the_committed_heldout_seed():
    with pytest.raises(ValueError, match="검증용 시드"):
        _make("tuning", seed=42, heldout=seed_digest(42))


def test_heldout_runs_only_with_the_committed_seed():
    assert _make("heldout", seed=HELD, heldout=seed_digest(HELD))[0].id.startswith("heldout-")
    with pytest.raises(ValueError, match="해시"):
        _make("heldout", seed=HELD + 1, heldout=seed_digest(HELD))
    with pytest.raises(ValueError, match="해시"):
        _make("heldout", seed=HELD, heldout=None)


def test_heldout_seed_must_be_too_large_to_guess_from_its_hash():
    # 작은 정수는 해시를 무차별 대입으로 되돌릴 수 있어 사전 등록이 무의미하다.
    with pytest.raises(ValueError, match="2\\*\\*40"):
        _make("heldout", seed=42, heldout=seed_digest(42))


@pytest.mark.parametrize("split", ["tuning", "heldout"])
def test_negative_seeds_are_rejected(split):
    # random.Random(-s)는 Random(s)와 같은 수열이라 음수 시드로 검증용 페르소나를 우회할 수 있다.
    with pytest.raises(ValueError, match="0 이상"):
        _make(split, seed=-HELD, heldout=seed_digest(HELD))


def test_tuning_runs_while_no_heldout_hash_is_committed():
    assert len(_make("tuning", seed=42, heldout=None)) == 7


def test_unknown_split_is_rejected():
    with pytest.raises(ValueError, match="split"):
        _make("final", seed=1)


def test_seed_digest_is_sha256_of_the_decimal_seed():
    assert seed_digest(42) == hashlib.sha256(b"42").hexdigest()


def test_committed_hash_is_a_sha256_hex_digest_or_not_yet_set():
    digest = protocol.HELDOUT_SEED_SHA256
    assert digest is None or re.fullmatch("[0-9a-f]{64}", digest)


# ── 목적지: 공공데이터 역 이름(그래프) ──────────────────────


def test_destinations_resolve_by_normalized_station_name():
    [snu] = resolve_destinations(GRAPH, ["서울대입구역"])

    assert (snu.id, snu.name) == ("SNU", "서울대입구")


def _graph(stations):
    return parse_graph(
        {
            "version": 1,
            "lines": [{"id": "2", "name": "2"}, {"id": "경의중앙", "name": "경의중앙"}],
            "stations": stations,
            "edges": [],
        }
    )


def test_unknown_ambiguous_or_outside_seoul_names_fail_loudly():
    graph = _graph(
        [
            {"id": "S2", "name": "신촌", "lat": 37.5552, "lng": 126.9369, "lines": ["2"]},
            {"id": "SG", "name": "신촌", "lat": 37.5598, "lng": 126.9426, "lines": ["경의중앙"]},
            {"id": "PG", "name": "판교", "lat": 37.3948, "lng": 127.1112, "lines": ["2"]},
        ]
    )

    with pytest.raises(ValueError, match="없는 역"):
        resolve_destinations(graph, ["광화문"])
    with pytest.raises(ValueError, match="역 2개"):
        resolve_destinations(graph, ["신촌"])
    with pytest.raises(ValueError, match="서울 밖"):
        resolve_destinations(graph, ["판교"])


def test_protocol_lists_30_distinct_destination_names():
    assert len(protocol.DESTINATIONS) == 30
    assert len({normalize_name(n) for n in protocol.DESTINATIONS}) == 30


def test_seoul_station_uses_registered_evaluation_node():
    graph = _graph(
        [
            {
                "id": "0426",
                "name": "서울역",
                "lat": 37.5530285,
                "lng": 126.9711625,
                "lines": ["2"],
            },
            {
                "id": "0150",
                "name": "서울역",
                "lat": 37.5567295,
                "lng": 126.9715825,
                "lines": ["경의중앙"],
            },
        ]
    )

    [station] = resolve_destinations(graph, ["서울역"])

    assert station.id == "0150"


def test_unregistered_seoul_station_duplicates_are_rejected():
    graph = _graph(
        [
            {
                "id": "0150",
                "name": "서울역",
                "lat": 37.5567295,
                "lng": 126.9715825,
                "lines": ["2"],
            },
            {
                "id": "UNKNOWN",
                "name": "서울역",
                "lat": 37.5530285,
                "lng": 126.9711625,
                "lines": ["경의중앙"],
            },
        ]
    )

    with pytest.raises(ValueError, match="역 2개"):
        resolve_destinations(graph, ["서울역"])
