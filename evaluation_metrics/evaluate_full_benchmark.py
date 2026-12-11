"""전체 지원 조합 비교. 기존 평가 모델 캐시와 학습 함수를 그대로 사용한다."""
import argparse, contextlib, csv, json, os, sys, time, traceback, zipfile, subprocess
from pathlib import Path
from datetime import date, datetime, timedelta
import numpy as np
import pandas as pd
import evaluate_baselines as base

DATES=['2020-01-30','2020-02-29','2020-03-30','2020-04-29','2020-08-01']
BASELINES=['random_expected','random','recency','frequency','recency_combo','frequency_combo']

def topk(values,k):
    # 점수 내림차순, 동점은 이미 ID 오름차순인 배열의 인덱스 순서
    v=np.asarray(values); k=min(k,len(v))
    if not k: return np.empty(0,dtype=int)
    if not np.isfinite(v).all(): raise ValueError('nonfinite ranking score')
    threshold=np.partition(v,len(v)-k)[len(v)-k]
    above=np.flatnonzero(v>threshold); tied=np.flatnonzero(v==threshold)[:k-len(above)]
    selected=np.concatenate([above,tied]); return selected[np.lexsort((selected,-v[selected]))]

def sparse_rank(ids,hist,k):
    # 이력이 있는 고객만 정렬하고 나머지는 ID 순으로 충원한다.
    ix=ids.get_indexer(hist.customer_id.astype(str))
    if (ix<0).any() or len(np.unique(ix))!=len(ix): raise ValueError('history cohort mismatch')
    counts=hist.purchase_count.to_numpy(dtype=np.int64)
    days=pd.to_datetime(hist.last_purchase).to_numpy(dtype='datetime64[D]').astype(np.int64)
    if (counts<=0).any(): raise ValueError('invalid history count')
    missing=np.ones(len(ids),dtype=bool); missing[ix]=False
    fill=np.flatnonzero(missing)[:max(0,k-len(ix))]
    return tuple(np.concatenate([ix[np.lexsort((ix,-v))][:k],fill]) for v in (days,counts))

def summarize(rows):
    s=base.summarize(rows)
    s['random_expected_precision']=s['random_expected_hits_sum']/s['selected_slots'] if s['selected_slots'] else None
    s['random_expected_recall']=s['random_expected_hits_sum']/s['actual_buyers_sum'] if s['actual_buyers_sum'] else None
    for m in BASELINES:
        key=m+'_hits'; vals=[r['model_hits']/r[key] for r in rows if r[key]>0]
        s['distribution_'+m]=dict(defined=len(vals),zero_denominator=len(rows)-len(vals),minimum=min(vals) if vals else None,median=float(np.median(vals)) if vals else None,maximum=max(vals) if vals else None)
        s['comparison_'+m]=dict(wins=sum(r['model_hits']>r[key] for r in rows),ties=sum(r['model_hits']==r[key] for r in rows),losses=sum(r['model_hits']<r[key] for r in rows))
    return s

