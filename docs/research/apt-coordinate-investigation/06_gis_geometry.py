"""Read-only GIS geometry research; run from backend with a candidate CSV argument."""
import csv
import hashlib
import io
import json
import math
import struct
import sys
import zipfile
import subprocess
from pathlib import Path
from datetime import datetime
from collections import Counter, defaultdict

from investigation_inputs import LOAD_UNITS_SQL, gis_zip_sha256, metadata_sha256

folder = Path('data/derived/apt-match-investigation')
if len(sys.argv) != 2:
    raise SystemExit('Pass the candidate CSV explicitly')
source = Path(sys.argv[1])
candidate_bytes = source.read_bytes()
candidate_sha256 = hashlib.sha256(candidate_bytes).hexdigest()
with source.with_suffix(".inputs.json").open(encoding="utf-8") as stream:
    input_metadata = json.load(stream)
if input_metadata["candidate_sha256"] != candidate_sha256:
    raise ValueError("Candidate CSV SHA-256 does not match its input metadata")
candidates = list(csv.DictReader(io.StringIO(candidate_bytes.decode('utf-8-sig'), newline='')))
if not candidates or len({r['building_key'] for r in candidates}) != len(candidates):
    raise ValueError('Empty candidates or duplicate building keys')
inputs = input_metadata["inputs"]
if {row["inputs_sha256"] for row in candidates} != {metadata_sha256(inputs)}:
    raise ValueError("Candidate inputs do not match the provenance JSON")
targets = {r['building_key'][:19]: r for r in candidates if int(r['gis_all_count'])>0}
paths = list((Path.home()/'Downloads').rglob('AL_D010_11_20261109.zip'))
assert len(paths)==1
diagnostics, selected, parsed = Counter(),Counter(),Counter()
values=[]

def polygon_linework(data):
    if len(data)<44 or struct.unpack_from('<i',data,0)[0]!=5:
        return None
    n_parts,n_points=struct.unpack_from('<ii',data,36)
    if n_parts<1 or n_points<4:
        return None
    point_offset=44+4*n_parts
    if len(data)!=point_offset+16*n_points:
        return None
    parts=list(struct.unpack_from(f'<{n_parts}i',data,44))
    if parts[0]!=0 or parts!=sorted(set(parts)) or parts[-1]>=n_points:
        return None
    parts.append(n_points)
    rings=[]
    for start,end in zip(parts,parts[1:]):
        if end-start<4:
            return None
        raw=data[point_offset+start*16:point_offset+end*16]
        if raw[:16]!=raw[-16:] or not all(math.isfinite(v) for pair in struct.iter_unpack('<dd',raw) for v in pair):
            return None
        rings.append(struct.pack('<BII',1,2,end-start)+raw)
    return (struct.pack('<BII',1,5,len(rings))+b''.join(rings)).hex()

with paths[0].open("rb") as gis_file:
    if gis_zip_sha256(gis_file) != inputs["gis_archive_sha256"]:
        raise ValueError("GIS archive changed since the candidate CSV was generated")
    with zipfile.ZipFile(gis_file) as archive:
        def member(suffix):
            names=[n for n in archive.namelist() if n.lower().endswith(suffix)]
            assert len(names)==1
            return names[0]
        assert 'AUTHORITY["EPSG","5186"]' in archive.read(member('.prj')).decode('ascii')
        with archive.open(member('.dbf')) as dbf, archive.open(member('.shp')) as shp:
            count,hsize,rsize=struct.unpack_from('<IHH',dbf.read(32),4)
            descriptors=dbf.read(hsize-32)
            fields,offset={},1
            for i in range(0,len(descriptors),32):
                d=descriptors[i:i+32]
                if d[0]==13:
                    break
                name=d[:11].split(b'\0')[0].decode('ascii')
                fields[name]=(offset,offset+d[16]); offset+=d[16]
            assert offset==rsize
            def value(record,field):
                s,e=fields[field]
                return record[s:e].decode('cp949').strip('\x00 \t\r\n')
            assert struct.unpack_from('<i',shp.read(100),32)[0]==5
            for start in range(0,count,4096):
                size=min(4096,count-start)
                batch=dbf.read(size*rsize)
                assert len(batch)==size*rsize
                for i in range(size):
                    record=batch[i*rsize:(i+1)*rsize]
                    shape_id,words=struct.unpack('>ii',shp.read(8))
                    assert shape_id==start+i+1 and words>0
                    shape=shp.read(words*2)
                    assert len(shape)==words*2
                    diagnostics['read']+=1
                    if record[0]==42:
                        continue
                    pnu=value(record,'A2')
                    if pnu not in targets or value(record,'A3')!=pnu[:10]:
                        continue
                    target=targets[pnu]
                    if int(target['gis_residential_count'])>0 and value(record,'A8')!='02000':
                        continue
                    selected[pnu]+=1
                    wkb=polygon_linework(shape)
                    if wkb is None:
                        diagnostics['unparsed_shape']+=1
                        continue
                    parsed[pnu]+=1
                    # Values consist only of a validated numeric PNU, integer ID and hex WKB.
                    assert len(pnu)==19 and pnu.isascii() and pnu.isdigit()
                    values.append(f"('{pnu}',{shape_id},'{wkb}')")
            assert not shp.read(1), 'Extra SHP records'
