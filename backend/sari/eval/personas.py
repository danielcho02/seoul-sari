"""페르소나 생성(D6: 하드 조건만, 선호 가중치 없음)과 조정용·검증용 시드 분리.

예산은 통계 기간의 실제 신규 월세 계약 한 건(면적 구간·보증금·월세)을 시드로 뽑아 그대로 상한으로
쓴다. 목적지는 사전 등록한 공간 묶음 가운데 검증용 묶음을 떼어 두고(조정용은 나머지만 본다, 검증용
역은 조정용 역에서 2km 이상), 분할의 역들을 시드로 섞은 뒤 차례로 돌려 고르게 나눈다.
random의 sample·choice는 파이썬 버전이 바뀌면 결과가 달라질 수 있어 재현은 Python 3.12 기준이다.
"""

import hashlib
import random
from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Literal, NamedTuple

from sari.commute.build import SEOUL_BBOX
from sari.commute.calc import haversine_km
from sari.commute.graph import Graph, Station
from sari.commute.sources import normalize_name
from sari.eval import protocol

Split = Literal["tuning", "heldout"]
HELDOUT_MIN_SEED = 2**40


@dataclass(frozen=True)
class Persona:
    """하드 조건(목적지, 예산 상한, 최대 통근, 면적)만 둔다. 선호 가중치 필드는 두지 않는다(D6)."""

    id: str
    station: str  # 목적지 역 id(그래프)
    station_name: str
    lat: float
    lng: float
    max_deposit: int  # 만원
    max_rent: int  # 만원
    max_commute_min: int
    area_band: str


class Budget(NamedTuple):
    """실제 신규 월세 계약 한 건. 페르소나의 면적 구간·예산 상한이 된다."""

    area_band: str
    max_deposit: int
    max_rent: int


def seed_digest(seed: int) -> str:
    """검증용 시드 사전 등록용 해시. 시드는 팀 밖 보관자만 알고 해시만 커밋한다."""
    return hashlib.sha256(str(seed).encode()).hexdigest()


def _check_seed(split: str, seed: int, heldout_sha256: str | None) -> None:
    if seed < 0:  # random.Random(-s)는 Random(s)와 같은 수열이라 검증용 시드를 우회할 수 있다
        raise ValueError(f"시드는 0 이상이어야 한다: {seed}")
    digest = seed_digest(seed)
    if split == "tuning":
        if digest == heldout_sha256:
            raise ValueError("검증용 시드는 조정에 쓸 수 없다(결과 보고 때 한 번만 쓴다)")
    elif split == "heldout":
        if seed < HELDOUT_MIN_SEED:  # 작은 정수는 해시를 무차별 대입으로 되돌릴 수 있다
            raise ValueError("검증용 시드는 2**40 이상이어야 한다(secrets.randbits(64)로 고른다)")
        if heldout_sha256 is None or digest != heldout_sha256:
            raise ValueError("검증용 시드가 사전 등록한 해시와 다르다(해시가 없으면 먼저 등록한다)")
    else:
        raise ValueError(f"split은 tuning 또는 heldout이다: {split!r}")


def heldout_destinations(destinations: Sequence[Station]) -> list[Station]:
    """검증용 전용 목적지. 조정용은 이 역들을 보지 않는다."""
    return _split_destinations("heldout", destinations)


def _is_heldout(station: Station) -> bool:
    clusters = protocol.DESTINATION_CLUSTERS
    held = {normalize_name(n) for c in protocol.HELDOUT_CLUSTERS for n in clusters[c]}
    return normalize_name(station.name) in held


def _split_destinations(split: str, destinations: Sequence[Station]) -> list[Station]:
    return [d for d in destinations if _is_heldout(d) == (split == "heldout")]


def min_split_gap_km(destinations: Sequence[Station]) -> float:
    """검증용 역과 조정용 역 사이 직선거리의 최솟값(한쪽이 비면 무한대)."""
    held = _split_destinations("heldout", destinations)
    tune = _split_destinations("tuning", destinations)
    gaps = [haversine_km(h.lat, h.lng, t.lat, t.lng) for h in held for t in tune]
    return min(gaps, default=float("inf"))


def _check_split_gap(destinations: Sequence[Station]) -> None:
    gap = protocol.HELDOUT_MIN_GAP_KM
    if min_split_gap_km(destinations) < gap:  # 조정이 검증용 이웃 역을 사실상 조정한다
        close = sorted(
            f"{h.name}–{t.name}"
            for h in _split_destinations("heldout", destinations)
            for t in _split_destinations("tuning", destinations)
            if haversine_km(h.lat, h.lng, t.lat, t.lng) < gap
        )
        raise ValueError(f"검증용 역이 조정용 역과 {gap}km 안이다(묶음을 고친다): {close}")


def resolve_destinations(graph: Graph, names: Iterable[str]) -> list[Station]:
    """역 이름을 그래프 역으로 변환한다. 미확정 중복이나 서울 밖은 거부한다."""
    by_name: dict[str, list[Station]] = defaultdict(list)

    for s in graph.stations.values():
        by_name[normalize_name(s.name)].append(s)

    lat0, lat1, lng0, lng1 = SEOUL_BBOX
    found: list[Station] = []
    problems: list[str] = []

    overrides = {
        normalize_name(name): rule for name, rule in protocol.DESTINATION_STATION_OVERRIDES.items()
    }

    for name in names:
        normalized = normalize_name(name)
        matches = by_name.get(normalized, [])

        if len(matches) > 1:
            override = overrides.get(normalized)

            if override is not None:
                expected_ids, selected_id = override

                if frozenset(s.id for s in matches) == expected_ids:
                    matches = [s for s in matches if s.id == selected_id]

        if not matches:
            problems.append(f"{name}: 없는 역")

        elif len(matches) > 1:
            problems.append(f"{name}: 역 {len(matches)}개 {sorted(s.id for s in matches)}")

        elif not (lat0 <= matches[0].lat <= lat1 and lng0 <= matches[0].lng <= lng1):
            problems.append(f"{name}: 서울 밖")

        else:
            found.append(matches[0])

    if problems:
        raise ValueError(f"목적지 역을 하나로 풀지 못했다: {problems}")

    return found


def generate(
    split: str,
    seed: int,
    n: int,
    destinations: Sequence[Station],
    budgets: Sequence[Budget],
    max_commute_choices: Sequence[int],
    *,
    heldout_sha256: str | None,
) -> list[Persona]:
    """split·seed가 같으면 같은 페르소나를 낸다. 조정용은 검증용 시드·목적지를 쓰지 않는다."""
    _check_seed(split, seed, heldout_sha256)
    _check_split_gap(destinations)
    destinations = _split_destinations(split, destinations)
    if not destinations or not budgets or not max_commute_choices:
        raise ValueError("목적지·예산·최대 통근 후보가 비어 있다")
    rng = random.Random(seed)  # noqa: S311 - 재현 가능한 시뮬레이션 표본(암호 용도 아님)
    order = rng.sample(list(destinations), len(destinations))
    personas = []
    for i in range(n):
        station = order[i % len(order)]
        budget = rng.choice(budgets)
        personas.append(
            Persona(
                id=f"{split}-{i:03d}",
                station=station.id,
                station_name=station.name,
                lat=station.lat,
                lng=station.lng,
                max_deposit=budget.max_deposit,
                max_rent=budget.max_rent,
                max_commute_min=rng.choice(max_commute_choices),
                area_band=budget.area_band,
            )
        )
    return personas
