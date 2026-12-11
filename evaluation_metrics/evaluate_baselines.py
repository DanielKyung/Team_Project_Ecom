"""CART_SIGNAL 독립 구매 예측 평가 — 운영 모델 및 원본 DB 변경 없음."""
import argparse
import contextlib
import csv
import hashlib
import importlib.metadata
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import traceback
from datetime import date, datetime, timedelta
import zipfile

PRODUCTS = ['Jacket','Coat','Sweater','Cardigan','T-shirt','Trousers','Dress','Shirt']
METHODS = ('model','random','recency','frequency','recency_combo','frequency_combo')
LABEL_SQL = '''SELECT DISTINCT CAST(t.customer_id AS VARCHAR) AS customer_id, a.colour_group_name AS colour
FROM hm.transactions t JOIN hm.articles a ON t.article_id = a.article_id
WHERE t.t_dat >= ? AND t.t_dat < ? AND a.product_type_name = ?'''
HISTORY_SQL = '''SELECT CAST(t.customer_id AS VARCHAR) AS customer_id, a.colour_group_name AS colour,
MAX(t.t_dat::DATE) AS last_purchase, COUNT(*) AS purchase_count
FROM hm.transactions t JOIN hm.articles a ON t.article_id = a.article_id
WHERE t.t_dat >= ? AND t.t_dat < ? AND a.product_type_name = ?
GROUP BY 1,2'''
TX_FINGERPRINT = '''SELECT COUNT(*), SUM(CAST(hash(customer_id, article_id, t_dat) AS HUGEINT))::VARCHAR FROM hm.transactions'''
ART_FINGERPRINT = '''SELECT COUNT(*), SUM(CAST(hash(article_id, product_type_name, colour_group_name, product_group_name) AS HUGEINT))::VARCHAR FROM hm.articles'''

class Tee:
    def __init__(self, console, log): self.console, self.log = console, log
    def write(self, text): self.console.write(text); self.log.write(text); return len(text)
    def flush(self): self.console.flush(); self.log.flush()

def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()

def json_write(path, data):
    tmp = path.with_suffix(path.suffix+'.tmp')
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2, default=str, allow_nan=False), encoding='utf-8')
    tmp.replace(path)

def csv_write(path, rows, fields=None):
    tmp = path.with_suffix(path.suffix+'.tmp')
    with tmp.open('w', encoding='utf-8-sig', newline='') as f:
        columns = fields or (list(rows[0]) if rows else ['as_of','product_type','colour','reason'])
        w = csv.DictWriter(f, fieldnames=columns)
        w.writeheader(); w.writerows(rows)
    tmp.replace(path)

def query(con, sql, params=None, frame=True):
    start=time.perf_counter()
    print('[EVAL_SQL]',json.dumps({'sql':sql,'params':params},ensure_ascii=False,default=str),flush=True)
    result=con.execute(sql,params) if params is not None else con.execute(sql)
    value=result.df() if frame else result.fetchone()
    print(f'[SQL_DONE] {time.perf_counter()-start:.3f}s',flush=True)
    return value

def signature(data, root):
    # 캐시 검증용 집계 지문: 원시 고객 ID를 저장하지 않음. 암호학적 데이터 해시 자체는 아님.
    versions={p:importlib.metadata.version(p) for p in ['numpy','pandas','scipy','joblib','duckdb']}
    return dict(source=data.source, data_start=str(data.data_start),data_end=str(data.data_end),
        tx=list(query(data.con,TX_FINGERPRINT,frame=False)),articles=list(query(data.con,ART_FINGERPRINT,frame=False)),
        versions=versions, python=sys.version.split()[0],model_code={p.name:digest(p) for p in sorted((root/'modeling/purchase_model').glob('*.py'))})

