import copy
import pytest
from agent_system.tools.content import hybrid_copy_revision as mod

def base():
    return {'status':'verified','subtype':'경량패딩','colors':['Black','Greenish Khaki'],'points':['색상별 스타일링 선택'],'candidates':[{'headline':f'기존 제목 {i}','subcopies':[f'기존 본문 {i} 앞',f'기존 본문 {i} 뒤']} for i in range(3)]}

def test_retry_and_replay(monkeypatch):
    calls=[]
    def fake(**kw):
        calls.append(kw['segment'])
        return {'headline':'새로운 겨울 스타일','subcopies':['최고의 선택' if len(calls)==1 else '겨울의 색상 선택','새로운 디자인 비교']}
    monkeypatch.setattr(mod,'_rewrite_style',fake)
    old=base(); snapshot=copy.deepcopy(old)
    result=mod.regenerate_copy(old,'1안은 감성적으로 바꿔줘')
    assert len(calls)==2 and '검증에 실패' in calls[1]
    assert old==snapshot and result['candidates'][1:]==old['candidates'][1:]
    assert result['revision']==1 and '최고의' not in str(result['candidates'])
    assert mod._apply_step(old,result['revision_feedback'],previous_revision=0,saved_outputs=result['revision_steps'][0]['outputs'])==result
    assert len(calls)==2

def test_exhaustion_atomic(monkeypatch):
    calls=[]
    def fake(**kw):
        calls.append(1)
        return {'headline':'새 제목','subcopies':['최고의 선택','새 본문']}
    monkeypatch.setattr(mod,'_rewrite_style',fake)
    old=base(); snapshot=copy.deepcopy(old)
    with pytest.raises(ValueError,match='검증되지 않은'):
        mod.regenerate_copy(old,'1안은 감성적으로 바꿔줘')
    assert len(calls)==3 and old==snapshot

def test_exact_banned_no_retry(monkeypatch):
    monkeypatch.setattr(mod,'_rewrite_style',lambda **kw: pytest.fail('LLM 호출 금지'))
    with pytest.raises(ValueError,match='검증되지 않은'):
        mod.regenerate_copy(base(),"1안 제목을 '최고의 선택'으로 바꿔줘")

def test_invalid_json_retry(monkeypatch):
    calls=[]
    def fake(**kw):
        calls.append(1)
        if len(calls)==1: raise ValueError('형식 오류')
        return {'headline':'새로운 겨울 제목','subcopies':['새로운 색상 선택','새로운 디자인 비교']}
    monkeypatch.setattr(mod,'_rewrite_style',fake)
    assert mod.regenerate_copy(base(),'1안은 감성적으로 바꿔줘')['revision']==1
    assert len(calls)==2
