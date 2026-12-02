import csv
import io
import json
import re
import subprocess
import struct
import zipfile
from datetime import datetime
from pathlib import Path
from collections import defaultdict, Counter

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
        capture_output=True,
        check=True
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
    road = re.sub(r"\s*\([^)]*\)\s*$", "", str(road or "").strip())
    road = norm(road)
    for prefix in ("\uc11c\uc6b8\ud2b9\ubcc4\uc2dc", "\uc11c\uc6b8\uc2dc"):
        road = road.removeprefix(prefix)
    return road.removeprefix(norm(gu))


def make_pnu(beop, mountain, main, sub):
    if not re.fullmatch(r"11[0-9]{8}", beop):
        return None

    if mountain not in ("0", "1"):
        return None

    if not str(main).isdigit() or not str(sub).isdigit():
        return None

    main, sub = int(main), int(sub)

    if not 1 <= main <= 9999 or not 0 <= sub <= 9999:
        return None

    return f"{beop}{int(mountain)+1}{main:04d}{sub:04d}"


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

eligible = {
    a["apt_cd"]
    for a in apt
    if a["status"] in ("ok", "no_jibun")
    and a["inside_boundary"] == "t"
    and a["beop_cd10"]
}

missing = {b["building_key"][:19] for b in buildings if b["matched"] == "f"}
existing = {b["building_key"][:19] for b in buildings if b["matched"] == "t"}
targets = existing | missing
assert len(targets) == len(buildings)

_, files = read_snapshot(
    Path("data/raw/seoul-apt/2026-12-01")
)

oa = {
    row["APT_CD"]: row
    for raw in files.values()
    for row in json.loads(raw)["OpenAptInfo"]["row"]
}

downloads = Path.home() / "Downloads"

# C: normalize road addresses
oa_by_road = defaultdict(set)
oa_road_keys = {}

for apt_id, row in oa.items():
    gu = str(row.get("SGG_ADDR") or "").strip()

    road = str(row.get("APT_RDN_ADDR") or "").strip()

    if not road:
        road = " ".join([
            str(row.get("RDN_ADDR") or ""),
            str(row.get("ROAD_DADDR") or "")
        ])

    road = re.sub(r"\s*\([^)]*\)\s*$", "", road)

    key = road_key(gu, road)

    if gu and key:
        oa_by_road[(gu, key)].add(apt_id)
        oa_road_keys[apt_id] = (gu, key)


def find_file(name):
    paths = list(downloads.rglob(name))
    assert len(paths) == 1, (name, len(paths))
    return paths[0]


base_path = find_file("build_seoul.txt")
related_path = find_file("jibun_seoul.txt")

# road address -> official composite key
road_to_keys = defaultdict(set)

# official composite key -> PNU
base_pnus = defaultdict(set)
related_pnus = defaultdict(set)

base_rows = 0
related_rows = 0

with base_path.open(encoding="cp949") as f:
    for line in f:
        r = line.rstrip("\r\n").split("|")

        if len(r) != 31:
            raise ValueError("Unexpected build row width")

        base_rows += 1

        # Above-ground, multi-unit residential buildings only.
        if r[10] != "0" or r[26] != "1":
            continue

        main, sub = int(r[11]), int(r[12])

        number = str(main)
        if sub:
            number += f"-{sub}"

        address = (
            r[2].strip(),
            road_key(r[2], r[9] + " " + number)
        )

        if address not in oa_by_road:
            continue

        official_key = (r[8], r[10], main, sub)

        road_to_keys[address].add(official_key)

        pnu = make_pnu(r[0], r[5], r[6], r[7])

        if pnu:
            base_pnus[official_key].add(pnu)


with related_path.open(encoding="cp949") as f:
    for line in f:
        r = line.rstrip("\r\n").split("|")

        if len(r) != 14:
            raise ValueError("Unexpected related row width")

        related_rows += 1

        official_key = (
            r[8], r[9], int(r[10]), int(r[11])
        )

        if official_key not in base_pnus:
            continue

        pnu = make_pnu(r[0], r[5], r[6], r[7])

        if pnu:
            related_pnus[official_key].add(pnu)


