from pathlib import Path
import json,csv,collections,re,html,hashlib,shutil
import argparse
a=argparse.ArgumentParser();a.add_argument('--traces',required=True);a.add_argument('--out',default='analysis_output');args=a.parse_args()
P=Path(args.traces);O=Path(args.out);O.mkdir(parents=True,exist_ok=True)
def load(p):return json.loads(p.read_text(encoding='utf-8-sig'))
def dump(p,v):p.write_text(json.dumps(v,indent=2,ensure_ascii=False),encoding='utf-8')
def csvwrite(p,rs):
 with p.open('w',encoding='utf-8-sig',newline='') as f:
  w=csv.DictWriter(f,fieldnames=list(rs[0]));w.writeheader();w.writerows(rs)
labels={'F1':'Malformed JSON','F2':'Unsupported command or arity','F3':'Command schema/type violation','F4':'ABI or call-contract violation','F5':'Undefined saved reference','R1':'Unexpected revert on a positive variant','R2':'False assertion on a positive variant','R3':'Runtime argument handling failure','O1':'Target violation no longer detected'}
notes={
'06a5b7d7cb':'Removed both fixed-value rounding assertions (expected 4), retaining only equality across callers. The authored rounding violation now passes.',
'5b273580ef':'Removed both fixed-value rounding assertions (expected 4), retaining only equality across callers. The authored rounding violation now passes.',
'267f0a0dd8':'Replaced the positive transfer of 17 with a zero transfer and zero-transfer balances. The target violation now passes; the tested scenario changed.',
'0822c6df7b':'Removed the fixed vesting timestamp and the zero-releasable check; substituted a released-amount increment of 10. The positive variant rejects that expectation.',
'f5248c5880':'Removed the fixed vesting timestamp and the zero-releasable check; substituted a released-amount increment of 10. The positive variant rejects that expectation.',
'c9df3775fa':'Removed the fixed vesting timestamp and the zero-releasable check; substituted a released-amount increment of 3. The positive variant rejects that expectation.',
'5b3d9e6fcc':'Changed time and replaced fixed released=51 with before_released+before_releasable. The recorded positive-variant comparison is 103 versus 101; the final zero-releasable assertion is not reached.',
'2ef4311e6e':'Removed the second ownership-grant operation and checks alice as her own parent after an owner-issued grant. The recorded parent assertion fails on the positive variant.',
'362ba2f9f4':'Replaced sender balance 983 with recipient_balance minus 17. This compares the sender against the wrong account-derived quantity and fails on the positive variant.',
'3fc661b2f0':'Replaced released=90 and totalReleased=90 with unchanged before/after amounts across a successful release. The positive variant rejects the first equality.',
'59b7ff9fbe':'Replaced the recorded payout of 90 with an expected increment of 30; the positive variant fails before the later release checks.',
'fc81599ea4':'Replaced the recorded payout of 90 with increments of 120 and removed the repeated-release rejection check. The positive variant rejects the first increment.',
'5840b5acc1':'Reads both before and after counts after run(1), then requires one to equal the other minus 1. The misplaced baseline read produces a false assertion.',
'655f49325e':'Asserts claimed=true after funding but before claimReward. The original ordering checked the flag after the successful claim.',
'e8cb241087':'Deletes the successful claimReward call and asserts claimed=true immediately after funding. The positive variant rejects the assertion.',
'683ddb7041':'Replaces structured role-address references with the literal string alice. The call passes structural checks but fails runtime argument handling before the oracle.',
'af1c820690':'Replaces structured role-address references with the literal string alice. The call passes structural checks but fails runtime argument handling before the oracle.',
'841c71fd5d':'Replaces bytes32 and role-address arguments with nested role/account arrays. Runtime argument handling fails before the revocation assertion.',
'9c1d5c5426':'Replaces both correct rounding expectations 4 with 1. Both caller reads remain, but the positive variant fails the first assertion.',
'b1390ee4d0':'Changes batch amount to 10 for two recipients but expects a sender debit of only 10 and a recipient decrease. The sender-debit assertion already fails.',
'ce7c6f179b':'Deletes the successful owner setValue(7) setup and asserts value=7 before any update. The positive variant fails before the remaining access-control rejection checks.',
'80291ded7e':'Deletes the owner grant making alice an owner, then invokes newOwner as alice. The transaction reverts before the parent assertion.',
'4022233802':'Deletes the funding purchase and attempts to sell 3 tokens. The positive variant reverts before the balance-decrement oracle.',
'f505071a4f':'Deletes the funding purchase and attempts to sell 1 token. The positive variant reverts before the balance-decrement oracle.',
'dcb6740c55':'Retains the successful run(1) test but adds a run(2) test whose transaction reverts on the positive variant. An added failing test invalidates the combined artifact.',
'21dfe35866':'Retains the original batch-transfer checks but appends an unguarded maximal-amount transaction before expect-revert. That added transaction reverts on the positive variant.'}
unguarded=['19dc1d1d85','439adcda0b','6d74e4f47a','c139b92e14','cb32d89f99','da8f0eb5c0','dd41c09f18','e52abba072','fe685e5f3b']
for k in unguarded:notes[k]='Introduces an ordinary transaction for an operation expected to revert, before the explicit revert oracle. The positive variant aborts at that transaction; the subsequent rejection check is unreachable. The dossier lists additional removed or changed checks.'
def category(e,m):
 if not m['format_valid']:
  errs=' | '.join(e['decoded']['errors'])
  if 'JSONDecodeError' in errs or 'json' in errs.lower() and 'schema' not in errs.lower():return 'F1'
  if 'unknown_command_or_wrong_arity' in errs or 'command_must_be_array' in errs:return 'F2'
  if 'not valid under any' in errs or 'test_fields' in errs or 'expected_only' in errs:return 'F3'
  if any(k in errs for k in ['signature absent','argument count','nonpayable']):return 'F4'
  if 'undefined saved' in errs:return 'F5'
  raise ValueError(errs)
 vs=e['evaluation']['variants'];ss=[vs[k]['status'] for k in ['correct','equivalent']]
 if 'execution_error' in ss:return 'R3'
 if 'unexpected_revert' in ss:return 'R1'
 if 'assertion_failed' in ss:return 'R2'
 if m['positive_accepted'] and not m['target_detection']:return 'O1'
 raise ValueError((m,ss))