for pnu,target in targets.items():
    assert selected[pnu]==(int(target['gis_residential_count']) or int(target['gis_all_count'])),pnu
print('GIS target PNUs:',len(targets))
print('Selected shape records:',sum(selected.values()))
print('Parsed shape records:',sum(parsed.values()))
print('Shape diagnostics:',dict(diagnostics))
if not values:
    values.append("(NULL::text,NULL::integer,NULL::text)")
sql = (
    "BEGIN TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY;\n"
    f"SELECT jsonb_agg(to_jsonb(u) ORDER BY u.source, u.unit) FROM ({LOAD_UNITS_SQL}) u;\n"
    + '''COPY (
WITH raw(pnu, shape_id, wkb) AS (VALUES
'''+',\n'.join(values)+'''
), areas AS MATERIALIZED (
    SELECT pnu, shape_id, ST_BuildArea(ST_GeomFromWKB(decode(wkb,'hex'),5186)) AS geom FROM raw WHERE pnu IS NOT NULL
), valid AS MATERIALIZED (
    SELECT pnu,shape_id,geom FROM areas WHERE geom IS NOT NULL AND NOT ST_IsEmpty(geom)
      AND ST_IsValid(geom) AND ST_Area(geom)>0
), grouped AS (
    SELECT pnu,count(*) AS valid_records,ST_Collect(geom) AS footprint,
        ST_Centroid(ST_Collect(geom)) AS center,ST_Collect(ST_PointOnSurface(geom)) AS points
    FROM valid GROUP BY pnu
), polygons AS (
    SELECT v.pnu,v.shape_id,d.path,d.geom FROM valid v CROSS JOIN LATERAL ST_Dump(v.geom) d
), largest AS (
    SELECT DISTINCT ON (pnu) pnu, ST_PointOnSurface(geom) AS point FROM polygons
    ORDER BY pnu,ST_Area(geom) DESC,shape_id,path
), measured AS (
    SELECT g.*,l.point,b.geom AS old_geom,b.beop_cd10 FROM grouped g JOIN largest l USING(pnu)
    JOIN building b ON b.building_key=g.pnu||'-apt'
)
SELECT m.pnu,m.valid_records,
    ST_X(ST_Transform(m.center,4326)) AS center_lon,ST_Y(ST_Transform(m.center,4326)) AS center_lat,
    ST_X(ST_Transform(m.point,4326)) AS point_lon,ST_Y(ST_Transform(m.point,4326)) AS point_lat,
    ST_MaxDistance(m.points,m.points) AS record_spread_m,
    ST_MaxDistance(m.point,m.footprint) AS footprint_radius_m,
    ST_Distance(m.center,m.point) AS representative_difference_m,
    ST_Distance(m.center,ST_Transform(m.old_geom,5186)) AS old_center_distance_m,
    ST_Distance(m.point,ST_Transform(m.old_geom,5186)) AS old_point_distance_m,
    ST_Distance(m.footprint,ST_Transform(m.old_geom,5186)) AS old_footprint_distance_m,
    EXISTS(SELECT 1 FROM adm_beop_map bm JOIN adm_dong d USING(adm_cd10)
        WHERE bm.beop_cd10=m.beop_cd10 AND ST_Intersects(d.geom,ST_Transform(m.center,4326))) AS center_inside_boundary,
    EXISTS(SELECT 1 FROM adm_beop_map bm JOIN adm_dong d USING(adm_cd10)
        WHERE bm.beop_cd10=m.beop_cd10 AND ST_Intersects(d.geom,ST_Transform(m.point,4326))) AS point_inside_boundary
FROM measured m ORDER BY m.pnu
) TO STDOUT WITH CSV HEADER;
COMMIT;'''
)
result=subprocess.run(['docker','exec','-i','-e','PGCLIENTENCODING=UTF8','-e','PGOPTIONS=-c default_transaction_read_only=on','sari-postgis-local','psql','-X','-qAt','-U','postgres','-d','sari_dev','-v','ON_ERROR_STOP=1','-f','-'],input=sql.encode('utf-8'),capture_output=True)
if result.returncode:
    print(result.stderr.decode('utf-8',errors='replace'))
    raise RuntimeError('PostGIS geometry analysis failed')
