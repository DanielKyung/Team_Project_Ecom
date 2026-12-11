"""발표용 에이전트 평가: 기존 기록 재집계, 새 문항 격리 평가, 조건 규칙 제거 비교.
운영 파일을 변경하지 않으며 실제 Slack/메일/캠페인 실행을 하지 않는다.
"""
import argparse
import csv
import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
import traceback
import uuid
import zipfile
from collections import Counter
from datetime import datetime
from pathlib import Path

import eval_core as ec
import eval_areas as ea

BASE = Path(__file__).resolve().parent
ROOT = BASE.parent
sys.path.insert(0, str(ROOT))
OLD = {'llm': 'llm_20261125_185554_8f93', 'analysis': 'analysis_20261125_193513_1a03', 'tools': 'tools_20261125_192858_8eff'}
DATA = BASE / 'datasets' / 'presentation_holdout_v1.json'


def dump(path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + '.tmp')
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=2, default=str), encoding='utf-8')
    tmp.replace(path)


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def csv_rows(path, rows):
    if not rows:
        return
    fields = list(dict.fromkeys(k for row in rows for k in row))
    ec.write_csv(path, [{k: json.dumps(v, ensure_ascii=False, default=str) if isinstance(v, (dict, list)) else v for k,v in r.items()} for r in rows], fields)


def rate(rows, key):
    vals = [r[key] for r in rows if r.get(key) is not None]
    return {'pass': sum(v is True for v in vals), 'n': len(vals), 'unjudged': len(rows)-len(vals), 'rate': sum(v is True for v in vals)/len(vals) if vals else None}


def transition(before, after):
    if before is None or after is None:
        return 'unjudged'
    return ('correct' if before else 'wrong') + '_to_' + ('correct' if after else 'wrong')


def intent_audit(rows):
    return {'raw': rate(rows,'raw_correct'), 'effective': rate(rows,'effective_correct'), 'all_checks': rate(rows,'case_pass'), 'changed': sum(r['raw_intent'] != r['effective_intent'] for r in rows if not r.get('error_type')), 'transitions': dict(Counter(transition(r['raw_correct'],r['effective_correct']) for r in rows))}


def intent_rows(rows):
    return [{**r,'raw_correct':r['raw_intent']==r['expected_intent'], 'effective_correct':r['effective_intent']==r['expected_intent']} for r in rows]


def paired(case, row, context):
    # 동일한 LLM 재작성과 후속 판단을 고정하고 되돌림 규칙만 제거한다.
    if 'must_include' not in case and 'must_exclude' not in case:
        return None
    r = {'id':case['id'], 'rep':row['rep'], 'axis':case['axis'], 'request':case['request'], 'expected_include':case.get('must_include',[]), 'expected_exclude':case.get('must_exclude',[]), 'standalone':row['standalone_question'], 'is_followup':row.get('is_followup'), 'recorded_final':row['final_question'], 'recorded_pass':row['checks'].get('conditions'), 'error_type':row.get('error_type','')}
    if r['error_type']:
        return {**r,'on':None,'off':None,'transition':'unjudged','replay_match':None}
    if row['effective_intent'] != 'analysis':
        return {**r,'on':False,'off':False,'transition':'wrong_to_wrong','replay_match':None,'rule_applicable':False}
    q = row['standalone_question']; f = bool(row.get('is_followup')); last = case.get('last_analysis') or {}
    dropped, reason = context.drop_inherited_conditions(case['request'],q,f,case.get('campaign'))
    on = context.keep_previous_chart_type(dropped,case['request'],last,f)
    off = context.keep_previous_chart_type(q,case['request'],last,f)
    a,b = ec.conditions_ok(case,on),ec.conditions_ok(case,off)
    return {**r,'rule_applicable':True,'rule_reason':reason,'on_question':on,'off_question':off,'on':a,'off':b,'transition':transition(b,a),'replay_match':on==row['final_question'] and a==r['recorded_pass']}


