"""Direct address evidence for the 521 pre-geometry unresolved candidates."""
import re
import sys
import unicodedata
from pathlib import Path
from collections import defaultdict,Counter
from investigation_inputs import hashed_address_text, load_candidate_rows

if len(sys.argv) != 2:
    raise SystemExit("Pass the candidate CSV explicitly")
rows, inputs, _ = load_candidate_rows(Path(sys.argv[1]))
hashes = inputs["address_sources_sha256"]

def normalize_name(value):
    return re.sub(r'\s+','',unicodedata.normalize('NFKC',value or '')).lower().removesuffix('\uc544\ud30c\ud2b8')
def usage_codes(value):
    return {p.strip('\x00 \t\r\n') for p in value.split('|')}
def make_pnu(r):
    if not re.fullmatch(r'11[0-9]{8}',r[0]) or r[5] not in ('0','1') or not r[6].isdigit() or not r[7].isdigit():
        return None
    main,sub=int(r[6]),int(r[7])
    if not 1<=main<=9999 or not 0<=sub<=9999:
        return None
    return f'{r[0]}{int(r[5])+1}{main:04d}{sub:04d}'
groups=defaultdict(list)
for r in rows:
    cd={a for a in r['cd_filtered_apt_ids'].split('|') if a}
    if r['existing_match']=='1' or int(r['gis_residential_count'])>0 or len(cd)==1:
        continue
    groups['gis_other' if int(r['gis_all_count'])>0 else 'unmatched'].append(r)
targets={r['building_key'][:19] for group in groups.values() for r in group}
usage=Counter()
for r in groups['gis_other']:
    codes=usage_codes(r['gis_usage_codes'])
    usage['unknown_only' if codes=={''} else 'unknown_and_other' if '' in codes else 'known_other_only']+=1
source=Path.home()/'Downloads'/'202610_\uac74\ubb3cDB_\uc804\uccb4\ubd84'
direct,related,road_records=defaultdict(list),defaultdict(set),defaultdict(list)
with hashed_address_text(source / "jibun_seoul.txt", expected_digest=hashes["jibun_seoul.txt"]) as (f, _):
    for line in f:
        r=line.rstrip('\r\n').split('|'); assert len(r)==14
        pnu=make_pnu(r)
        if pnu in targets and r[9]=='0':
            related[pnu].add((r[8],r[9],int(r[10]),int(r[11])))
related_keys={key for keys in related.values() for key in keys}
with hashed_address_text(source / "build_seoul.txt", expected_digest=hashes["build_seoul.txt"]) as (f, _):
    for line in f:
        r=line.rstrip('\r\n').split('|'); assert len(r)==31
        if r[10]!='0': continue
        pnu=make_pnu(r); key=(r[8],r[10],int(r[11]),int(r[12]))
        if pnu not in targets and key not in related_keys: continue
        record={'names':{normalize_name(r[13]),normalize_name(r[25])}-{''},'residential':r[26]=='1'}
        if pnu in targets: direct[pnu].append(record)
        if key in related_keys: road_records[key].append(record)
print('Target buildings:',len(targets))
print('Corrected GIS usage:',dict(usage))
for label,group in groups.items():
    result=Counter()
    for r in group:
        pnu=r['building_key'][:19]; name=normalize_name(r['display_name'])
        base=direct.get(pnu,[])
        extra=[record for key in related.get(pnu,set()) for record in road_records.get(key,[])]
        result['total']+=1
        result['direct_pnu']+=bool(base)
        result['direct_residential']+=any(x['residential'] for x in base)
        result['direct_name_match']+=bool(name) and any(name in x['names'] for x in base)
        result['direct_residential_and_name']+=bool(name) and any(x['residential'] and name in x['names'] for x in base)
        result['related_address']+=bool(extra)
        result['related_residential_and_name']+=bool(name) and any(x['residential'] and name in x['names'] for x in extra)
        result['no_juso_evidence']+=not base and not extra
    print('\nGroup:',label)
    for k,v in sorted(result.items()): print(k,v)