load_metadata, _, geometry_csv = result.stdout.decode("utf-8").partition("\n")
if not load_metadata or json.loads(load_metadata) != inputs["load_units"]:
    raise ValueError("DB load metadata changed since the candidate CSV was generated")
reader = csv.DictReader(io.StringIO(geometry_csv, newline=""))
geometry_fields=reader.fieldnames
assert geometry_fields
measured={r['pnu']:r for r in reader}
groups=defaultdict(list)
output=folder/f"gis-geometry-quality-{datetime.now():%Y%m%d-%H%M%S}.csv"
with output.open('x',encoding='utf-8-sig',newline='') as f:
    writer=csv.DictWriter(f,fieldnames=['building_key','display_name','group','selected_records','parsed_records',*geometry_fields])
    writer.writeheader()
    for pnu,target in targets.items():
        residential=int(target['gis_residential_count'])>0
        group='existing_oa' if target['existing_match']=='1' else 'new_residential' if residential else 'new_other_usage'
        row={'building_key':target['building_key'],'display_name':target['display_name'],'group':group,'selected_records':selected[pnu],'parsed_records':parsed[pnu],'pnu':pnu,**measured.get(pnu,{})}
        groups[group].append(row); writer.writerow(row)

with output.with_suffix(".inputs.json").open("x", encoding="utf-8") as stream:
    json.dump(
        {
            "candidate_sha256": candidate_sha256,
            "geometry_sha256": hashlib.sha256(output.read_bytes()).hexdigest(),
        },
        stream,
        indent=2,
    )
    stream.write("\n")


def distribution(rows,field):
    vals=sorted(float(r[field]) for r in rows if r.get(field) not in ('',None))
    if vals:
        print(field,{'n':len(vals),'within_25m':sum(v<=25 for v in vals),'within_50m':sum(v<=50 for v in vals),'within_100m':sum(v<=100 for v in vals),'over_200m':sum(v>200 for v in vals),'p50':round(vals[(len(vals)-1)//2],2),'p95':round(vals[math.ceil(len(vals)*.95)-1],2),'max':round(vals[-1],2)})
for group,rows in groups.items():
    valid=[r for r in rows if int(r.get('valid_records') or 0)==r['selected_records']]
    print('\nGroup:',group,'Total:',len(rows),'All selected records valid:',len(valid),'Missing or invalid geometry:',len(rows)-len(valid))
    for method in ('center','point'):
        print('Valid +',method,'inside boundary:',sum(r.get(method+'_inside_boundary')=='t' for r in valid))
    for field in ('record_spread_m','footprint_radius_m','representative_difference_m','old_center_distance_m','old_point_distance_m','old_footprint_distance_m'):
        distribution(valid,field)
print('Geometry quality CSV:',output)
