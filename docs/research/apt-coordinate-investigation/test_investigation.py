"""Synthetic regressions for the local apartment coordinate investigation."""

import csv
import hashlib
import json
import runpy
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parent


def write_csv(path, rows):
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=rows[0])
        writer.writeheader()
        writer.writerows(rows)


class SummaryTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.candidates = Path(tmp.name) / "candidates.csv"
        self.geometry = Path(tmp.name) / "geometry.csv"
        self.rows = [
            {
                "building_key": f"111111{index:013d}-apt",
                "existing_match": "0",
                "gis_all_count": "0",
                "gis_residential_count": "0",
                "cd_filtered_apt_ids": "",
                "c_base_apt_ids": "",
                "gis_usage_codes": "",
            }
            for index in range(3130)
        ]

    def run_summary(self):
        return subprocess.run(
            [sys.executable, SCRIPTS / "07_summary.py", self.candidates, self.geometry],
            capture_output=True,
            check=False,
            text=True,
            encoding="utf-8",
        )

    def shape(self, index, group, selected_count):
        return {
            "building_key": self.rows[index]["building_key"],
            "group": group,
            "selected_records": selected_count,
            "valid_records": selected_count,
            "center_inside_boundary": "t",
            "record_spread_m": "0",
            "representative_difference_m": "0",
            "candidate_sha256": hashlib.sha256(
                self.candidates.read_bytes()
            ).hexdigest(),
        }

    def write_geometry(self, rows):
        if rows:
            write_csv(self.geometry, rows)
        else:
            self.geometry.write_text(
                "building_key,group,selected_records,valid_records\n", encoding="utf-8"
            )
        self.geometry.with_suffix(".inputs.json").write_text(
            json.dumps(
                {
                    "candidate_sha256": hashlib.sha256(
                        self.candidates.read_bytes()
                    ).hexdigest(),
                    "geometry_sha256": hashlib.sha256(
                        self.geometry.read_bytes()
                    ).hexdigest(),
                }
            ),
            encoding="utf-8",
        )

    def test_rejects_geometry_from_different_candidate_file_with_same_keys(self):
        self.rows[0]["gis_all_count"] = "1"
        write_csv(self.candidates, self.rows)
        self.write_geometry([self.shape(0, "new_other_usage", 1)])

        self.rows[0].update(gis_all_count="3", gis_residential_count="2")
        write_csv(self.candidates, self.rows)
        result = self.run_summary()

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Candidate CSV SHA-256 mismatch", result.stderr)

    def test_legacy_option_rejects_geometry_with_an_inline_fingerprint(self):
        self.rows[0].update(gis_all_count="1", gis_residential_count="1")
        write_csv(self.candidates, self.rows)
        shape = self.shape(0, "new_residential", 1) | {"candidate_sha256": "0" * 64}
        write_csv(self.geometry, [shape])

        result = subprocess.run(
            [
                sys.executable,
                SCRIPTS / "07_summary.py",
                self.candidates,
                self.geometry,
                "--legacy-unverified",
            ],
            capture_output=True,
            check=False,
            text=True,
            encoding="utf-8",
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Geometry input metadata is missing", result.stderr)

    def test_rejects_header_only_geometry_after_input_provenance_changes(self):
        for row in self.rows:
            row["inputs_sha256"] = "original boundary fingerprint"
        write_csv(self.candidates, self.rows)
        self.write_geometry([])

        for row in self.rows:
            row["inputs_sha256"] = "updated boundary fingerprint"
        write_csv(self.candidates, self.rows)
        result = self.run_summary()

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Candidate CSV SHA-256 mismatch", result.stderr)

    def test_rejects_stale_geometry_selection_count_even_with_matching_hash(self):
        self.rows[0].update(gis_all_count="3", gis_residential_count="2")
        write_csv(self.candidates, self.rows)
        self.write_geometry([self.shape(0, "new_residential", 1)])
        result = self.run_summary()

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Geometry selection mismatch", result.stderr)

    def test_first_phase_deduplicates_oa_gis_and_basic_parcels(self):
        self.rows[0].update(existing_match="1", c_base_apt_ids="a")
        self.rows[1].update(
            gis_all_count="1", gis_residential_count="1", c_base_apt_ids="a"
        )
        self.rows[2].update(c_base_apt_ids="b", cd_filtered_apt_ids="b")
        self.rows[3].update(cd_filtered_apt_ids="c")
        self.rows[4].update(c_base_apt_ids="d|e")
        write_csv(self.candidates, self.rows)
        self.write_geometry([self.shape(1, "new_residential", 1)])
        result = self.run_summary()

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(
            "First phase (existing OA + residential GIS + C base) 3 ", result.stdout
        )


class InputTests(unittest.TestCase):
    def test_uses_first_normalized_id_in_production_page_order(self):
        from datetime import date

        from investigation_inputs import read_oa_snapshot
        from sari.data.snapshot import write_snapshot

        def page(apt_id, address):
            return json.dumps(
                {
                    "OpenAptInfo": {
                        "RESULT": {"CODE": "INFO-000"},
                        "list_total_count": 2,
                        "row": [{"APT_CD": apt_id, "APT_RDN_ADDR": address}],
                    }
                }
            ).encode("utf-8")

        with tempfile.TemporaryDirectory() as tmp:
            folder = write_snapshot(
                Path(tmp),
                "seoul-apt",
                date(2026, 12, 1),
                {
                    "page_2.json": page("APT1", "Road 202"),
                    "page_1.json": page(" APT1 ", "Road 101"),
                },
                source_url="fixture",
                base_date="2026-12-01",
                row_count=2,
            )
            _, keyed = read_oa_snapshot(folder)

        self.assertEqual(list(keyed), ["APT1"])
        self.assertEqual(keyed["APT1"]["APT_RDN_ADDR"], "Road 101")

    def test_refuses_mixed_oa_and_building_loads(self):
        from investigation_inputs import LOAD_UNITS, validate_load_units

        units = [
            {
                "source": source,
                "unit": unit,
                "snapshot": "boundary",
                "checksum": "new",
                "row_count": 1,
            }
            for source, unit in LOAD_UNITS
        ]
        for row in units:
            if row["source"] == "seoul-apt":
                row["snapshot"] = "raw/seoul-apt/2026-12-01"
            if row["source"] == "building":
                row["snapshot"] = "rent_stats 2025-10-01~2026-09-30; seoul-apt old"
        with self.assertRaisesRegex(ValueError, "DB load checksums do not match"):
            validate_load_units(units, Path("data/raw/seoul-apt/2026-12-01"))


class AddressEvidenceTests(unittest.TestCase):
    def test_requires_the_same_building_db_sources_as_candidate_generation(self):
        from investigation_inputs import metadata_sha256

        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            source = home / "Downloads" / "202610_건물DB_전체분"
            source.mkdir(parents=True)
            base, related = source / "build_seoul.txt", source / "jibun_seoul.txt"
            base.touch()
            related.touch()
            inputs = {
                "address_sources_sha256": {
                    base.name: hashlib.sha256(base.read_bytes()).hexdigest(),
                    related.name: hashlib.sha256(related.read_bytes()).hexdigest(),
                }
            }
            candidate = home / "candidates.csv"
            write_csv(
                candidate,
                [
                    {
                        "building_key": "1111110000100010000-apt",
                        "display_name": "fixture",
                        "existing_match": "0",
                        "gis_all_count": "0",
                        "gis_residential_count": "0",
                        "cd_filtered_apt_ids": "",
                        "inputs_sha256": metadata_sha256(inputs),
                    }
                ],
            )
            candidate.with_suffix(".inputs.json").write_text(
                json.dumps(
                    {
                        "candidate_sha256": hashlib.sha256(
                            candidate.read_bytes()
                        ).hexdigest(),
                        "inputs": inputs,
                    }
                ),
                encoding="utf-8",
            )
            entry = SCRIPTS / "08_juso_evidence.py"
            with (
                patch.object(Path, "home", return_value=home),
                patch.object(sys, "argv", [str(entry), str(candidate)]),
                patch("builtins.print"),
            ):
                runpy.run_path(entry, run_name="__main__")
                base.write_bytes(b"different content")
                with self.assertRaisesRegex(
                    ValueError, "Address source changed.*build_seoul"
                ):
                    runpy.run_path(entry, run_name="__main__")


if __name__ == "__main__":
    unittest.main()
