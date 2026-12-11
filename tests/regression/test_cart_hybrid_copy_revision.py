"""V4.29P 회귀 테스트. 외부 LLM은 모의 함수로 대체."""
import importlib.util
from pathlib import Path

import pytest

try:
    # 프로젝트에 패치를 적용한 뒤에는 실제 설치된 모듈을 테스트한다.
    from agent_system.tools.content import hybrid_copy_revision as mod
except ModuleNotFoundError:
    # 패치 폴더 자체를 단독 검증할 때는 동봉된 모듈을 사용한다.
    spec = importlib.util.spec_from_file_location("hybrid_copy_revision", Path(__file__).resolve().parents[2] / "agent_system/tools/content/hybrid_copy_revision.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)


def _base():
    return {'status':'verified','subtype':'경량패딩', 'colors':['Black','Greenish Khaki'],
            'points':['색상별 스타일링 선택','상품별 디자인 상세 비교'],
            'candidates':[{'headline':f'기존 제목 {i}', 'subcopies':[f'기존 본문 {i} 앞',f'기존 본문 {i} 뒤'],
                           'description':f'기존 본문 {i} 앞','tone':'일상','basis':['색상별 스타일링 선택','상품별 디자인 상세 비교'], 'verified':True}
                          for i in range(1,4)]}


def test_exact_headline_and_style_body_independent(monkeypatch):
    def fake(**kwargs):
        title=kwargs['old']['headline']
        return {'headline':'원치 않는 AI 제목', 'subcopies':[f'완전히 새 본문 {title} 첫째',f'완전히 새 본문 {title} 둘째']}
    monkeypatch.setattr(mod,'_rewrite_style',fake)
    prompt=("1안은 제목을 '겨울의 포근한 순간'으로 바꾸고 본문도 따뜻하고 감성적인 분위기로 새로 작성해줘. "
            "3안은 제목을 'WINTER EDIT 2026'으로 바꾸고 본문도 짧고 세련된 프리미엄 패션 매거진 스타일로 새로 작성해줘. "
            "2안은 제목과 본문 모두 그대로 유지해줘.")
    original=_base(); result=mod.regenerate_copy(original,prompt)
    assert result['revision_targets']==[1,3]
    assert result['candidates'][0]['headline']=='겨울의 포근한 순간'
    assert result['candidates'][2]['headline']=='WINTER EDIT 2026'
    assert result['candidates'][1]==original['candidates'][1]
    assert result['candidates'][0]['subcopies'] != original['candidates'][0]['subcopies']
    assert result['candidates'][2]['subcopies'] != original['candidates'][2]['subcopies']
    assert result['revision_steps'][0]['engine']=='v429p'
    assert result['revision_steps'][0]['outputs']['3']['headline']=='WINTER EDIT 2026'


def test_exact_title_does_not_use_llm(monkeypatch):
    def deny(**kwargs):
        raise AssertionError('정확한 문구 변경에 LLM 호출 금지')
    monkeypatch.setattr(mod,'_rewrite_style',deny)
    result=mod.regenerate_copy(_base(),"3안 제목을 'WINTER EDIT 2026'으로 바꿔줘. 2안은 그대로 유지해줘")
    assert result['candidates'][2]['headline']=='WINTER EDIT 2026'
    assert result['candidates'][0]['headline']=='기존 제목 1'
    assert result['candidates'][1]['headline']=='기존 제목 2'


def test_failed_style_does_not_claim_success(monkeypatch):
    monkeypatch.setattr(mod,'_rewrite_style',lambda **kwargs:{'headline':kwargs['old']['headline'],'subcopies':kwargs['old']['subcopies']})
    with pytest.raises(ValueError,match='본문을 다시 작성하지 못했습니다'):
        mod.regenerate_copy(_base(),'1안은 본문을 감성적으로 다시 작성해줘')


def test_saved_outputs_replay_without_llm(monkeypatch):
    monkeypatch.setattr(mod,'_rewrite_style',lambda **kw:{'headline':'무시할 제목','subcopies':['새로운 본문 하나','새로운 본문 둘']})
    result=mod.regenerate_copy(_base(),"3안 제목을 'WINTER EDIT 2026'으로 바꾸고 본문도 프리미엄 스타일로 작성해줘")
    monkeypatch.setattr(mod,'_rewrite_style',lambda **kw:(_ for _ in ()).throw(AssertionError('replay must not call LLM')))
    # 엔진 재생에서는 저장된 수정값만 활용한다.
    rebuilt=mod._apply_step(_base(),result['revision_feedback'],previous_revision=0,saved_outputs=result['revision_steps'][0]['outputs'])
    assert rebuilt==result


def test_preserve_all_rejected():
    with pytest.raises(ValueError,match='모든 안을 유지'):
        mod.regenerate_copy(_base(),'1안 그대로 유지 2안 그대로 유지 3안 그대로 유지')


def test_exact_body_is_verbatim_and_untouched_option(monkeypatch):
    monkeypatch.setattr(mod, '_rewrite_style', lambda **kwargs: (_ for _ in ()).throw(AssertionError('LLM 호출 불필요')))
    result = mod.regenerate_copy(_base(), "1안 본문을 'Black과 Greenish Khaki의 두 가지 무드.'로 바꿔줘. 2안은 그대로 유지해줘")
    assert result['candidates'][0]['subcopies'][0] == 'Black과 Greenish Khaki의 두 가지 무드.'
    assert result['candidates'][0]['subcopies'][1] == '기존 본문 1 뒤'
    assert result['candidates'][1]['headline'] == '기존 제목 2'


def test_unverified_discount_rejected():
    with pytest.raises(ValueError, match='검증되지 않은'):
        mod.regenerate_copy(_base(), "1안 제목을 '50% 할인'으로 바꿔줘")


def test_conjoined_targets_1_and_3(monkeypatch):
    monkeypatch.setattr(
        mod,
        '_rewrite_style',
        lambda **kwargs: {
            'headline': kwargs['old']['headline'],
            'subcopies': ['새 본문 첫째', '새 본문 둘째'],
        },
    )
    original = _base()
    result = mod.regenerate_copy(
        original,
        '1안과 3안은 본문을 감성적인 스타일로 바꾸고 2안은 그대로 유지해줘',
    )
    assert result['revision_targets'] == [1, 3]
    assert result['candidates'][1] == original['candidates'][1]
    assert result['candidates'][0]['subcopies'] != original['candidates'][0]['subcopies']
    assert result['candidates'][2]['subcopies'] != original['candidates'][2]['subcopies']
