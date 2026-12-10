"""Verify de-identified expert ratings and chunk provenance; Python stdlib only.
Run: python verify_export.py
"""
from pathlib import Path
import json, hashlib, collections
P=Path(__file__).resolve().parent
read=lambda n:json.loads((P/n).read_text(encoding='utf-8'))
ratings=read('ratings_extracted.json');mapping=read('variant_mapping.json')
originals=read('restored_materials.json');chunks=read('submitted_chunks.json')
assert len(mapping)==204 and len(ratings['A'])==len(ratings['B'])==68
agree=0
for a,b in zip(ratings['A'],ratings['B']):
 assert (a['case'],a['requirement'])==(b['case'],b['requirement'])
 assert all(a['reasons']) and all(b['reasons'])
 agree+=sum(x==y for x,y in zip(a['labels'],b['labels']))
for key,text in originals.items():
 rows=chunks[key];declared=next(r['declared_sha256'] for r in rows if r['declared_sha256'])
 assert hashlib.sha256(text.encode()).hexdigest()==declared,key
 for r in rows:
  lo,hi=map(int,r['range'].split('-'));part=text[lo-1:hi]
  assert r['text'] in (part,part.strip()),(key,r['index'])
ca=collections.Counter(x for r in ratings['A'] for x in r['labels'])
cb=collections.Counter(x for r in ratings['B'] for x in r['labels'])
pe=sum(ca[v]*cb[v] for v in set(ca)|set(cb))/204**2
result={'paired_judgments':204,'agreement':agree,'kappa':(agree/204-pe)/(1-pe),'verified_original_document_hashes':len(originals),'chunk_check':'PASS'}
assert agree==204 and len(originals)==272
print(json.dumps(result,indent=2))
