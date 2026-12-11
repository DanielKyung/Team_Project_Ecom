"""V4.29M: 최초 초안 필수 근거 및 수정 이력 보존 (합성 자료)."""
import json
from agent_system.tools.reporting import campaign_report_tools as report
from agent_system.orchestrator.tools import category_planning


def data():
    ids=['0775825001','0700429001']
    run={'verified_candidate_rows':[
        {'article_id':ids[0], 'prod_name':'Judy', 'colour_group_name':'Black','winter_online_purchases':285},
        {'article_id':ids[1], 'prod_name':'Arnica','colour_group_name':'Greenish Khaki','winter_online_purchases':34}],
        'category_market':{'naver_metrics':{'경량패딩':{'growth_percent':197.08,
            'prior_window':'2026-09-21 ~ 2026-10-12', 'recent_window':'2026-10-19 ~ 2026-11-09'}},
            'ranked_evidence':{'total_products':100,'related_products':40,'related_reviews':881,
                'aspects':[{'label':'핏·사이즈','mentions':426},{'label':'색감','mentions':333}]}}}
    campaign={'values':{'category':'아우터','subtype':'경량패딩','theme':'경량패딩',
        'colors':'Black, Greenish Khaki','products':', '.join(ids),
        'selling_points':json.dumps({'points':['색상별 스타일링 선택','상품별 디자인 상세 비교']}, ensure_ascii=False),
        'page':json.dumps({'headline':'Black·Greenish Khaki 무드','subcopies':['하나의 계절, 다채로운 스타일.']}, ensure_ascii=False)}}
    return run,campaign


def test_initial_report_contains_both_market_sources_without_request():
    run,campaign=data(); result=report.build_draft(run,campaign)
    assert '2.1. 네이버 검색 관심도 분석' in result
    assert '2.2. 무신사 경쟁 상품·리뷰 분석' in result
    assert '2.3. H&M 참고 사례 구매 합계 및 종합 판단' in result
    assert '+197.08%' in result
    assert '2026-09-21 ~ 2026-10-12' in result
    assert '핏·사이즈: 426건 (48.4%)' in result
    assert '색감: 333건 (37.8%)' in result
    assert 'H&M 과거 구매 사례' in result and '319건' in result
    assert '과거 구매' in result and '현재 판매량' in result
    assert 'Black·Greenish Khaki 무드\n하나의 계절' in result


def test_report_initial_evidence_is_preserved_after_revision():
    run,campaign=data(); base=report.build_draft(run,campaign)
    run['report_draft']={'text':base}
    result=report.revise_draft(run,campaign,'네이버 근거 추가해줘')
    assert result.count('핏·사이즈: 426건')==1
    assert result.count('+197.08%')==1
    assert result.count('319건')==1


def test_missing_evidence_is_not_fabricated():
    run,campaign=data();run['category_market']={}
    result=report.build_draft(run,campaign)
    assert '+197.08%' not in result and '881건' not in result
    assert '저장 근거가 없어' in result
    assert '확인이 필요합니다' in result


def test_approved_content_and_unconfirmed_items_remain():
    run,campaign=data(); result=report.build_draft(run,campaign)
    assert '색상별 스타일링 선택' in result
    assert '실제 판매 상품' in result
    assert '고객별 메시지 발송은 금지' in result
