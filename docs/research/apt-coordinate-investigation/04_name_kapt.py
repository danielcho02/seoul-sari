import csv
import io
import json
import re
import subprocess
from collections import defaultdict, Counter
from pathlib import Path

from openpyxl import load_workbook
from sari.data.snapshot import read_snapshot


def query(sql):
    result = subprocess.run(
        [
            "docker", "exec", "-i",
            "-e", "PGCLIENTENCODING=UTF8",
            "-e", "PGOPTIONS=-c default_transaction_read_only=on",
            "sari-postgis-local",
            "psql", "-X", "-q",
            "-U", "postgres", "-d", "sari_dev",
            "-v", "ON_ERROR_STOP=1",
            "-c", f"COPY ({sql}) TO STDOUT WITH CSV HEADER"
        ],
        capture_output=True, check=True
    )
    return list(csv.DictReader(
        io.StringIO(result.stdout.decode("utf-8"))
    ))


def norm(value):
    return re.sub(r"\s+", "", str(value or "")).lower()


def name_key(value):
    return norm(value).removesuffix("\uc544\ud30c\ud2b8")


def date_key(value):
    return re.sub(r"[^0-9]", "", str(value or ""))[:8]


def road_key(gu, road):
    road = norm(road)
    for prefix in ("\uc11c\uc6b8\ud2b9\ubcc4\uc2dc", "\uc11c\uc6b8\uc2dc"):
        road = road.removeprefix(prefix)
    return road.removeprefix(norm(gu))


def oa_road(row):
    return row.get("APT_RDN_ADDR") or " ".join([
        str(row.get("RDN_ADDR") or ""),
        str(row.get("ROAD_DADDR") or "")
    ])


apt = query("""
    SELECT a.apt_cd, a.name, a.sgg_name, a.emd_name,
           a.beop_cd10, a.san, a.main_no, a.sub_no,
           a.status,
           EXISTS (
               SELECT 1
               FROM adm_beop_map bm
               JOIN adm_dong d USING (adm_cd10)
               WHERE bm.beop_cd10 = a.beop_cd10
                 AND ST_Intersects(d.geom, a.geom)
           ) AS inside_boundary
    FROM apt_complex a
""")

buildings = query("""
    SELECT building_key, beop_cd10, display_name,
           geom IS NOT NULL AS matched
    FROM building
    WHERE building_key LIKE '%-apt'
""")

apt_by_id = {a["apt_cd"]: a for a in apt}

missing_ids = {
    a["apt_cd"] for a in apt
    if a["status"] == "no_jibun"
    and a["beop_cd10"]
}

missing_buildings = {
    b["building_key"] for b in buildings
    if b["matched"] == "f"
}

valid_boundary = {
    a["apt_cd"] for a in apt
    if a["inside_boundary"] == "t"
}

_, files = read_snapshot(
    Path("data/raw/seoul-apt/2026-12-01")
)

oa = {
    row["APT_CD"]: row
    for raw in files.values()
    for row in json.loads(raw)["OpenAptInfo"]["row"]
}

downloads = Path.home() / "Downloads"

# E: K-APT code and legal address
xlsx = list(downloads.glob("20261127*.xlsx"))
assert len(xlsx) == 1

e_rows = defaultdict(list)
wb = load_workbook(
    xlsx[0], read_only=True, data_only=True
)

try:
    ws = wb.worksheets[0]
    ws.reset_dimensions()

    for row in ws.iter_rows(
        min_row=3, max_col=12, values_only=True
    ):
        if norm(row[0]) != "\uc11c\uc6b8\ud2b9\ubcc4\uc2dc":
            continue

        code = str(row[4] or "").strip()
        if code:
            e_rows[code].append(row)
finally:
    wb.close()


def address_pnu(address, a):
    parts = str(address or "").split()

    if len(parts) < 4:
        return None

    if (
        not parts[0].startswith("\uc11c\uc6b8")
        or parts[1] != a["sgg_name"]
        or parts[2] != a["emd_name"]
    ):
        return None

    lot = parts[3]
    if lot == "\uc0b0" and len(parts) > 4:
        lot += parts[4]

    match = re.fullmatch(
        r"(\uc0b0)?([0-9]{1,4})(?:-([0-9]{1,4}))?",
        lot.removesuffix("\ubc88\uc9c0")
    )

    if not match:
        return None

    main = int(match.group(2))
    sub = int(match.group(3) or 0)

    if main == 0:
        return None

    land_type = "2" if match.group(1) else "1"

    return (
        a["beop_cd10"].strip()
        + land_type
        + f"{main:04d}{sub:04d}"
    )


E = defaultdict(set)
E_strict = defaultdict(set)
control = Counter()
e_counts = Counter()

for apt_id, a in apt_by_id.items():
    if apt_id not in oa:
        continue

    rows = e_rows.get(apt_id, [])

    if apt_id in missing_ids and rows:
        e_counts["code_matched"] += 1

    if len(rows) != 1 or not a["beop_cd10"]:
        continue

    row = rows[0]
    pnu = address_pnu(row[7], a)

    if pnu is None:
        continue

    if a["status"] == "ok":
        old = (
            a["beop_cd10"].strip()
            + ("2" if a["san"] == "t" else "1")
            + f'{int(a["main_no"]):04d}'
            + f'{int(a["sub_no"]):04d}'
        )
        control["compared"] += 1
        control["same" if pnu == old else "different"] += 1

    if apt_id not in missing_ids:
        continue

    E[apt_id].add(pnu)

    original = oa[apt_id]

    road1 = road_key(
        a["sgg_name"], oa_road(original)
    )
    road2 = road_key(a["sgg_name"], row[9])

    date1 = date_key(original.get("USE_APRV_YMD"))
    date2 = date_key(row[11])

    same_road = bool(road1) and road1 == road2
    same_date = len(date1) == 8 and date1 == date2

    if same_road:
        e_counts["same_road"] += 1

    if same_date:
        e_counts["same_date"] += 1

    if same_road and same_date:
        E_strict[apt_id].add(pnu)


# B: unique normalized names in the same legal dong
apt_names = defaultdict(list)
building_names = defaultdict(list)

for a in apt:
    key = (
        a["beop_cd10"].strip(),
        name_key(a["name"])
    )
    if all(key):
        apt_names[key].append(a["apt_cd"])

for b in buildings:
    key = (
        b["beop_cd10"].strip(),
        name_key(b["display_name"])
    )
    if all(key):
        building_names[key].append(b["building_key"])

B = defaultdict(set)

for key, ids in apt_names.items():
    keys = building_names.get(key, [])

    if len(ids) == 1 and len(keys) == 1:
        apt_id = ids[0]

        if apt_id in missing_ids:
            B[apt_id].add(keys[0][:19])

def report(label, mapping):
    reverse = defaultdict(set)
    for aid, pnus in mapping.items():
        if aid not in valid_boundary or len(pnus) != 1:
            continue
        pnu = next(iter(pnus)) + "-apt"
        if pnu in missing_buildings:
            reverse[pnu].add(aid)
    count = sum(len(ids) == 1 for ids in reverse.values())
    print(label, count, f"{(len(buildings)-len(missing_buildings)+count)/len(buildings):.2%}")

print("E diagnostics:", dict(e_counts))
print("E known-jibun control:", dict(control))
report("B_name", B)
report("E_code_address", E)
report("E_code_address_road_date", E_strict)