def pair_stats(rows):
    def stats(rs):
        return {'recorded':rate(rs,'recorded_pass'),'on':rate(rs,'on'),'off':rate(rs,'off'),'transitions_off_to_on':dict(Counter(r['transition'] for r in rs)), 'replay_mismatch':sum(r.get('replay_match') is False for r in rs), 'rule_fired':sum(bool(r.get('rule_reason')) for r in rs)}
    return {'all_condition_checks':stats(rows),'by_axis':{a:stats([r for r in rows if r['axis']==a]) for a in sorted({r['axis'] for r in rows})},'scope':'조건 검사만 비교; 실행 오류는 쌍별 비교에서 판정 불가로 분리. 회차가 같은 문항에 종속되므로 독립 표본 신뢰구간을 제시하지 않음.  라우팅·최종 서비스 성공률의 반사실 아님. 과거 기록에는 현재 코드로 재실행한 결과를 사용.'}


def grounding_stats(analysis,tools):
    # 원래 지표는 분석 value_match와 도구 case_pass를 합산한다. 판정 불가 별도.
    a=[{'ok':r['checks'].get('value_match',False if r.get('error_type') else None)} for r in analysis]
    t=[{'ok':r['case_pass']} for r in tools]
    return {'analysis_value_match':rate(a,'ok'),'tools_case_pass':rate(t,'ok'),'combined':rate(a+t,'ok'),'analysis_answered':rate([{'ok':r['checks'].get('answered',False if r.get('error_type') else None)} for r in analysis],'ok'),'limitation':'분석 기존 채점은 표 우선 숫자/순위 대조이며 모든 답변 문장의 의미·조건 일치를 보증하지 않음; 도구 검사와 분석 검사 혼합 지표.'}


def rule_examples(context):
    # 설계된 입력은 규칙의 작동 조건을 보여주는 테스트이며 실제 LLM 발생률과 구분한다.
    items=[('new_topic','H&M 전체 고객 연령 분포 알려줘','H&M 여성 니트 온라인 전체 고객 연령 분포 알려줘',False, ['고객','연령'],['여성','니트','온라인']),('followup_missed','2020년 기준으로 동일하게 다시 집계해줘','H&M 2020년 여성 니트 온라인 구매 건수',False,['2020','여성','니트','온라인'],[]),('followup_recognized','2020년 기준으로 동일하게 다시 집계해줘','H&M 2020년 여성 니트 온라인 구매 건수',True,['2020','여성','니트','온라인'],[])]
    out=[]
    for name,q,rew,follow,inc,exc in items:
        after,reason=context.drop_inherited_conditions(q,rew,follow,None)
        c={'must_include':inc,'must_exclude':exc}
        out.append({'id':name,'request':q,'constructed_llm_rewrite':rew,'is_followup':follow,'on_question':after,'off_question':rew,'rule_reason':reason,'on':ec.conditions_ok(c,after),'off':ec.conditions_ok(c,rew)})
    return {'scope':'인위적으로 고정한 규칙 단위 사례; LLM 실측 아님', 'context':out,'intent':[{'raw':raw,'has_reply':bool(reply),'has_updates':bool(updates),'effective':ec.effective_intent(raw,reply,updates)} for raw in ec.LABELS for reply in ('','답변') for updates in ({},{'category':'코트'})]}


def historical(dest):
    from agent_system.orchestrator.tools import context
    source=BASE/'results'; saved={}
    for kind,name in OLD.items():
        p=source/name
        rows=ec.read_json(p/'results.json'); saved[kind]=rows
        target=dest/'historical'/kind; target.mkdir(parents=True)
        for f in ('results.json','metrics.json','metadata.json','context.json','cases_snapshot.json','observations.csv'):
            if (p/f).is_file(): shutil.copy2(p/f,target/f)
    cases={c['id']:c for c in ec.read_json(source/OLD['llm']/'cases_snapshot.json')}
    pairs=[]
    for r in saved['llm']:
        p=paired(cases[r['id']],r,context)
        if p is not None: pairs.append(p)
    ir=intent_rows(saved['llm']); csv_rows(dest/'historical'/'intent_audit.csv',ir); csv_rows(dest/'historical'/'context_ablation.csv',pairs)
    # 원본 구조화 응답과 질문을 보존한다.
    shutil.copytree(source/OLD['llm']/'evidence',dest/'historical'/'llm'/'evidence')
    dump(dest/'historical'/'constructed_rule_examples.json',rule_examples(context))
    return {'intent':intent_audit(ir),'context':pair_stats(pairs),'grounding':grounding_stats(saved['analysis'],saved['tools'])}