def cache_model(data,d,cache,sig):
    from modeling.purchase_model import train_model,save_model,load_model
    spec=dict(signature=sig,as_of=str(d),complete_through=str(d-timedelta(days=1)),training='train_model defaults')
    key=hashlib.sha256(json.dumps(spec,sort_keys=True).encode()).hexdigest()
    path=cache/f'as_of={d}'/key
    start=time.perf_counter()
    if path.exists():
        manifest=json.loads((path/'cache_manifest.json').read_text())
        if manifest['spec']!=spec or set(manifest['files'])!={'model.joblib','metadata.json'} or any(digest(path/n)!=h for n,h in manifest['files'].items()):
            raise ValueError(f'캐시 검증 실패: {path}. 해당 캐시를 다른 위치로 옮긴 후 재실행')
        model=load_model(path); mode='CACHE_HIT'
    else:
        print(f'[TRAIN_START] {d} (전체 지원 조합 학습 1회)',flush=True)
        model=train_model(data,d,complete_through=d-timedelta(days=1))
        if model.as_of!=d or model.meta['complete_through']!=str(d-timedelta(days=1)): raise ValueError('학습 기간 불일치')
        saved=save_model(model,out_dir=cache,run_id=key)
        json_write(saved/'cache_manifest.json',dict(spec=spec,files={n:digest(saved/n) for n in ['model.joblib','metadata.json']}))
        model=load_model(saved); mode='CACHE_SAVED'
    if model.as_of!=d or model.meta['complete_through']!=str(d-timedelta(days=1)): raise ValueError('캐시 학습 기간 불일치')
    elapsed=round(time.perf_counter()-start,3)
    print(f'[{mode}] {d} | {elapsed}s | {path}',flush=True)
    return model,dict(mode=mode,elapsed_sec=elapsed,cache_key=key,model_sha256=digest(path/'model.joblib'),training_start=str(date.fromisoformat(model.meta['train_mondays'][0])-timedelta(days=90)),training_data_cutoff=str(d-timedelta(days=1)),last_training_label_end=str(date.fromisoformat(model.meta['train_mondays'][-1])+timedelta(days=29)),metadata=model.meta)

def rankings(ids,history):
    import numpy as np
    import pandas as pd
    # ids는 고객 ID 오름차순으로 고정됨. 품목/색상 구매 이력 없는 고객은 후순위.
    count=np.zeros(len(ids),dtype=np.int64); last=np.full(len(ids),np.iinfo(np.int64).min,dtype=np.int64)
    ix=ids.get_indexer(history.customer_id.astype(str))
    if (ix<0).any() or len(set(ix))!=len(ix): raise ValueError('구매 이력 모집단 불일치 또는 중복')
    count[ix]=history.purchase_count.to_numpy(dtype=np.int64)
    last[ix]=pd.to_datetime(history.last_purchase).astype('int64').to_numpy()
    # 날짜의 최솟값을 부호 반전하면 overflow 발생하므로 순위는 안정 정렬 사용
    key=np.full(len(ids),np.iinfo(np.int64).max,dtype=np.int64)
    np.negative(last,out=key,where=last!=np.iinfo(np.int64).min)
    recent=np.argsort(key,kind='stable')
    frequent=np.argsort(-count,kind='stable')
    return recent,frequent

def evaluate_case(ids, scores, buyers, k, samples, recent, frequent, combo_recent, combo_frequent):
    import numpy as np
    n=len(ids); kk=min(k,n)
    if n==0 or not ids.is_unique: raise ValueError('모집단 빈 값 또는 중복')
    order=ids.get_indexer(scores.customer_id.astype(str))
    if len(order)!=n or (order<0).any() or len(np.unique(order))!=n: raise ValueError('모델 모집단 불일치')
    flags=ids.isin(buyers); p=int(flags.sum())
    hits=[int(flags[x].sum()) for x in samples]
    r=dict(n=n,k_effective=kk,actual_buyers=p,random_expected_hits=kk*p/n,random_hits=float(np.mean(hits)),random_hits_by_seed=json.dumps(hits),random_hits_min=min(hits),random_hits_max=max(hits))
    for name,rank in [('model',order),('recency',recent),('frequency',frequent),('recency_combo',combo_recent),('frequency_combo',combo_frequent)]:
        r[name+'_hits']=int(flags[rank[:kk]].sum())
    for name in METHODS:
        h=r[name+'_hits']; r[name+'_precision']=h/kk; r[name+'_recall']=h/p if p else None
        if name!='model': r['lift_vs_'+name]=r['model_hits']/h if h else None
    r['lift_vs_random_expected']=r['model_hits']/r['random_expected_hits'] if r['random_expected_hits'] else None
    return r

