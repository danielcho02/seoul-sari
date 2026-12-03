"""Read the same OA records and database snapshot metadata for both address experiments."""

import json
import subprocess

from sari.data.adm_dong import BASE_DATE
from sari.data.apartments import SOURCE, read_apt_pages
from sari.data.snapshot import read_snapshot

LOAD_UNITS = {
    ("seoul-apt", "all"),
    ("building", "아파트"),
    ("admdongkor", BASE_DATE),
    ("kikmix", BASE_DATE),
}

LOAD_UNITS_SQL = f"""
SELECT source, unit, snapshot, checksum, row_count
FROM load_unit
WHERE (source, unit) IN (
    ('seoul-apt', 'all'), ('building', '아파트'),
    ('admdongkor', '{BASE_DATE}'), ('kikmix', '{BASE_DATE}')
)
ORDER BY source, unit
"""

ADDRESS_INPUTS_SQL = f"""
SELECT json_build_object(
    'apartments', COALESCE((
        SELECT json_agg(apt)
        FROM (
            SELECT a.apt_cd, a.name, a.sgg_name, a.emd_name,
                   COALESCE(a.beop_cd10::text, '') AS beop_cd10,
                   a.san, a.main_no, a.sub_no, a.status,
                   EXISTS (
                       SELECT 1 FROM adm_beop_map bm
                       JOIN adm_dong d USING (adm_cd10)
                       WHERE bm.beop_cd10 = a.beop_cd10
                         AND ST_Intersects(d.geom, a.geom)
                   ) AS inside_boundary
            FROM apt_complex a
        ) apt
    ), '[]'),
    'buildings', COALESCE((
        SELECT json_agg(b)
        FROM (
            SELECT building_key, beop_cd10, display_name, geom IS NOT NULL AS matched
            FROM building WHERE housing_type = '아파트'
        ) b
    ), '[]'),
    'load_units', (SELECT json_agg(u ORDER BY u.source, u.unit) FROM ({LOAD_UNITS_SQL}) u)
);
"""


def read_oa_snapshot(folder):
    manifest, files = read_snapshot(folder)
    if manifest["source"] != SOURCE:
        raise ValueError(f"Unexpected OA source: {manifest['source']}")
    rows = read_apt_pages(files)
    if not rows or len(rows) != manifest["row_count"]:
        raise ValueError("OA page rows do not match the manifest")
    by_id = {}
    for row in rows:
        apt_id = "" if row["APT_CD"] is None else str(row["APT_CD"]).strip()
        by_id.setdefault(apt_id, row)
    return manifest, by_id


def validate_load_units(load_units, folder):
    units = {(row["source"], row["unit"]): row for row in load_units or []}
    if LOAD_UNITS - units.keys():
        raise ValueError(
            f"Missing DB load metadata: {sorted(LOAD_UNITS - units.keys())}"
        )
    apt = units["seoul-apt", "all"]
    building = units["building", "아파트"]
    expected_snapshot = "/".join(folder.resolve().parts[-3:])
    if apt["snapshot"] != expected_snapshot:
        raise ValueError(
            f"OA DB snapshot {apt['snapshot']} does not match {expected_snapshot}"
        )
    if not building["snapshot"].endswith(f"; seoul-apt {apt['checksum']}"):
        raise ValueError("Building and OA DB load checksums do not match")
    return apt["row_count"], building["row_count"]


def read_address_inputs(folder):
    manifest, oa = read_oa_snapshot(folder)
    result = subprocess.run(
        [
            "docker",
            "exec",
            "-i",
            "-e",
            "PGCLIENTENCODING=UTF8",
            "-e",
            "PGOPTIONS=-c default_transaction_read_only=on",
            "sari-postgis-local",
            "psql",
            "-X",
            "-qAt",
            "-U",
            "postgres",
            "-d",
            "sari_dev",
            "-v",
            "ON_ERROR_STOP=1",
            "-f",
            "-",
        ],
        input=ADDRESS_INPUTS_SQL.encode("utf-8"),
        capture_output=True,
        check=False,
    )
    if result.returncode:
        raise RuntimeError(result.stderr.decode("utf-8", errors="replace").strip())
    data = json.loads(result.stdout)
    apt_count, building_count = validate_load_units(data["load_units"], folder)
    if len(data["apartments"]) != apt_count or len(data["buildings"]) != building_count:
        raise ValueError(
            "Apt or building DB row count does not match its load metadata"
        )
    if set(oa) != {row["apt_cd"] for row in data["apartments"]}:
        raise ValueError("OA apartment IDs do not match the DB snapshot")
    data["oa"] = oa
    data["oa_manifest_files"] = manifest["files"]
    return data