def run_llm(cases, repeat, dest):
    from cart_eval import NOW
    from agent_system.orchestrator import settings
    from agent_system.orchestrator.tools import context,intent,routing
    from agent_system.orchestrator.tools.conversation_state import normalize_updates
    from env.model_settings import get_request_config
    from langchain_core.messages import AIMessage,HumanMessage
    if not settings.ENABLE_WORKFLOWS: raise RuntimeError('워크플로 비활성')
    cfg=get_request_config(); agent=intent.get_intent_agent(cfg)
    dest.mkdir(parents=True,exist_ok=True)
    dump(dest/'metadata.json',{'model_config':cfg.public(),'fixed_context_time':NOW.isoformat(),'prompt_sha256':hashlib.sha256(intent.build_intent_prompt().encode()).hexdigest(),'cases':len(cases),'repeat':repeat,'scope':'격리 평가; Slack 선처리·실제 에이전트 실행 제외'})
    dump(dest/'cases_snapshot.json',cases)
    rows=[]; pairs=[]
    for rep in range(1,repeat+1):
        for case in cases:
            t=time.perf_counter(); out={}; updates={}; standalone=after_drop=final_q=route=reason=''; error=''; eff='ERROR'; checks=ec.empty_checks(case); stage='execution'; error_stage='context'; error_trace=[]
            try:
                history=[(HumanMessage if role=='user' else AIMessage)(content=text) for role,text in case.get('history',[])]
                last=case.get('last_analysis') or {}
                prompt=context.manage_context(case['request'],history,case.get('last_analysis'),case.get('campaign'),None,now=NOW)
                error_stage='intent_invoke'
                decision=agent.invoke({'messages':[HumanMessage(content=prompt)]},config={'recursion_limit':10}).get('structured_response')
                if decision is None: raise ValueError('missing_structured_output')
                error_stage='intent_normalize'
                out=decision.model_dump(); updates=normalize_updates(out.get('updates') or []); follow=bool(out.get('is_followup'))
                eff=ec.effective_intent(out.get('intent'),(out.get('reply') or '').strip(),updates)
                if eff=='analysis':
                    standalone=(out.get('standalone_question') or '').strip() or case['request']
                    after_drop,reason=context.drop_inherited_conditions(case['request'],standalone,follow,case.get('campaign'))
                    final_q=context.keep_previous_chart_type(after_drop,case['request'],last,follow)
                    error_stage='routing'
                    route=routing.route_request(final_q,is_followup=follow,last_route=last.get('route',''),llm_config=cfg).route
                error_stage='grading'
                eff,checks,stage=ec.score_case(case,out,updates,standalone,after_drop,final_q,route)
            except Exception as exc:
                error=type(exc).__name__
                error_trace=[{'file':Path(f.filename).name,'line':f.lineno,'function':f.name} for f in traceback.extract_tb(exc.__traceback__)][-8:]
            row={'rep':rep,'id':case['id'],'group':case['group'],'axis':case['axis'],'category':case['category'],'request':case['request'],'expected_intent':case['intent'],'raw_intent':out.get('intent','ERROR'),'effective_intent':eff,'is_followup':out.get('is_followup'),'route':route,'case_pass':not error and all(checks.values()),'failure_stage':stage if not error else 'execution','checks':checks,'updates':updates,'standalone_question':standalone,'after_drop':after_drop,'final_question':final_q,'rule_reason':reason,'reason_missing':bool(out and not str(out.get('reason') or '').strip()),'error_stage':error_stage if error else '', 'error_trace':error_trace,'error_type':error,'seconds':round(time.perf_counter()-t,3)}
            rows.append(row); p=paired(case,row,context)
            if p is not None: pairs.append(p)
            dump(dest/'evidence'/f"{case['id']}_r{rep}.json",{'case':case,'output':out,'result':row,'paired':p})
            print(f"[LLM] {case['id']} r{rep} {row['case_pass']} raw={row['raw_intent']} effective={eff} stage={row['failure_stage']}",flush=True)
    ir=intent_rows(rows); csv_rows(dest/'observations.csv',ir); csv_rows(dest/'context_ablation.csv',pairs); dump(dest/'results.json',rows); dump(dest/'metrics.json',ec.llm_stats(rows))
    return {'intent':intent_audit(ir),'context':pair_stats(pairs),'execution_errors':sum(bool(r['error_type']) for r in rows),'diagnostics':{'reason_missing':sum(r['reason_missing'] for r in rows),'error_stages':dict(Counter(r['error_stage'] for r in rows if r['error_type']))}}