def summarize(rows):
    slots=sum(r['k_effective'] for r in rows); p=sum(r['actual_buyers'] for r in rows); exp=sum(r['random_expected_hits'] for r in rows)
    s=dict(cases=len(rows),positive_cases=sum(r['actual_buyers']>0 for r in rows),selected_slots=slots,actual_buyers_sum=p,random_expected_hits_sum=exp)
    for name in METHODS:
        h=sum(r[name+'_hits'] for r in rows); s[name+'_hits_sum']=h; s[name+'_precision']=h/slots if slots else None; s[name+'_recall']=h/p if p else None
        if name!='model':
            s['lift_vs_'+name]=s['model_hits_sum']/h if h else None
            s['comparison_'+name]={x:sum((r['model_hits']>r[name+'_hits'] if x=='wins' else r['model_hits']==r[name+'_hits'] if x=='ties' else r['model_hits']<r[name+'_hits']) for r in rows) for x in ['wins','ties','losses']}
    s['lift_vs_random_expected']=s['model_hits_sum']/exp if exp else None
    return s

def colour_plan(pt,hist,supported):
    counts=hist.groupby('colour').purchase_count.sum().to_dict()
    if pt=='Jacket': return [(c,int(counts.get(c,0)),'scenario_fixed') for c in ['Black','Greenish Khaki']]
    colours=sorted(((str(c),int(n)) for c,n in counts.items() if (pt,c) in supported and c!='Unknown'),key=lambda x:(-x[1],x[0]))
    return [(c,n,f'past90d_supported_rank_{i+1}') for i,(c,n) in enumerate(colours[:2])]

