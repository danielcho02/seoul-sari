import csv
import hashlib
import io
import json

import pytest

from sari.data.building_release import verify_input_fingerprints


def _score_csv(
    distance: float = 500.0,
    walk: float = 8.0,
    transit: float = 70.0,
    count: int = 10,
    version: str = "snapshot-v1",
) -> bytes:
    output = io.StringIO()
    csv.writer(output).writerow(
        [
            "1111051500",
            "80",
            str(transit),
            json.dumps({"clinic": count}),
            json.dumps(
                {
                    "nearest_station_m": distance,
                    "walk_min": walk,
                    "bus_stops": 5,
                }
            ),
            version,
        ]
    )
    return output.getvalue().encode("utf-8")


def _fingerprints(data: bytes) -> dict[str, str]:
    return {
        "dong_score": hashlib.sha256(data).hexdigest(),
        "amenity": "same-amenity",
        "rent_contract": "same-rent",
    }


def test_exact_inputs():
    data = _score_csv()
    hashes = _fingerprints(data)

    assert verify_input_fingerprints(hashes, hashes) == "exact"


def test_small_dong_score_difference():
    reference = _score_csv()
    observed = _score_csv(
        distance=500.00000001,
        walk=8.0000000001,
        transit=70.0000000001,
    )

    assert (
        verify_input_fingerprints(
            _fingerprints(reference),
            _fingerprints(observed),
            reference=reference,
            observed=observed,
        )
        == "dong_score_tolerance"
    )


def test_difference_without_reference_is_rejected():
    reference = _score_csv()
    observed = _score_csv(distance=500.00000001)

    with pytest.raises(ValueError, match="입력 불일치"):
        verify_input_fingerprints(
            _fingerprints(reference),
            _fingerprints(observed),
        )


def test_tampered_reference_is_rejected():
    reference = _score_csv()
    observed = _score_csv(distance=500.00000001)

    with pytest.raises(ValueError, match="비교 원본 SHA-256"):
        verify_input_fingerprints(
            _fingerprints(reference),
            _fingerprints(observed),
            reference=observed,
            observed=observed,
        )


def test_observed_hash_mismatch_is_rejected():
    reference = _score_csv()
    observed = _score_csv(distance=500.00000001)

    with pytest.raises(ValueError, match="실제 동 점수 SHA-256"):
        verify_input_fingerprints(
            _fingerprints(reference),
            _fingerprints(observed),
            reference=reference,
            observed=reference,
        )


def test_other_input_difference_is_rejected():
    reference = _score_csv()
    observed = _score_csv(distance=500.00000001)

    actual = _fingerprints(observed)
    actual["amenity"] = "different-amenity"

    with pytest.raises(ValueError, match="입력 불일치"):
        verify_input_fingerprints(
            _fingerprints(reference),
            actual,
            reference=reference,
            observed=observed,
        )


@pytest.mark.parametrize(
    "observed",
    [
        _score_csv(distance=500.001),
        _score_csv(walk=8.001),
        _score_csv(transit=70.001),
        _score_csv(count=11),
        _score_csv(version="different-version"),
    ],
)
def test_material_difference_is_rejected(observed: bytes):
    reference = _score_csv()

    with pytest.raises(ValueError, match="허용 범위"):
        verify_input_fingerprints(
            _fingerprints(reference),
            _fingerprints(observed),
            reference=reference,
            observed=observed,
        )