def run_new_grounding(cases, repeat, dest):
    # 신규 문항은 정확히 한 개의 COUNT 값이 들어 있는 표를 요구한다.
    from common.db_client import get_analysis_connection
    from agent_system.orchestrator.registry import AgentRequest
    from agent_system.agents.general_analysis_agent import run as ga_run
    from env.model_settings import get_request_config, model_request
    con=get_analysis_connection()
    try: refs={c[0]:int(con.execute(c[3]).fetchone()[0]) for c in cases}
    finally: con.close()
    rows=[]
    with model_request():
        cfg=get_request_config().public()
        for rep in range(1,repeat+1):
            for cid,q,_,sql in cases:
                t=time.perf_counter(); err=''; answered=False; found=None; shape=None; query=''; answer=''; answer_has_value=False
                try:
                    res=ga_run(AgentRequest(question=q,user_question=q,llm_config=cfg)); df=res.get('dataframe')
                    answer=str(res.get('final_answer') or ''); query=str(res.get('sql_query') or '')
                    answered=bool(answer.strip()) and not res.get('error')
                    if df is not None:
                        shape=list(df.shape)
                        if tuple(shape)==(1,1):
                            try: found=float(df.iloc[0,0])
                            except (TypeError,ValueError): pass
                    answer_has_value=any(n==refs[cid] for n in ea.text_numbers(answer))
                except Exception as exc: err=type(exc).__name__
                ok=bool(not err and answered and found==refs[cid])
                row=ea.make_row('new_analysis',cid,q,{'answered':bool(answered),'value_match':ok,'answer_contains_expected_number':bool(answer_has_value)}, {'expected':refs[cid],'observed_scalar':found,'table_shape':shape,'reference_sql':sql,'agent_sql':query,'answer_excerpt':answer},rep,err,time.perf_counter()-t)
                rows.append(row); dump(dest/'evidence'/f'{cid}_r{rep}.json',row)
                print(f'[NEW_GROUNDING] {cid} r{rep} expected={refs[cid]} observed={found} value_match={ok}',flush=True)
    return rows,{'references':refs,'model':cfg,'grading':'정확한 단일 COUNT 표 비교; 답변 숫자 포함은 별도 검사이며 의미적 정확성은 수동 검토 필요'}


def run_grounding(dest,repeat,new_cases):
    # 기존 지표 정의를 유지하고 새 SQL 문제는 별도 집계한다.
    dest.mkdir(parents=True,exist_ok=True)
    a,extra=ea.run_analysis(repeat)
    d=dest/'original'; dump(d/'results.json',a); dump(d/'context.json',extra); dump(d/'reference_sql.json',[{'id':c[0],'request':c[1],'sql':c[3]} for c in ea.ANALYSIS_CASES]); csv_rows(d/'observations.csv',a)
    n,extra=run_new_grounding(new_cases,repeat,dest/'new')
    d=dest/'new'; dump(d/'results.json',n); dump(d/'context.json',extra); csv_rows(d/'observations.csv',n)
    tools,extra=ea.run_tools(); dump(dest/'tools'/'results.json',tools); dump(dest/'tools'/'context.json',extra); csv_rows(dest/'tools'/'observations.csv',tools)
    return {'original':grounding_stats(a,tools),'new_analysis_only':grounding_stats(n,[]),'new_answer_number_check':rate([{'ok':r['checks'].get('answer_contains_expected_number')} for r in n],'ok'),'execution_errors':sum(bool(r.get('error_type')) for r in a+n+tools)}


class Tee:
    def __init__(self,stream,file): self.stream,self.file=stream,file
    def write(self,s): self.stream.write(s); self.file.write(s); self.file.flush(); return len(s)
    def flush(self): self.stream.flush(); self.file.flush()