C_base = defaultdict(set)
C_related = defaultdict(set)
c_counts = Counter()

for apt_id in eligible:
    address = oa_road_keys.get(apt_id)

    if not address:
        continue

    c_counts["has_road"] += 1

    keys = road_to_keys.get(address, set())

    if not keys:
        continue

    c_counts["address_matched"] += 1

    if len(oa_by_road[address]) != 1:
        c_counts["duplicate_oa_address"] += 1
        continue

    if len(keys) != 1:
        c_counts["ambiguous_road_code"] += 1
        continue

    key = next(iter(keys))
    beop = apt_by_id[apt_id]["beop_cd10"].strip()

    C_base[apt_id].update(
        p for p in base_pnus[key]
        if p.startswith(beop)
    )

    C_related[apt_id].update(
        p for p in related_pnus[key]
        if p.startswith(beop)
    )


C = defaultdict(set)
for aid in eligible:
    C[aid].update(C_base.get(aid, set()) | C_related.get(aid, set()))

# D: reconstruct the parcel identifier from the address, not the truncated sublot.
D = defaultdict(set)
d_evidence = defaultdict(set)
d_diag = Counter()
reb = list(downloads.glob('*20260831.csv'))
assert len(reb) == 1
with reb[0].open(encoding='cp949', newline='') as f:
    reader = csv.reader(f)
    next(reader)
    for r in reader:
        assert len(r) == 11
        if r[6].strip() != '1':
            continue
        parts = r[2].strip().split(maxsplit=3)
        if len(parts) != 4:
            continue
        city, gu, dong, lot = parts
        if not city.startswith('\uc11c\uc6b8'):
            continue
        d_diag['seoul_apartment_rows'] += 1
        match = re.fullmatch(r'(\uc0b0)?\s*([0-9]{1,4})(?:\s*-\s*([0-9]{1,4}))?\s*(?:\ubc88\uc9c0)?', lot)
        if not match:
            d_diag['unparsed_address'] += 1
            continue
        address = (gu, road_key(gu, r[10]))
        if not address[1]:
            continue
        for aid in oa_by_road.get(address, set()):
            if aid not in eligible:
                continue
            a = apt_by_id[aid]
            if a['sgg_name'] != gu or a['emd_name'] != dong:
                continue
            beop = a['beop_cd10'].strip()
            original = r[1].strip()
            if original[:10] != beop:
                d_diag['beop_conflict'] += 1
                continue
            date1, date2 = date_key(oa[aid].get('USE_APRV_YMD')), date_key(r[9])
            if len(date1) != 8 or date1 != date2:
                continue
            pnu = make_pnu(beop, '1' if match.group(1) else '0', match.group(2), match.group(3) or '0')
            if not pnu:
                continue
            D[aid].add(pnu)
            d_evidence[(aid,pnu)].add((original,r[2].strip()))
            d_diag['pnu_unchanged' if original == pnu else 'pnu_corrected'] += 1

# GIS DBF attributes, streamed directly from the archive.
gis_all = Counter()
gis_res = Counter()
gis_usage = defaultdict(set)
with zipfile.ZipFile(find_file('AL_D010_11_20261109.zip')) as archive:
    dbfs = [n for n in archive.namelist() if n.lower().endswith('.dbf')]
    assert len(dbfs) == 1
    with archive.open(dbfs[0]) as f:
        count, hsize, rsize = struct.unpack_from('<IHH', f.read(32), 4)
        descriptors = f.read(hsize-32)
        fields, offset = {}, 1
        for i in range(0,len(descriptors),32):
            d = descriptors[i:i+32]
            if d[0] == 13:
                break
            name = d[:11].split(b'\0')[0].decode('ascii')
            fields[name] = (offset, offset+d[16])
            offset += d[16]
        assert offset == rsize and {'A2','A3','A8'} <= fields.keys()
        def value(record, field):
            s,e = fields[field]
            return record[s:e].decode('cp949').strip('\x00 \t\r\n')
        for start in range(0,count,4096):
            size = min(4096,count-start)
            batch = f.read(size*rsize)
            assert len(batch) == size*rsize
            for i in range(size):
                record = batch[i*rsize:(i+1)*rsize]
                if record[0] == 42:
                    continue
                pnu = value(record,'A2')
                if pnu not in targets or value(record,'A3') != pnu[:10]:
                    continue
                usage = value(record,'A8')
                gis_all[pnu] += 1
                gis_usage[pnu].add(usage)
                if usage == '02000':
                    gis_res[pnu] += 1

