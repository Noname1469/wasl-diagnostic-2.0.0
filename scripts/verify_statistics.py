from pathlib import Path
import sys,json,hashlib,random,itertools,csv

import pandas as pd,numpy as np
ROOT=Path(__file__).resolve().parents[1]; P=ROOT/'data'; E=ROOT/'verification'; E.mkdir(exist_ok=True); S=ROOT/'provenance'
x=pd.read_csv(P/'row_outcomes.csv');plan=pd.read_json(S/'configs/run_matrix.jsonl',lines=True)
assert x.row_id.is_unique and set(x.row_id)==set(plan.row_id) and x.completed.all()
assert x.track.value_counts().to_dict()=={'natural':6120,'recovery':3024,'transfer':549}
n=x[x.track=='natural'].copy();n['behavioral_success']=n.behavioral_success.astype(bool)
def seed(label):return (20261130+int(hashlib.sha256(json.dumps(label,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False).encode()).hexdigest()[:12],16))%(2**63)
def bootstrap(v,s):
 rng=random.Random(s);r=sorted(sum(rng.choices(v,k=len(v)))/len(v) for _ in range(10000))
 return np.quantile(r,[.025,.975])
for _,r in pd.read_csv(P/'primary_cluster_macro.csv').iterrows():
 q=n[(n.model_id==r.model_id)&(n.method==r.method)];v=q.groupby('ancestry_cluster').behavioral_success.mean().sort_index().tolist()
 assert len(q)==340 and len(v)==18
 assert abs(np.mean(v)-r.cluster_macro)<1e-12
 assert np.max(np.abs(bootstrap(v,seed([r.model_id,r.method]))-[r.ci95_low,r.ci95_high]))<1e-12
out=[]
for _,r in pd.read_csv(P/'primary_paired_comparisons.csv').iterrows():
 key=['case_id','requirement_id','seed','condition','ancestry_cluster'];q=n[n.model_id==r.model_id]
 a=q[q.method==r.method].set_index(key).behavioral_success.astype(int);b=q[q.method=='independent_resampling'].set_index(key).behavioral_success.astype(int)
 assert len(a)==340 and set(a.index)==set(b.index)
 v=(a-b).groupby(level='ancestry_cluster').mean().sort_index().tolist();s=seed([r.model_id,r.method,'independent_resampling']);obs=abs(sum(v)/18);rng=random.Random(s+1)
 p=(1+sum(abs(sum(d if rng.getrandbits(1) else -d for d in v)/18)>=obs-1e-14 for _ in range(10000)))/10001
 assert abs(p-r.p_raw)<1e-12 and abs(np.mean(v)-r.cluster_macro_difference)<1e-12
 assert np.max(np.abs(bootstrap(v,s)-[r.ci95_low,r.ci95_high]))<1e-12
 out.append(dict(model=r.model_id,method=r.method,difference=np.mean(v),low=r.ci95_low,high=r.ci95_high,p_raw=p,p_holm=r.p_holm))
prev=0
for rank,i in enumerate(sorted(range(9),key=lambda i:out[i]['p_raw'])):
 prev=max(prev,min(1,(9-rank)*out[i]['p_raw']));assert abs(prev-out[i]['p_holm'])<1e-12
pairs=pd.read_csv(P/'recovery_regression_pairs.csv');assert len(pairs)==3024 and pairs.pair_known.all()
assert pairs.recovered.sum()==482 and pairs.regressed.sum()==121
assert pairs.initial_behavioral_success.sum()==756 and (~pairs.initial_behavioral_success).sum()==2268
assert pairs.selected_behavioral_success.sum()==1117
assert pairs[pairs.regressed].method.unique().tolist()==['self_refine_adapted']
cost=pd.read_csv(P/'attributed_row_costs.csv');c=cost[(cost.track=='natural')&(cost.category=='procedure')].copy()
assert (c.input_tokens_missing_attempts==0).all() and (c.output_tokens_missing_attempts==0).all()
c['tokens']=c.input_tokens_known_sum+c.output_tokens_known_sum
med=c.groupby(['model_id','method']).tokens.median()
assert med.loc[('qwen32','direct')]==2495 and med.loc[('qwen32','independent_resampling')]==17448 and med.loc[('qwen32','self_debug_exec_adapted')]==17226
report=dict(rows=len(x),tracks=x.track.value_counts().to_dict(),row_ids_match_plan=True,macro_means_and_all_18_bootstrap_intervals_recomputed=True,nine_paired_differences_intervals_sign_permutation_and_holm_recomputed=True,recovered=482,initially_failed=2268,regressed=121,initially_successful=756,selected_successful=1117,cost_medians_recomputed=True,scope='Independent calculation from recorded row outcomes; no EVM/model rerun or independent semantic labels',comparisons=out)
(E/'NUMERICAL_RECHECK.json').write_text(json.dumps(report,indent=2));print(json.dumps(report,indent=2))
