"""V4.29K 보고서 보강, 카피 분리, 표 분할 방지 검증."""
import json
from pathlib import Path
from agent_system.tools.reporting import campaign_report_tools as report
from agent_system.tools.reporting.builders import _approved_copy_blocks
from shared_analysis.market.price_quality import render_metrics


def _run():
    return {'report_draft': {'text': 'original'}, 'category_market': {'ranked_evidence': {
        'related_reviews': 881, 'aspects': [{'label':'핏·사이즈','mentions':426}, {'label':'가벼움','mentions':344},
                                           {'label':'색감','mentions':333}]}}}


def test_mixed_revision_keeps_earlier_naver_and_adds_musinsa(monkeypatch):
    run=_run()
    campaign={}
    base='1. 제안 요약\n\n3. 제안 상품 구성 조건 및 콘텐츠 소구점\n'
    monkeypatch.setattr(report,'build_draft',lambda *_: base)
    monkeypatch.setattr(report,'_verified_naver_note',lambda *_:'네이버 상대 관심도 +197.08%')
    first=report.revise_draft(run,campaign,'네이버 트렌드 근거 추가해줘')
    run['report_draft']['text']=first
    second=report.revise_draft(run,campaign,'무신사 리뷰 관심사별 건수 비율도 추가해줘')
    assert '네이버 상대 관심도 +197.08%' in second
    assert '핏·사이즈: 426건 (48.4%)' in second
    assert '가벼움: 344건 (39.0%)' in second
    assert second.count('네이버 상대 관심도 +197.08%')==1
    run['report_draft']['text']=second
    assert report.revise_draft(run,campaign,'무신사 리뷰 다시 보완해줘').count('핏·사이즈: 426건')==1


def test_two_sources_in_one_request(monkeypatch):
    run=_run()
    monkeypatch.setattr(report,'build_draft',lambda *_:'\n3. 제안 상품 구성 조건 및 콘텐츠 소구점\n')
    monkeypatch.setattr(report,'_verified_naver_note',lambda *_:'네이버 지표')
    text=report.revise_draft(run,{},'네이버와 무신사 관심사 근거를 동시에 넣어줘')
    assert '네이버 지표' in text and '색감: 333건 (37.8%)' in text


def test_missing_musinsa_evidence_is_explicit():
    assert '검증된 건수' in report._verified_musinsa_note({})[0]


def test_slack_full_copy_has_line_breaks():
    value=json.dumps({'headline':'겨울의 무드','subcopies':['첫 번째 본문','두 번째 본문']},ensure_ascii=False)
    assert report._full_copy(value)=='겨울의 무드\n첫 번째 본문\n두 번째 본문'


def test_word_headline_is_own_block():
    blocks=_approved_copy_blocks({'headline':'겨울의 무드','subcopies':['첫 번째 본문','두 번째 본문']})
    assert [x.text for x in blocks[1:4]]==['겨울의 무드','첫 번째 본문','두 번째 본문']


def test_metric_formatting_preserves_fractional_quartiles():
    evidence={'sample_products':2,'metrics':{},'discount_check':{'comparable':0,'difference_over_1pp':0},'note':'검증 완료'}
    for key in ('price','best_price','original_price','discount_rate','rating','review_count'):
        evidence['metrics'][key]={'median':156800.0,'q1':123.5,'q3':247050.0,'valid':2}
    lines=render_metrics(evidence)
    assert '156,800원' in lines[0] and '123.50~247,050원' in lines[0]
    assert '7.50%' not in lines[0]


def test_no_report_modification_when_unsupported(monkeypatch):
    run=_run(); original=run['report_draft']['text']
    import pytest
    with pytest.raises(ValueError):report.revise_draft(run,{},'글꼴을 모두 바꿔줘')
    assert run['report_draft']['text']==original


def test_mixed_unsupported_requests_do_not_partially_apply():
    import pytest
    run=_run()
    with pytest.raises(ValueError, match='처리할 수 없는'):
        report.revise_draft(run,{},'네이버 근거 추가하고 글꼴도 바꿔줘')
    assert run['report_draft']['text']=='original'
