"""의도 판단 오류 집중 진단. 운영 파일을 수정하지 않고 기존 평가 입력만 재호출한다."""
import argparse
import collections
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import time
import traceback
import uuid
import zipfile
from datetime import datetime

BASE = Path(__file__).resolve().parent
ROOT = BASE.parent
sys.path.insert(0, str(ROOT))
IDS = {'I01', 'I05', 'I06', 'I07', 'I15', 'I20', 'C22', 'N03'}


def safe_text(value):
    # 흔한 인증정보 패턴을 가린다. 모든 민감정보를 검출하는 것은 아니다.
    s = str(value)
    s = re.sub(r'(?i)\b(?:sk-[a-z0-9_-]{12,}|xox[a-z]-[a-z0-9-]{12,})\b', '[REDACTED]', s)
    s = re.sub(r'(?i)(bearer\s+)[^\s,;]+', r'\1[REDACTED]', s)
    return s[:2500]


def write_json(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2, default=str), encoding='utf-8')


def read_cases():
    old = BASE / 'results' / 'llm_20261125_185554_8f93' / 'cases_snapshot.json'
    new = BASE / 'datasets' / 'presentation_holdout_v1.json'
    cases = json.loads(old.read_text(encoding='utf-8')) + json.loads(new.read_text(encoding='utf-8'))['llm']
    selected = [c for c in cases if c['id'] in IDS]
    if len(selected) != len(IDS) or {c['id'] for c in selected} != IDS:
        raise ValueError('진단 문항 목록 불일치')
    return selected


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--allow-api', action='store_true')
    p.add_argument('--repeat', type=int, default=2)
    p.add_argument('--retry-limit', type=int, default=0, help='10에서 반복 오류 발생 시에만 별도 비교 호출. 기본 비활성')
    args = p.parse_args()
    if args.repeat < 1 or (args.retry_limit and args.retry_limit <= 10):
        p.error('repeat >= 1; retry-limit은 0 또는 10 초과')
    cases = read_cases()
    if not args.allow_api:
        print(f'[DRY RUN] {len(cases)}문항 x {args.repeat}회. 실제 API 호출은 --allow-api 필요')
        return 0
    for key in ('LANGSMITH_TRACING','LANGCHAIN_TRACING_V2','LANGCHAIN_TRACING'):
        os.environ[key] = 'false'
    from cart_eval import NOW
    from agent_system.orchestrator.tools import context, intent
    from env.model_settings import get_request_config
    from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
    from langchain_core.callbacks import BaseCallbackHandler

    class Trace(BaseCallbackHandler):
        def __init__(self):
            self.events = []
            self.seen_messages = set()

        def on_llm_end(self, response, **kwargs):
            try:
                for group in response.generations:
                    for gen in group:
                        msg = getattr(gen, 'message', None)
                        calls = []
                        for call in getattr(msg, 'tool_calls', []) or []:
                            name = call.get('name')
                            item = {'name': name, 'argument_keys': sorted(call.get('args', {}).keys()) if isinstance(call.get('args'), dict) else []}
                            if name == intent.IntentDecision.__name__:
                                try:
                                    intent.IntentDecision.model_validate(call.get('args'))
                                    item['schema_valid'] = True
                                except Exception as exc:
                                    item['schema_valid'] = False
                                    # 검증 오류 위치와 유형만 기록: 실제 입력값은 제외한다.
                                    item['validation_errors'] = [{'loc': e.get('loc'), 'type': e.get('type')} for e in exc.errors()] if hasattr(exc, 'errors') else [{'type': type(exc).__name__}]
                            calls.append(item)
                        self.events.append({'event': 'llm_end', 'tool_calls': calls, 'invalid_tool_call_count': len(getattr(msg,'invalid_tool_calls',[]) or []), 'finish_reason': (getattr(msg,'response_metadata',{}) or {}).get('finish_reason'), 'has_text': bool(getattr(msg,'content',None))})
            except Exception as exc:
                self.events.append({'event': 'trace_error', 'type': type(exc).__name__})

        def on_chain_end(self, outputs, **kwargs):
            # 내부 구조화 출력 재시도 안내가 ToolMessage에 남는 경우만 수집한다.
            def visit(obj, depth=0):
                if depth > 5:
                    return
                if isinstance(obj, ToolMessage):
                    key = (getattr(obj,'id',None), getattr(obj,'tool_call_id',None), str(obj.content))
                    if key not in self.seen_messages:
                        self.seen_messages.add(key)
                        self.events.append({'event':'tool_message','name':getattr(obj,'name',None),'status':getattr(obj,'status',None),'content':safe_text(obj.content)})
                elif isinstance(obj, dict):
                    for k,v in obj.items():
                        if k not in ('config','metadata','context'):
                            visit(v, depth+1)
                elif isinstance(obj, (list,tuple)):
                    for v in obj:
                        visit(v, depth+1)
            try:
                visit(outputs)
            except Exception as exc:
                self.events.append({'event':'trace_error','type':type(exc).__name__})

        def on_llm_error(self, error, **kwargs):
            self.events.append({'event':'llm_error','type':type(error).__name__,'message':safe_text(error)})

    cfg = get_request_config()
    agent = intent.get_intent_agent(cfg)
    tag = 'intent_recursion_diagnostic_'+datetime.now().strftime('%Y%m%d_%H%M%S')+'_'+uuid.uuid4().hex[:6]
    dest = BASE / 'runs' / tag
    dest.mkdir(parents=True)
    metadata = {'model_config':cfg.public(),'fixed_context_time':NOW.isoformat(),'prompt_sha256':hashlib.sha256(intent.build_intent_prompt().encode()).hexdigest(),'repeat':args.repeat,'ids':sorted(IDS),'primary_limit':10,'retry_limit':args.retry_limit,'scope':'의도 판단만 호출. 라우팅·DB·Slack 실행 제외. 재호출은 독립 표본이며 기존 오류를 복구하거나 대체하지 않음.'}
    write_json(dest/'metadata.json', metadata)
    rows = []
    with (dest/'terminal.log').open('w',encoding='utf-8') as log:
        def emit(message):
            print(message,flush=True)
            log.write(message+'\n'); log.flush()
        def attempt(case, rep, limit):
            history = [(HumanMessage if role=='user' else AIMessage)(content=text) for role,text in case.get('history',[])]
            prompt = context.manage_context(case['request'], history, case.get('last_analysis'), case.get('campaign'), None, now=NOW)
            trace = Trace()
            row = {'id':case['id'],'rep':rep,'limit':limit,'expected_intent':case['intent'],'request':case['request'],'error_type':'','stage':'intent_invoke','prompt_sha256':hashlib.sha256(prompt.encode()).hexdigest()}
            start = time.perf_counter()
            try:
                result = agent.invoke({'messages':[HumanMessage(content=prompt)]}, config={'recursion_limit':limit,'callbacks':[trace]})
                decision = result.get('structured_response')
                if decision is None:
                    raise ValueError('missing_structured_output')
                row['decision'] = decision.model_dump()
                row['raw_correct'] = decision.intent == case['intent']
            except Exception as exc:
                row['error_type'] = type(exc).__name__
                row['error_message'] = safe_text(exc)
                row['traceback'] = [{'file':Path(f.filename).name,'line':f.lineno,'function':f.name} for f in traceback.extract_tb(exc.__traceback__)]
                row['raw_correct'] = False
            row['seconds'] = round(time.perf_counter()-start,3)
            row['events'] = trace.events
            row['llm_end_events'] = sum(e['event']=='llm_end' for e in trace.events)
            rows.append(row)
            write_json(dest/f"{case['id']}_r{rep}_limit{limit}.json",row)
            emit(f"[CASE] {case['id']} r{rep} limit={limit} error={row['error_type'] or '-'} llm_end={row['llm_end_events']} seconds={row['seconds']}")
            return row
        status='complete'
        try:
            for rep in range(1,args.repeat+1):
                for case in cases:
                    r=attempt(case,rep,10)
                    if args.retry_limit and r['error_type']=='GraphRecursionError':
                        attempt(case,rep,args.retry_limit)
        except (Exception,KeyboardInterrupt) as exc:
            status='partial'
            emit(f'[ABORT] {type(exc).__name__}: {safe_text(exc)}')
        finally:
            groups={}
            for limit in sorted({r['limit'] for r in rows}):
                group=[r for r in rows if r['limit']==limit]
                groups[str(limit)]={'attempts':len(group),'errors':dict(collections.Counter(r['error_type'] for r in group if r['error_type'])),'raw_correct':sum(r['raw_correct'] for r in group),'llm_end_events':sum(r['llm_end_events'] for r in group)}
            write_json(dest/'summary.json',{'status':status,'by_limit':groups,'planned_primary':len(cases)*args.repeat})
            write_json(dest/'results.json',rows)
            emit('[COMPLETE] '+status)
    output=BASE/(tag+'_results.zip')
    with zipfile.ZipFile(output,'w',zipfile.ZIP_DEFLATED) as z:
        for f in sorted(dest.iterdir()):
            if f.is_file(): z.write(f,f.name)
        z.write(__file__,Path(__file__).name)
    print('[RESULT_ZIP]',output)
    return 0 if status=='complete' else 1

if __name__=='__main__':
    raise SystemExit(main())