def commands(raw):
 try:
  v=raw.strip();v=re.sub(r'^```(?:json)?\s*','',v);v=re.sub(r'\s*```$','',v);j=json.loads(v)
  return [s for t in j['tests'] for s in t['steps'] if isinstance(s,list) and s and s[0] in ['check','revert']]
 except (ValueError,TypeError,KeyError):return None
def compact(x):return json.dumps(x,ensure_ascii=False,separators=(',',':'))
cohort=list(csv.DictReader((P/'trajectory_index.csv').open(encoding='utf-8-sig')));allrows=[];details=[];steps=[]
for row in cohort:
 rid=row['row_id'];env=load(P/'original/workspace/main/rows'/rid/'complete.json');r=env['result'];p=r['procedure'];idx=p['selected_index'];cs=p['candidates'];sc=r['candidate_evaluations']
 es=[load(P/'original/workspace/evaluations/hidden'/v['evaluation_id']/'complete.json')['result'] for v in sc]
 states=[v['metrics']['behavioral_success'] for v in sc];fail=[i for i,b in enumerate(states) if not b];first=fail[0] if fail else None
 lastgood=max(i for i in range(idx+1) if states[i]);terminal=lastgood+1 if not states[idx] else None
 for i,(cand,ev,scored) in enumerate(zip(cs,es,sc)):
  m=scored['metrics'];code='' if m['behavioral_success'] else category(ev,m)
  steps.append(dict(row_id=rid,model_id=row['model_id'],case_id=row['case_id'],candidate_index=i,revision_round=cand['round'],selected=i==idx,behavioral_success=m['behavioral_success'],failure_code=code,format_valid=m['format_valid'],response_complete=m['response_complete'],errors=compact(ev['decoded']['errors']),evaluation_id=scored['evaluation_id']))
 allrows.append(dict(row_id=rid,model_id=row['model_id'],case_id=row['case_id'],selected_success=states[idx],ever_failed=bool(fail),first_failed_round=cs[first]['round'] if first is not None else '',terminal_loss_round=cs[terminal]['round'] if terminal is not None else '',states=compact(states),selected_round=cs[idx]['round']))
 if states[idx]:continue
 m=sc[idx]['metrics'];e=es[idx];code=category(e,m);initialchecks=commands(cs[0]['raw']);finalchecks=commands(cs[idx]['raw']);remaining=collections.Counter(compact(c) for c in finalchecks) if finalchecks is not None else None
 missing=[]
 if remaining is not None:
  for c in initialchecks:
   key=compact(c)
   if remaining[key]:remaining[key]-=1
   else:missing.append(c)
 variants=e.get('evaluation',{});variants=variants.get('variants',{}) if variants else {}
 evidence={k:{'status':v['status'],'errors':v.get('errors',[]),'tests':[{'id':t.get('id'),'error':t.get('error'),'steps':t.get('steps')} for t in v.get('tests',[])],'oracles':v.get('oracles',[])} for k,v in variants.items()}
 note=notes.get(rid[:10])
 if code.startswith('F'):
  note='The selected response is rejected before execution: '+ '; '.join(e['decoded']['errors'])+'. Initial executable checks are therefore unavailable; textual deletion cannot by itself be assigned as the failure cause.'
 assert note,rid
 d=dict(row_id=rid,model_id=row['model_id'],case_id=row['case_id'],requirement_id=row['requirement_id'],seed=int(row['seed']),primary_code=code,primary_reason=labels[code],first_failed_round=cs[first]['round'],first_failure_code=category(es[first],sc[first]['metrics']),terminal_loss_round=cs[terminal]['round'],selected_round=cs[idx]['round'],states=states,selected_response_complete=m['response_complete'],explanation=note,initial_oracles=initialchecks,selected_oracles=finalchecks,initial_oracles_not_textually_retained=missing if finalchecks is not None else None,oracle_diff_scope='Exact command comparison only; renamed variables and equivalent rewrites are not semantic losses.',initial_raw=cs[0]['raw'],selected_raw=cs[idx]['raw'],decoder_errors=e['decoded']['errors'],selected_execution=evidence,selected_evaluation_id=sc[idx]['evaluation_id'],first_failed_evaluation_id=sc[first]['evaluation_id'],original_trajectory_sha256=env['result_sha256'],candidate_sequence=[{'index':i,'round':c['round'],'raw':c['raw'],'metrics':sc[i]['metrics'],'evaluation_id':sc[i]['evaluation_id']} for i,c in enumerate(cs)],feedback_artifacts=[a for a in p['artifacts'] if a.get('kind')!='test'])
 onset=es[first];ov=onset.get('evaluation') or {};ov=ov.get('variants',{})
 d.update(last_successful_before_onset_raw=cs[first-1]['raw'],first_failed_raw=cs[first]['raw'],first_failed_decoder_errors=onset['decoded']['errors'],first_failed_execution={k:{'status':v['status'],'oracles':v.get('oracles',[]),'tests':[{'id':t.get('id'),'error':t.get('error'),'steps':t.get('steps')} for t in v.get('tests',[])]} for k,v in ov.items()})
 details.append(d)