def run(a,root,out):
    from modeling.purchase_model import connect_hm,connect_parquet,build_features,score_model,supported_combos
    from modeling.purchase_model.features import _transform,_validate_frame
    start=time.perf_counter(); rows=[]; metadata=[]; plans=[]; initialized=False; success=False
    def git(*args): return subprocess.run(['git',*args],capture_output=True,text=True).stdout.strip()
    cfg=dict(dates=a.dates,k=a.k,seeds=list(range(a.seed,a.seed+a.repeats)),selection='all model-supported combinations including zero evaluation positives',history_days=90,label_days=30,tie_break='customer_id ascending; no history last',primary_random='analytic expectation K*P/N',git_commit=git('rev-parse','HEAD'),git_status=git('status','--short'),git_diff_stat=git('diff','HEAD','--stat'),script_sha256=base.digest(__file__),baseline_sha256=base.digest(base.__file__),scope='reconstructed benchmark, not exact original 8445; August prior use unverified',smoke=a.smoke)
    for name,sql in [('actual_buyers.sql',base.LABEL_SQL),('baseline_history.sql',base.HISTORY_SQL),('cache_fingerprint.sql',base.TX_FINGERPRINT+';\n'+base.ART_FINGERPRINT)]: (out/name).write_text(sql+';\n')
    def persist():
        base.json_write(out/'checkpoint.json',dict(rows=rows,metadata=metadata,plans=plans)); base.csv_write(out/'cases.csv',rows); base.csv_write(out/'evaluation_plan.csv',plans); base.json_write(out/'training_metadata.json',metadata)
    try:
        with (connect_parquet(a.parquet_dir) if a.parquet_dir else connect_hm()) as data:
            cfg['data_signature']=base.signature(data,root)
            if a.resume:
                previous=json.loads((out/'config.json').read_text()); ignore={'git_status','git_diff_stat'}
                if {k:v for k,v in cfg.items() if k not in ignore}!={k:v for k,v in previous.items() if k not in ignore}: raise ValueError('resume configuration mismatch')
                state=json.loads((out/'checkpoint.json').read_text()); rows=state['rows']; metadata=state['metadata']; plans=state['plans']
            else: base.json_write(out/'config.json',cfg)
            initialized=True; print('[EVAL_START]',json.dumps(cfg,ensure_ascii=False),flush=True)
            for ds in a.dates:
                d=date.fromisoformat(ds); past=d-timedelta(days=90); end=d+timedelta(days=30)
                if past<data.data_start or end-timedelta(days=1)>data.data_end: raise ValueError('data window incomplete')
                model,meta=base.cache_model(data,d,root/'evaluation_metrics/model_cache',cfg['data_signature'])
                if date.fromisoformat(meta['last_training_label_end'])>=d: raise ValueError('training label leakage')
                old=next((m for m in metadata if m['as_of']==ds),None)
                if old and old['model_sha256']!=meta['model_sha256']: raise ValueError('resume model mismatch')
                if not old: metadata.append(dict(as_of=ds,**meta))
                support=supported_combos(model).sort_values(['product_type','colour']); pairs=list(support[['product_type','colour']].itertuples(index=False,name=None))
                if a.smoke:
                    reference=pd.read_csv(root/'evaluation_metrics/runs/baseline_20261201_180621_080039/cases.csv',encoding='utf-8-sig')
                    refpairs=set(reference[['product_type','colour']].itertuples(index=False,name=None))
                    if len(refpairs)!=16 or not refpairs.issubset(set(pairs)): raise ValueError('original 16-case plan mismatch')
                    pairs=[pair for pair in pairs if pair in refpairs]
                if not pairs: raise ValueError('empty plan')
                if not any(p['as_of']==ds for p in plans): plans.extend(dict(as_of=ds,product_type=p,colour=c,selection_reason='model_supported_before_label') for p,c in pairs)
                elif [(p['product_type'],p['colour']) for p in plans if p['as_of']==ds]!=pairs: raise ValueError('resume plan mismatch')
                persist(); done={(r['as_of'],r['product_type'],r['colour']) for r in rows}
                print(f'[PLAN] {ds} | {len(pairs)} combinations',flush=True)
                for pt in sorted({p for p,c in pairs}):
                    colors=[c for p,c in pairs if p==pt and (ds,p,c) not in done]
                    if not colors: continue
                    h=base.query(data.con,base.HISTORY_SQL,[past,d,pt]); h['customer_id']=h.customer_id.astype(str)
                    features=build_features(data,d,pt,complete_through=d-timedelta(days=1)); frame=features.frame
                    _validate_frame(frame); ids=pd.Index(frame.customer_id.astype(str))
                    if not ids.is_monotonic_increasing or not ids.is_unique or not len(ids): raise ValueError('cohort order mismatch')
                    n=len(ids); k=min(a.k,n); p=model.params; xs=(_transform(frame)-p['x_mean'])/p['x_sd']
                    recent,freq=sparse_rank(ids,h.groupby('customer_id',as_index=False).agg(last_purchase=('last_purchase','max'),purchase_count=('purchase_count','sum')),k)
                    type_buyers=h.customer_id.nunique(); samples=[np.random.default_rng(seed).choice(n,k,replace=False) for seed in cfg['seeds']]
                    labels=base.query(data.con,base.LABEL_SQL,[d,end,pt]); groups={c:g.customer_id.astype(str).tolist() for c,g in labels.groupby('colour')}
                    for cg in colors:
                        t=time.perf_counter(); ci=model.index()[(pt,cg)]; beta=p['b0']+p['Z'][ci]@p['G'].T+p['U'][ci]; logits=p['a'][ci]+xs@beta
                        order=topk(logits,k)
                        # 품목마다 첫 조합은 기존 공식 scoring과 고객 순위까지 비교한다.
                        if cg==colors[0] or a.smoke:
                            official=score_model(model,features,cg).customer_id.iloc[:k].astype(str)
                            if not np.array_equal(ids[order].to_numpy(),official.to_numpy()): raise ValueError('optimized model ranking mismatch')
                            print(f'[RANK_PARITY] {ds} {pt} {cg} PASS',flush=True)
                        ch=h.loc[h.colour==cg]; cr,cf=sparse_rank(ids,ch,k)
                        flags=np.zeros(n,dtype=bool); ix=ids.get_indexer(groups.get(cg,[])); flags[ix[ix>=0]]=True; actual=int(flags.sum())
                        random=[int(flags[s].sum()) for s in samples]
                        r=dict(as_of=ds,product_type=pt,colour=cg,history_start=str(past),history_end=str(d-timedelta(days=1)),label_start=ds,label_end=str(end-timedelta(days=1)),n=n,k_effective=k,actual_buyers=actual,random_expected_hits=k*actual/n,random_hits=float(np.mean(random)),random_hits_by_seed=json.dumps(random),random_hits_min=min(random),random_hits_max=max(random),type_history_buyers=int(type_buyers),combo_history_buyers=len(ch),type_fill=max(0,k-type_buyers),combo_fill=max(0,k-len(ch)))
                        for m,rank in [('model',order),('recency',recent),('frequency',freq),('recency_combo',cr),('frequency_combo',cf)]: r[m+'_hits']=int(flags[rank].sum())
                        for m in base.METHODS:
                            hit=r[m+'_hits']; r[m+'_precision']=hit/k; r[m+'_recall']=hit/actual if actual else None
                        for m in BASELINES: r['lift_vs_'+m]=r['model_hits']/r[m+'_hits'] if r[m+'_hits'] else None
                        r['case_seconds']=round(time.perf_counter()-t,3); rows.append(r)
                        print(f'[CASE] {ds} | {pt} | {cg} | N={n} K={k} P={actual} | '+ ' '.join(f'{m}={r[m+"_hits"]}' for m in ['model']+BASELINES),flush=True)
                    # 품목 단위 원자적 체크포인트 (중단된 품목만 재평가)
                    persist()
            if len(rows)!=len(plans): raise ValueError('incomplete plan')
            if a.smoke:
                reference_config=json.loads((root/'evaluation_metrics/runs/baseline_20261201_180621_080039/config.json').read_text())
                if reference_config['data_signature']!=cfg['data_signature']: raise ValueError('reference data/model signature changed')
                fields=['n','k_effective','actual_buyers','random_expected_hits','random_hits']+[m+'_hits' for m in base.METHODS if m!='random']
                old=reference.set_index(['product_type','colour']); checks=[]
                for r in rows:
                    prev=old.loc[(r['product_type'],r['colour'])]
                    matches={f:bool(np.isclose(r[f],prev[f],rtol=0,atol=1e-9)) for f in fields}
                    checks.append(dict(product_type=r['product_type'],colour=r['colour'],matches=matches,passed=all(matches.values())))
                base.json_write(out/'reference_parity.json',checks)
                if len(checks)!=16 or not all(c['passed'] for c in checks): raise ValueError('original 16-case results mismatch')
                print('[REFERENCE_PARITY] 16/16 original cases matched',flush=True)
            success=True
    finally:
        if initialized:
            persist(); summary=summarize(rows); summary.update(status='complete' if success else 'partial_or_failed',planned_cases=len(plans),elapsed_sec_this_run=round(time.perf_counter()-start,3))
            base.json_write(out/'summary.json',summary)
            for field in ['as_of','product_type']:
                base.json_write(out/('by_date.json' if field=='as_of' else 'by_product.json'),[{field:v,**summarize([r for r in rows if r[field]==v])} for v in sorted({r[field] for r in rows})])
            base.json_write(out/'by_scope.json',{name:summarize([r for r in rows if r['as_of'] in dates]) for name,dates in [('original_dates',DATES[:4]),('august_additional',DATES[4:])]})
            print('[EVAL_SUMMARY]',json.dumps(summary,ensure_ascii=False),flush=True)

