from copy import deepcopy
from types import SimpleNamespace
import pytest
import pandas as pd
from agent_system.tools.targeting import audience_tools as a; from agent_system.tools.targeting import prediction_tools as legacy

@pytest.mark.parametrize("text,expected", [("20~30대 고객",(20,39)),("30대",(30,39)),("25~34세",(25,34)),("2030대",(20,39))])
def test_parse(text,expected):
    assert tuple(a.parse_age(text).values())==expected

def test_population():
    frame=pd.DataFrame({"customer_id":list("abcdef"),"age":[19,20,39,40,None,30]})
    class Con:
        def execute(self,sql,params):
            assert "hm.customers" in sql and "hm.transactions" in sql
            return SimpleNamespace(df=lambda:frame)
    ids,counts=a.load_population(SimpleNamespace(con=Con()),legacy.DATE,a.parse_age("20~30대"))
    assert ids==["b","c","f"] and counts==dict(before_age=6,after_age=3,outside_age=2,unknown_age=1)

def state():
    return {"workflow":"trend_planning","run_id":"test","status":"done","request":"20~30대 고객","page_preview":{"status":"approved","revision":1},"campaign_target_r39":{"status":"confirmed","total":55},"report_sent_r39":{"id":"old"},"segment_copy_r41":{"approved":True}}, {"values":{"page":"approved","products":"123","target":"old","report":"old"}}

def test_reselection_failure_preserves_original():
    run,c=state(); old=deepcopy((run,c))
    def fail(*args,**kwargs): raise RuntimeError("DB unavailable")
    with pytest.raises(RuntimeError): a.prepare_reselection(run,c,a.parse_age("30대"),17,fail,None)
    assert (run,c)==old

def test_completed_reselection_success():
    run,c=state(); old=deepcopy((run,c)); scope=a.parse_age("30대")
    def score(c,r,root):
        assert r["status"]=="running" and r["run_id"]==run["run_id"]
        return {"status":"review","policy":"r40_v1","fingerprint":legacy.fingerprint(c,r),"audience":scope,"audience_counts":dict(before_age=3,after_age=2,outside_age=1,unknown_age=0),"combos":[{"total":2}]}
    r,new=a.prepare_reselection(run,c,scope,17,score,None)
    assert (run,c)==old and r["page_preview"]==run["page_preview"]
    assert not r["segment_copy_r41"] and "report_sent_r39" not in r and "report" not in new["values"]
    assert a.current_target(r["campaign_target_r39"],new,r)
    assert not a.current_target(r["campaign_target_r39"],c,run)

def test_ambiguous_scope_rejected():
    for value in ("20대 제외", "20대 40대", "고객 전체"):
        with pytest.raises(ValueError): a.parse_age(value)


# R42.6.1: 최초 요청과 이후 승인 검증에서 연령을 임의로 채우지 않는다.
def test_original_request_scope_is_preserved():
    request='3주 뒤부터 한 달간 20~30대 고객을 대상으로 겨울 여성 의류 온라인 기획전을 진행하려고 해. 주력 상품을 추천해줘.'
    run={'request':request}
    assert a.require_scope(run)=={'age_min':20,'age_max':39}
    # 후속 타깃 질문에는 연령이 없어도 최초 조건을 사용한다.
    assert a.require_scope(dict(run, last_question='고객 타깃 선정해줘'))==a.require_scope(run)
    with pytest.raises(ValueError): a.require_scope({'request':'겨울 기획전 시작'})
    assert a.require_scope(dict(run,target_audience={'age_min':30,'age_max':39}))=={'age_min':30,'age_max':39}

@pytest.mark.parametrize('mutation',['no_age','bad_counts','different_combo','wrong_proposal','wrong_scope','bad_proposal'])
def test_current_target_rejects_stale_or_incomplete_age_metadata(mutation):
    run,c=state(); scope=a.require_scope(run)
    counts=dict(before_age=120,after_age=100,outside_age=15,unknown_age=5)
    t=dict(policy='r40_v1',status='review',fingerprint=legacy.fingerprint(c,run),audience=scope,
           audience_counts=counts,combos=[{'total':100},{'total':100}],
           proposal=dict(population=100,audience=deepcopy(scope),audience_counts=deepcopy(counts)))
    assert a.current_target(t,c,run)
    if mutation=='no_age': t.pop('audience')
    if mutation=='bad_counts': t['audience_counts']['outside_age']=14
    if mutation=='different_combo': t['combos'][1]['total']=99
    if mutation=='wrong_proposal': t['proposal']['population']=99
    if mutation=='wrong_scope': run['target_audience']={'age_min':30,'age_max':39}
    if mutation=='bad_proposal': t['proposal']='invalid'
    assert not a.current_target(t,c,run)


def test_new_workflow_does_not_inherit_previous_audience():
    pytest.importorskip('langchain_core')
    pytest.importorskip('langgraph')
    from agent_system.orchestrator.tools.workflow import start_run
    old={'workflow':'trend_planning','status':'done','run_id':'old','target_audience':{'age_min':50,'age_max':59}}
    run,err=start_run('trend_planning','3주 뒤부터 한 달간 20~30대 고객을 대상으로 겨울 여성 의류 온라인 기획전을 진행하려고 해. 주력 상품을 추천해줘.',{},old)
    assert not err and run['run_id']!='old'
    assert run['target_audience']=={'age_min':20,'age_max':39}
    assert a.require_scope(run)==run['target_audience']