def run(a,root,out):
    import numpy as np
    import pandas as pd
    from modeling.purchase_model import connect_hm,connect_parquet,build_features,score_model,supported_combos
    start=time.perf_counter(); rows=[]; skipped=[]; metadata=[]; plan=[]
    config=dict(dates=a.dates,products=PRODUCTS,k=a.k,seeds=list(range(a.seed,a.seed+a.repeats)),history_days=90,label_days=30,selection='Jacket fixed; other types top two supported colours by past 90d transaction count',primary_baselines=['random','recency','frequency'],secondary_baselines=['recency_combo','frequency_combo'],tie_break='customer_id ascending',evaluation='independent representative cases, not original 8445 cases',git_commit=subprocess.run(['git','rev-parse','HEAD'],capture_output=True,text=True).stdout.strip(),script_sha256=digest(__file__))
    for name,sql in [('actual_buyers.sql',LABEL_SQL),('baseline_history.sql',HISTORY_SQL),('cache_fingerprint.sql',TX_FINGERPRINT+';\n'+ART_FINGERPRINT)]: (out/name).write_text(sql+';\n',encoding='utf-8')
    try:
        with (connect_parquet(a.parquet_dir) if a.parquet_dir else connect_hm()) as data:
            config['data_signature']=signature(data,root)
            if a.resume:
                if json.loads((out/'config.json').read_text())!=config: raise ValueError('재개 설정/데이터/코드 불일치. 새 평가 실행 필요')
                state=json.loads((out/'checkpoint.json').read_text()); rows=state['rows']; skipped=state['skipped']; plan=state['plan']; metadata=state['metadata']
            else: json_write(out/'config.json',config)
            print('[EVAL_START]',json.dumps(config,ensure_ascii=False),flush=True)
            def checkpoint():
                json_write(out/'checkpoint.json',dict(rows=rows,skipped=skipped,plan=plan,metadata=metadata))
                csv_write(out/'cases.csv',rows); csv_write(out/'skipped.csv',skipped); csv_write(out/'evaluation_plan.csv',plan)
                json_write(out/'training_metadata.json',metadata)
            for ds in a.dates:
                d=date.fromisoformat(ds); past=d-timedelta(days=90); end=d+timedelta(days=30)
                if end-timedelta(days=1)>data.data_end: raise ValueError(f'{d}: 실제 구매 정답 30일 부족')
                model,meta=cache_model(data,d,root/'evaluation_metrics/model_cache',config['data_signature'])
                old=next((m for m in metadata if m['as_of']==ds),None)
                if old and old['model_sha256']!=meta['model_sha256']: raise ValueError('재개 모델 파라미터 불일치')
                if not old: metadata.append(dict(as_of=ds,**meta))
                supported=set(supported_combos(model)[['product_type','colour']].itertuples(index=False,name=None))
                completed={(r['as_of'],r['product_type'],r['colour']) for r in rows+skipped}
                done_types={(r['as_of'],r['product_type']) for r in plan if all((r['as_of'],r['product_type'],p['colour']) in completed for p in plan if p['as_of']==r['as_of'] and p['product_type']==r['product_type'])}
                for pt in PRODUCTS:
                    if (ds,pt) in done_types: print(f'[RESUME_SKIP] {ds} {pt}'); continue
                    hist=query(data.con,HISTORY_SQL,[past,d,pt]); hist['customer_id']=hist.customer_id.astype(str)
                    colours=colour_plan(pt,hist,supported)
                    # 실제 정답을 확인하기 전에 평가 대상 색상을 확정
                    plan[:]=[r for r in plan if (r['as_of'],r['product_type'])!=(ds,pt)]
                    for cg,n,why in colours: plan.append(dict(as_of=ds,product_type=pt,colour=cg,past_purchase_count=n,selection_reason=why))
                    for i in range(len(colours),2):
                        cg=f'UNAVAILABLE_RANK_{i+1}'
                        plan.append(dict(as_of=ds,product_type=pt,colour=cg,past_purchase_count=0,selection_reason='insufficient_supported_colours'))
                        if (ds,pt,cg) not in completed: skipped.append(dict(as_of=ds,product_type=pt,colour=cg,reason='insufficient_supported_colours'))
                    active=[]
                    for cg,n,why in colours:
                        if (ds,pt,cg) in completed: continue
                        if (pt,cg) not in supported: skipped.append(dict(as_of=ds,product_type=pt,colour=cg,reason='not_in_model'))
                        else: active.append((cg,n,why))
                    checkpoint()
                    print('[PLAN]',json.dumps([r for r in plan if (r['as_of'],r['product_type'])==(ds,pt)],ensure_ascii=False),flush=True)
                    if not active: continue
                    features=build_features(data,d,pt,complete_through=d-timedelta(days=1))
                    ids=pd.Index(sorted(features.frame.customer_id.astype(str)))
                    if not len(ids) or not ids.is_unique: raise ValueError('평가 모집단 오류')
                    # 같은 품목의 두 색상은 동일한 추출 인덱스와 품목 순위를 재사용
                    samples=[np.random.default_rng(seed).choice(len(ids),min(a.k,len(ids)),replace=False) for seed in config['seeds']]
                    typehist=hist.groupby('customer_id',as_index=False).agg(last_purchase=('last_purchase','max'),purchase_count=('purchase_count','sum'))
                    recent,frequent=rankings(ids,typehist)
                    labels=query(data.con,LABEL_SQL,[d,end,pt]); groups={c:set(g.customer_id.astype(str)) for c,g in labels.groupby('colour')}
                    for cg,n,why in active:
                        case_start=time.perf_counter()
                        cr,cf=rankings(ids,hist.loc[hist.colour==cg,['customer_id','last_purchase','purchase_count']])
                        result=evaluate_case(ids,score_model(model,features,cg),groups.get(cg,set()),a.k,samples,recent,frequent,cr,cf)
                        row=dict(as_of=ds,history_start=str(past),history_end=str(d-timedelta(days=1)),label_start=ds,label_end=str(end-timedelta(days=1)),product_type=pt,colour=cg,past_purchase_count=n,selection_reason=why,**result,case_seconds=round(time.perf_counter()-case_start,3))
                        rows.append(row); checkpoint()
                        print(f'[CASE] {ds} | {pt} | {cg} | {len(rows)+len(skipped)}/{len(a.dates)*16} | N={result["n"]} | K={result["k_effective"]} | buyers={result["actual_buyers"]} | '+ ' | '.join(f'{m}={result[m+"_hits"]}' for m in METHODS),flush=True)
            if len(rows)+len(skipped)!=len(a.dates)*16: raise ValueError('계획 사례 수와 완료·제외 합계 불일치')
    finally:
        error=sys.exc_info()[0] is not None
        # 재개 설정 불일치 시 이전 결과를 덮어쓰지 않음
        if not a.resume or rows or plan:
            csv_write(out/'cases.csv',rows); csv_write(out/'skipped.csv',skipped); csv_write(out/'evaluation_plan.csv',plan); json_write(out/'training_metadata.json',metadata)
            s=summarize(rows); s.update(status='partial_or_failed' if error else ('no_cases' if not rows else 'complete_with_skips' if skipped else 'complete'),skipped=len(skipped),elapsed_sec_this_run=round(time.perf_counter()-start,3),planned_cases=len(a.dates)*16)
            json_write(out/'summary.json',s)
            for field,name in [('as_of','by_date'),('product_type','by_product')]:
                grouped=[{field:v,**summarize([r for r in rows if r[field]==v])} for v in sorted({r[field] for r in rows})]; json_write(out/(name+'.json'),grouped)
            print('[EVAL_SUMMARY]',json.dumps(s,ensure_ascii=False,indent=2),flush=True)
            print('[COMPARISON] method | hits | precision | recall | model_relative_lift')
            for m in METHODS:
                fmt=lambda v: 'N/A' if v is None else f'{v:.4f}'
                print(f'{m} | {s[m+"_hits_sum"]:.2f} | {fmt(s[m+"_precision"])} | {fmt(s[m+"_recall"])} | {fmt(s.get("lift_vs_"+m))}',flush=True)