def main():
    p=argparse.ArgumentParser(description=__doc__); p.add_argument('--dates',nargs='+',default=DATES); p.add_argument('--project',default=str(Path(__file__).resolve().parents[1])); p.add_argument('--k',type=int,default=10000); p.add_argument('--repeats',type=int,default=10); p.add_argument('--seed',type=int,default=2026); p.add_argument('--parquet-dir'); p.add_argument('--resume'); p.add_argument('--smoke',action='store_true'); a=p.parse_args()
    a.dates=sorted({date.fromisoformat(d).isoformat() for d in a.dates});
    if a.k<1 or a.repeats<1 or a.seed<0: p.error('invalid K/repeats/seed')
    if a.smoke and (a.dates!=DATES[:1] or a.k!=10000 or a.repeats!=10 or a.seed!=2026): p.error('smoke requires January 30, K=10000, repeats=10, seed=2026')
    root=Path(a.project).expanduser().resolve(); sys.path.insert(0,str(root)); os.chdir(root); folder=root/'evaluation_metrics'; runs=folder/'runs'; runs.mkdir(exist_ok=True,parents=True)
    out=Path(a.resume).resolve() if a.resume else runs/('full_benchmark_'+datetime.now().strftime('%Y%m%d_%H%M%S_%f'))
    if a.resume:
        if out.parent!=runs.resolve() or not out.name.startswith('full_benchmark_') or not (out/'checkpoint.json').is_file(): p.error('invalid resume directory')
    else: out.mkdir()
    failure=None
    with (out/'terminal.log').open('a',encoding='utf-8',buffering=1) as log, contextlib.redirect_stdout(base.Tee(sys.stdout,log)),contextlib.redirect_stderr(base.Tee(sys.stderr,log)):
        try: run(a,root,out)
        except BaseException as e: failure=e; traceback.print_exc()
        print('[RESULT_DIR]',out,flush=True)
    target=folder/(out.name+'_results.zip'); tmp=target.with_suffix('.zip.tmp')
    with zipfile.ZipFile(tmp,'w',zipfile.ZIP_DEFLATED) as z:
        for f in sorted(out.iterdir()):
            if f.is_file() and f.suffix in {'.json','.csv','.sql','.log'}: z.write(f,out.name+'/'+f.name)
        for f in [Path(__file__),Path(base.__file__),Path(__file__).with_name('README_full_benchmark.md')]:
            if f.exists(): z.write(f,f.name)
    tmp.replace(target); print('[RESULT_ZIP]',target,flush=True)
    if failure: raise SystemExit(130 if isinstance(failure,KeyboardInterrupt) else 1)
if __name__=='__main__': main()
