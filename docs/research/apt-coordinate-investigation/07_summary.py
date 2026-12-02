"""Aggregate local candidate and geometry CSVs; no DB or network access."""
import csv
import sys
from pathlib import Path
from collections import Counter
folder=Path('data/derived/apt-match-investigation')
assert len(sys.argv)==3, 'Pass candidate CSV and matching geometry CSV explicitly'
def read(path):
    with Path(path).open(encoding='utf-8-sig',newline='') as f:
        return list(csv.DictReader(f))
candidates=read(sys.argv[1]); geometry_rows=read(sys.argv[2])
geometry={r['building_key']:r for r in geometry_rows}
assert len(candidates)==3130 and len({r['building_key'] for r in candidates})==3130
assert len(geometry)==len(geometry_rows)
assert set(geometry)=={r['building_key'] for r in candidates if int(r['gis_all_count'])>0}
counts,flags,usage=Counter(),Counter(),Counter()
for r in candidates:
    g=geometry.get(r['building_key'],{})
    if r['existing_match']=='1':
        counts['existing']+=1; continue
    valid=(int(g.get('selected_records') or 0)>0 and int(g.get('valid_records') or 0)==int(g.get('selected_records') or 0) and g.get('center_inside_boundary')=='t')
    residential=int(r['gis_residential_count'])>0
    cd=len({a for a in r['cd_filtered_apt_ids'].split('|') if a})==1
    if not residential and not cd and int(r['gis_all_count'])>0:
        codes={p.strip('\x00 \t\r\n') for p in r['gis_usage_codes'].split('|')}
        usage['unknown_only' if codes=={''} else 'unknown_and_other' if '' in codes else 'known_other_only']+=1
    if valid and residential:
        counts['gis_residential']+=1
        if float(g['record_spread_m'])>200:
            flags['residential_spread_over_200m']+=1
        if float(g['representative_difference_m'])>50:
            flags['representative_difference_over_50m']+=1
    elif cd:
        counts['cd_fallback']+=1
    elif valid and not residential:
        counts['gis_other_pending']+=1
    else:
        counts['unmatched']+=1
assert sum(counts.values())==3130
for k,v in counts.items(): print(k,v)
print('Review flags:',dict(flags))
print('Pre-geometry other-only usage:',dict(usage))
base=counts['existing']+counts['gis_residential']+counts['cd_fallback']
for label,n in [('Geometry-filtered residential + CD',base),('Including pending GIS other usage',base+counts['gis_other_pending'])]:
    print(label,n,'Projected coverage:',f'{n/3130:.2%}','Short of 95%:',max(0,2974-n))
