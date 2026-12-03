"""Synthetic regressions for the local apartment coordinate investigation."""
import csv
import hashlib
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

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
            "candidate_sha256": hashlib.sha256(self.candidates.read_bytes()).hexdigest(),
        }

    def test_rejects_geometry_from_different_candidate_file_with_same_keys(self):
        self.rows[0]["gis_all_count"] = "1"
        write_csv(self.candidates, self.rows)
        write_csv(self.geometry, [self.shape(0, "new_other_usage", 1)])

        self.rows[0].update(gis_all_count="3", gis_residential_count="2")
        write_csv(self.candidates, self.rows)
        result = self.run_summary()

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Candidate CSV SHA-256 mismatch", result.stderr)

    def test_rejects_stale_geometry_selection_count_even_with_matching_hash(self):
        self.rows[0].update(gis_all_count="3", gis_residential_count="2")
        write_csv(self.candidates, self.rows)
        write_csv(self.geometry, [self.shape(0, "new_residential", 1)])
        result = self.run_summary()

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Geometry selection mismatch", result.stderr)

    def test_first_phase_deduplicates_oa_gis_and_basic_parcels(self):
        self.rows[0].update(existing_match="1", c_base_apt_ids="a")
        self.rows[1].update(gis_all_count="1", gis_residential_count="1", c_base_apt_ids="a")
        self.rows[2].update(c_base_apt_ids="b", cd_filtered_apt_ids="b")
        self.rows[3].update(cd_filtered_apt_ids="c")
        self.rows[4].update(c_base_apt_ids="d|e")
        write_csv(self.candidates, self.rows)
        write_csv(self.geometry, [self.shape(1, "new_residential", 1)])
        result = self.run_summary()

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("First phase (existing OA + residential GIS + C base) 3 ", result.stdout)


if __name__ == "__main__":
    unittest.main()