def main():
    p=argparse.ArgumentParser(description=__doc__); p.add_argument('--allow-api',action='store_true'); p.add_argument('--repeat',type=int,default=3); p.add_argument('--rerun-original-llm',action='store_true'); p.add_argument('--mode',choices=['all','historical','llm','grounding'],default='all'); args=p.parse_args()
    if args.repeat<1: p.error('repeat >= 1')
    dataset=ec.read_json(DATA); cases=dataset['llm']; new_sql=[tuple(x) for x in dataset['analysis']]
    if args.mode!='historical' and not args.allow_api:
        print(f'[DRY RUN] 신규 대화 {len(cases)}문항, 분석 기존 12 + 신규 {len(new_sql)}문항, 반복 {args.repeat}. --allow-api 필요.'); return
    # 추적 전송을 막기 위해 자식 실행 환경에서 명시적으로 끈다.
    for k in ('LANGSMITH_TRACING','LANGCHAIN_TRACING_V2','LANGCHAIN_TRACING'): os.environ[k]='false'
    tag='agent_performance_'+datetime.now().strftime('%Y%m%d_%H%M%S')+'_'+uuid.uuid4().hex[:6]; dest=BASE/'runs'/tag; dest.mkdir(parents=True)
    summary={'status':'running','policy_version':'minimal_reason_default_v1','mode':args.mode,'repeat':args.repeat,'dataset_sha256':digest(DATA),'script_sha256':digest(Path(__file__)),'started':datetime.now().isoformat(),'argv':sys.argv[1:]}
    tracked=['evaluation_metrics/eval_core.py','evaluation_metrics/eval_areas.py','evaluation_metrics/cart_eval.py','agent_system/orchestrator/settings.py','agent_system/orchestrator/tools/context.py','agent_system/orchestrator/tools/intent.py','agent_system/orchestrator/tools/routing.py','agent_system/orchestrator/orchestrator.py','agent_system/agents/general_analysis_agent.py','env/model_settings.py','agent_system/analysis/nodes.py','agent_system/analysis/sql_semantic_rules.py','common/source_docs/hm/data.md']
    summary['source_hashes']={s:digest(ROOT/s) for s in tracked if (ROOT/s).is_file()}; summary['git_commit']=ec.git('rev-parse','HEAD'); summary['git_status']=ec.git('status','--short')
    shutil.copy2(DATA,dest/'frozen_dataset.json'); shutil.copy2(__file__,dest/'evaluate_agent_performance.py')
    for s in tracked:
        if (ROOT/s).is_file() and not s.startswith('env/'):
            target=dest/'source'/s; target.parent.mkdir(parents=True,exist_ok=True); shutil.copy2(ROOT/s,target)
    original=sys.stdout; code=0
    with (dest/'terminal.log').open('w',encoding='utf-8') as log:
        sys.stdout=Tee(original,log)
        try:
            print('[START]',tag,flush=True)
            if args.mode in ('all','historical'): summary['historical']=historical(dest); dump(dest/'summary.json',summary); print('[HISTORICAL_DONE]',json.dumps(summary['historical'],ensure_ascii=False),flush=True)
            if args.mode in ('all','llm'):
                summary['new_llm']=run_llm(cases,args.repeat,dest/'new_llm'); dump(dest/'summary.json',summary)
                if args.rerun_original_llm: summary['original_llm_rerun']=run_llm(ec.read_json(BASE/'results'/OLD['llm']/'cases_snapshot.json'),args.repeat,dest/'original_llm_rerun'); dump(dest/'summary.json',summary)
            if args.mode in ('all','grounding'): summary['grounding']=run_grounding(dest/'grounding',args.repeat,new_sql)
            summary['status']='complete_with_execution_errors' if any(isinstance(v,dict) and v.get('execution_errors',0) for v in summary.values()) else 'complete'; print('[COMPLETE]',summary['status'],flush=True)
        except (Exception,KeyboardInterrupt) as exc:
            summary['status']='partial_or_failed'; summary['error_type']=type(exc).__name__; print('[ERROR]',type(exc).__name__,flush=True); print('[ERROR_LOCATION]',[(Path(f.filename).name,f.lineno,f.name) for f in traceback.extract_tb(exc.__traceback__)],flush=True); code=1
        finally:
            summary['finished']=datetime.now().isoformat(); dump(dest/'summary.json',summary); sys.stdout=original
    output=BASE/(tag+'_results.zip')
    with zipfile.ZipFile(output,'w',zipfile.ZIP_DEFLATED) as z:
        for f in sorted(dest.rglob('*')):
            if f.is_file(): z.write(f,f.relative_to(dest))
    print('[RESULT_ZIP]',output,flush=True)
    return code

if __name__=='__main__': raise SystemExit(main())