def main():
    p=argparse.ArgumentParser(description=__doc__); p.add_argument('--project',default=str(Path(__file__).resolve().parents[1])); p.add_argument('--dates',nargs='+',default=['2020-01-30']); p.add_argument('--k',type=int,default=10000); p.add_argument('--repeats',type=int,default=10); p.add_argument('--seed',type=int,default=2026); p.add_argument('--parquet-dir'); p.add_argument('--resume',help='이전에 생성된 runs 폴더 경로')
    a=p.parse_args(); a.dates=sorted({date.fromisoformat(d).isoformat() for d in a.dates})
    if a.k<=0 or a.repeats<=0 or a.seed<0: p.error('K와 repeats 양수, seed 음이 아닌 정수')
    root=Path(a.project).expanduser().resolve(); sys.path.insert(0,str(root)); os.chdir(root)
    base=root/'evaluation_metrics'; runs=base/'runs'; runs.mkdir(parents=True,exist_ok=True)
    out=Path(a.resume).expanduser().resolve() if a.resume else runs/('baseline_'+datetime.now().strftime('%Y%m%d_%H%M%S_%f'))
    if a.resume:
        if out.parent!=runs.resolve() or not (out/'checkpoint.json').is_file(): p.error('evaluation_metrics/runs 내부의 checkpoint가 있는 실행 폴더를 지정')
    else: out.mkdir()
    failure=None
    with (out/'terminal.log').open('a',encoding='utf-8',buffering=1) as log, contextlib.redirect_stdout(Tee(sys.stdout,log)), contextlib.redirect_stderr(Tee(sys.stderr,log)):
        try: run(a,root,out)
        except BaseException as exc: traceback.print_exc(); failure=exc
        print('[RESULT_DIR]',out,flush=True)
        print('[RESULT_ZIP_TARGET]',base/(out.name+'_results.zip'),flush=True)
    # 고객별 점수/ID, 모델 캐시, 원본 데이터는 ZIP에 포함하지 않음
    target=base/(out.name+'_results.zip'); tmp=target.with_suffix('.zip.tmp')
    with zipfile.ZipFile(tmp,'w',zipfile.ZIP_DEFLATED) as z:
        for f in sorted(out.iterdir()):
            if f.is_file() and f.suffix in {'.json','.csv','.sql','.log'}: z.write(f,arcname=f'{out.name}/{f.name}')
        z.write(__file__,arcname='evaluate_baselines.py')
        readme=Path(__file__).with_name('README.md')
        if readme.is_file(): z.write(readme,arcname='README.md')
    tmp.replace(target); print('[RESULT_ZIP]',target,flush=True)
    if failure: raise SystemExit(130 if isinstance(failure,KeyboardInterrupt) else 1)

if __name__=='__main__': main()