# Same candidate-set logic as the corrected local investigation.
def reverse_mapping(mapping):
    result = defaultdict(set)
    for aid,pnus in mapping.items():
        for pnu in pnus:
            result[pnu].add(aid)
    return result

c_base_map = reverse_mapping(C_base)
c_map = reverse_mapping(C)
D_single = {aid:pnus for aid,pnus in D.items() if len(pnus)==1}
d_map = reverse_mapping(D_single)
conflicts = {aid for aid,pnus in D.items() if C.get(aid) and not pnus.issubset(C[aid])}
CD = defaultdict(set)
for method in (C,D_single):
    for aid,pnus in method.items():
        if aid not in conflicts:
            CD[aid].update(pnus)
cd_map = reverse_mapping(CD)
def single_source(mapping):
    return {p for p,ids in mapping.items() if len(ids)==1 and p in missing}
g_all,g_res = set(gis_all)&missing,set(gis_res)&missing
c_base,c,d,cd = map(single_source,(c_base_map,c_map,d_map,cd_map))
print('Corrected D diagnostics:',dict(d_diag))
print('D complexes:',len(D))
print('D multi-PNU complexes:',sum(len(p)>1 for p in D.values()))
print('C vs corrected D conflicts:',len(conflicts))
other = g_all-g_res
print('GIS non-02000 new candidates:',len(other))
print('Unknown only:',sum(gis_usage[p]=={''} for p in other))
print('Unknown and other:',sum('' in gis_usage[p] and len(gis_usage[p])>1 for p in other))
print('Known other only:',sum('' not in gis_usage[p] for p in other))
for label, subset in [('GIS residential',g_res),('GIS all',g_all),('C base',c_base),('C base + related',c),('D corrected',d),('GIS residential + C',g_res|c),('GIS all + C',g_all|c),('GIS residential + conflict-filtered CD',g_res|cd),('GIS all + conflict-filtered CD',g_all|cd),('Optimistic GIS residential + C + D',g_res|c|d),('Optimistic GIS all + C + D',g_all|c|d)]:
    total = len(existing|subset)
    print(label,len(subset),total,f'{total/len(targets):.2%}')
out = Path('data/derived/apt-match-investigation')
out.mkdir(parents=True,exist_ok=True)
output = out / f"gis-c-d-candidates-{datetime.now():%Y%m%d-%H%M%S}.csv"
with output.open('x',encoding='utf-8-sig',newline='') as f:
    writer=csv.writer(f)
    writer.writerow(['building_key','display_name','existing_match','gis_all_count','gis_residential_count','gis_usage_codes','c_base_apt_ids','c_apt_ids','d_apt_ids','cd_filtered_apt_ids','d_original_pnu_address_evidence'])
    for b in sorted(buildings,key=lambda b:b['building_key']):
        p=b['building_key'][:19]
        evidence=[{'apt_id':aid,'original_pnu':original,'address':address} for aid in sorted(d_map.get(p,set())) for original,address in sorted(d_evidence.get((aid,p),set()))]
        writer.writerow([b['building_key'],b['display_name'],int(p in existing),gis_all[p],gis_res[p],'|'.join(sorted(gis_usage[p])),'|'.join(sorted(c_base_map.get(p,set()))),'|'.join(sorted(c_map.get(p,set()))),'|'.join(sorted(d_map.get(p,set()))),'|'.join(sorted(cd_map.get(p,set()))),json.dumps(evidence,ensure_ascii=False)])
print('Candidate CSV:',output)
