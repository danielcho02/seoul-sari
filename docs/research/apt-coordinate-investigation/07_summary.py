"""Aggregate local candidate and geometry CSVs without DB or network access."""

import argparse
import csv
import hashlib
import io
import json
from collections import Counter
from pathlib import Path


def read_csv(contents):
    reader = csv.DictReader(io.StringIO(contents.decode("utf-8-sig"), newline=""))
    return reader.fieldnames or [], list(reader)


def one_apt(value):
    return len({part for part in value.split("|") if part}) == 1


def summarize(candidate_path, geometry_path, legacy_unverified):
    candidate_bytes = candidate_path.read_bytes()
    candidate_fields, candidates = read_csv(candidate_bytes)
    geometry_bytes = geometry_path.read_bytes()
    geometry_fields, geometry_rows = read_csv(geometry_bytes)
    metadata_path = geometry_path.with_suffix(".inputs.json")
    linked = metadata_path.exists()
    if linked:
        metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
        if metadata["candidate_sha256"] != hashlib.sha256(candidate_bytes).hexdigest():
            raise ValueError("Candidate CSV SHA-256 mismatch")
        if metadata["geometry_sha256"] != hashlib.sha256(geometry_bytes).hexdigest():
            raise ValueError("Geometry CSV SHA-256 mismatch")
    elif (
        not legacy_unverified
        or "inputs_sha256" in candidate_fields
        or "candidate_sha256" in geometry_fields
    ):
        raise ValueError("Geometry input metadata is missing")

    candidate_keys = {row["building_key"] for row in candidates}
    geometry = {row["building_key"]: row for row in geometry_rows}
    if (
        not candidates
        or len(candidate_keys) != len(candidates)
        or len(geometry) != len(geometry_rows)
    ):
        raise ValueError("Empty candidates or duplicate building keys")
    gis_keys = {
        row["building_key"] for row in candidates if int(row["gis_all_count"]) > 0
    }
    if geometry.keys() != gis_keys:
        raise ValueError("Candidate and geometry building keys do not match")

    counts, flags, usage = Counter(), Counter(), Counter()
    first_phase = 0
    for row in candidates:
        key = row["building_key"]
        shape = geometry.get(key)
        residential_count = int(row["gis_residential_count"])
        all_count = int(row["gis_all_count"])
        group = "new_residential" if residential_count else "new_other_usage"
        existing = row["existing_match"] == "1"
        if existing:
            group = "existing_oa"

        valid = False
        if shape is not None:
            selected = int(shape["selected_records"])
            if shape["group"] != group or selected != (residential_count or all_count):
                raise ValueError(f"Geometry selection mismatch for {key}")
            valid = (
                int(shape.get("valid_records") or 0) == selected
                and shape["center_inside_boundary"] == "t"
            )

        residential_valid = valid and residential_count > 0
        if existing or residential_valid or one_apt(row["c_base_apt_ids"]):
            first_phase += 1
        if existing:
            counts["existing"] += 1
            continue

        cd = one_apt(row["cd_filtered_apt_ids"])
        if not residential_count and not cd and all_count:
            codes = {
                part.strip("\x00 \t\r\n") for part in row["gis_usage_codes"].split("|")
            }
            category = (
                "unknown_only"
                if codes == {""}
                else "unknown_and_other"
                if "" in codes
                else "known_other_only"
            )
            usage[category] += 1

        if residential_valid:
            counts["gis_residential"] += 1
            if float(shape["record_spread_m"]) > 200:
                flags["residential_spread_over_200m"] += 1
            if float(shape["representative_difference_m"]) > 50:
                flags["representative_difference_over_50m"] += 1
        elif cd:
            counts["cd_fallback"] += 1
        elif valid:
            counts["gis_other_pending"] += 1
        else:
            counts["unmatched"] += 1

    if not linked:
        print("Legacy CSV pair: candidate SHA-256 linkage unverified")
    for key, count in counts.items():
        print(key, count)
    print("Review flags:", dict(flags))
    print("Pre-geometry other-only usage:", dict(usage))
    total = len(candidates)
    minimum = (95 * total + 99) // 100
    base = counts["existing"] + counts["gis_residential"] + counts["cd_fallback"]
    for label, count in (
        ("First phase (existing OA + residential GIS + C base)", first_phase),
        ("Geometry-filtered residential + CD", base),
        ("Including pending GIS other usage", base + counts["gis_other_pending"]),
    ):
        print(
            label,
            count,
            "Projected coverage:",
            f"{count / total:.2%}",
            "Short of 95%:",
            max(0, minimum - count),
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("candidate", type=Path)
    parser.add_argument("geometry", type=Path)
    parser.add_argument(
        "--legacy-unverified",
        action="store_true",
        help="Allow historical CSVs without a candidate hash",
    )
    args = parser.parse_args()
    try:
        summarize(args.candidate, args.geometry, args.legacy_unverified)
    except ValueError as exc:
        parser.exit(1, f"{exc}\n")