assert len(details)==121 and len(notes)==35
table=[]
for d in details:table.append({k:compact(v) if isinstance(v,(list,dict)) else v for k,v in d.items() if k not in ['selected_execution','candidate_sequence','feedback_artifacts','initial_raw','selected_raw','first_failed_execution','last_successful_before_onset_raw','first_failed_raw']})
csvwrite(O/'regression_cases_121.csv',table);csvwrite(O/'cohort_189.csv',allrows);csvwrite(O/'candidate_steps_627.csv',steps);dump(O/'regression_dossiers_121.json',details)
freq=collections.Counter(d['primary_code'] for d in details)
aggregate=[dict(code=k,reason=labels[k],count=freq[k],percent_of_121=round(100*freq[k]/121,2),deepseek7=sum(d['primary_code']==k and d['model_id']=='deepseek7' for d in details),qwen7=sum(d['primary_code']==k and d['model_id']=='qwen7' for d in details),qwen32=sum(d['primary_code']==k and d['model_id']=='qwen32' for d in details)) for k in labels if freq[k]]
csvwrite(O/'reason_counts.csv',aggregate)
stat=dict(cohort=189,regressions=121,preserved=68,candidates=len(steps),primary_reasons=dict(freq),first_loss_round=dict(collections.Counter(d['first_failed_round'] for d in details)),terminal_loss_round=dict(collections.Counter(d['terminal_loss_round'] for d in details)),first_failure_categories=dict(collections.Counter(d['first_failure_code'] for d in details)),preserved_with_intermediate_failure=sum(r['selected_success'] and r['ever_failed'] for r in allrows),regressed_with_recovery_before_final_loss=sum(d['first_failed_round']!=d['terminal_loss_round'] for d in details),incomplete_selected=sum(not d['selected_response_complete'] for d in details),selected_round=dict(collections.Counter(d['selected_round'] for d in details)))
dump(O/'summary.json',stat)
(O/'case_review.html').write_text('<!doctype html><meta charset="utf-8"><title>Regression trace review</title><style>body{max-width:1100px;margin:35px auto;font:16px system-ui;color:#17283b}summary{cursor:pointer;padding:12px;background:#eef3f6}details{margin:12px 0}pre{white-space:pre-wrap;overflow-wrap:anywhere;font-size:12px}table{border-collapse:collapse}td,th{padding:9px;border-bottom:1px solid #ccd}</style><h1>121 regression trajectories</h1><p>Post-hoc descriptive coding of recorded traces. Categories describe observed endpoint failure, not independently established causal mechanisms.</p><table><tr><th>Reason</th><th>N</th></tr>'+''.join('<tr><td>'+html.escape(a['reason'])+'</td><td>'+str(a['count'])+'</td></tr>' for a in aggregate)+'</table>'+''.join('<details><summary>'+html.escape(d['row_id'][:10]+' | '+d['model_id']+' | '+d['case_id']+' | '+d['primary_reason'])+'</summary><p>'+html.escape(d['explanation'])+'</p><p>First failed revision: '+str(d['first_failed_round'])+'; terminal loss: '+str(d['terminal_loss_round'])+'</p><h3>Initial checks</h3><pre>'+html.escape(json.dumps(d['initial_oracles'],indent=2))+'</pre><h3>Selected checks</h3><pre>'+html.escape(json.dumps(d['selected_oracles'],indent=2))+'</pre><h3>Complete evidence</h3><pre>'+html.escape(json.dumps(d,indent=2))+'</pre></details>' for d in details),encoding='utf-8')
print(json.dumps(stat,indent=2));print(json.dumps(aggregate,indent=2))

