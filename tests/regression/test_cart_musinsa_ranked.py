"""무신사 랭킹 근거: CSV 연결·성별 범위·리뷰 분모와 마케터 설명 검증."""
import pandas as pd

from agent_system.tools.campaign.musinsa_ranked_evidence import analyze_ranked, render_ranked
from agent_system.tools.content.copy_tools import selection_brief


def _data():
    p = pd.DataFrame([
        {'item_id': '1', 'ranking': 1, 'name': '[씬라이트] 여성 후드 재킷'},
        {'item_id': '2', 'ranking': 2, 'name': '푸퍼 패딩'},
        {'item_id': '3', 'ranking': 3, 'name': '울 코트'},
        {'item_id': '4', 'ranking': 4, 'name': '남성 경량패딩'},
    ])
    info = pd.DataFrame([
        {'item_id': '1', 'gender': '여'}, {'item_id': '2', 'gender': '공용'},
        {'item_id': '3', 'gender': '여'}, {'item_id': '4', 'gender': '남'},
    ])
    r = pd.DataFrame([
        {'item_id': '1', 'review_id': 'a', 'review': '가볍고 컬러가 좋아요'},
        {'item_id': '1', 'review_id': 'a', 'review': '가볍고 컬러가 좋아요'},
        {'item_id': '2', 'review_id': 'b', 'review': '사이즈가 크고 추워요'},
        {'item_id': '3', 'review_id': 'c', 'review': '코트가 좋아요'},
        {'item_id': '4', 'review_id': 'd', 'review': '아주 따뜻합니다'},
    ])
    return p, info, r


def test_ranking_gender_scope_and_review_join():
    e = analyze_ranked(*_data())
    assert e['total_products'] == 4
    assert e['eligible_products'] == 3
    assert e['related_products'] == 2
    assert e['lightweight_named_products'] == 1
    assert e['related_reviews'] == 2
    assert e['ranked_examples'][0]['rank'] == 1
    assert next(x for x in e['aspects'] if x['label'] == '가벼움')['mentions'] == 1
    assert '매출' in render_ranked(e)


def test_related_scope_not_confused_with_all_outer_reviews():
    e = analyze_ranked(*_data())
    assert '관련 상품에 연결된 수집 리뷰 2건' in render_ranked(e)
    assert all(x['denominator'] == 2 for x in e['aspects'])


def test_does_not_misread_shearling_as_lightweight():
    p, info, r = _data()
    p.loc[0, 'name'] = '시어링 재킷'
    e = analyze_ranked(p, info, r)
    assert e['lightweight_named_products'] == 0
    assert e['related_products'] == 1


def test_approval_brief_uses_ranking_evidence_only_when_supplied():
    e = analyze_ranked(*_data())
    summary = {'candidates': [{'label':'색상별 스타일링 선택'}, {'label':'상품별 디자인 상세 비교'}],
               'ranked_evidence': e}
    selection = {'points':['색상별 스타일링 선택', '상품별 디자인 상세 비교']}
    campaign = {'values': {'category':'아우터', 'subtype':'경량패딩', 'colors':'Black, Greenish Khaki'}}
    text = selection_brief(summary, selection, campaign, {})
    assert '무신사 상위 랭킹' in text
    assert '잠정 상품 2개' in text
    assert 'H&M 성능 증명으로 사용하지 않습니다' in text


def test_copy_uses_only_verified_hm_designs():
    import json
    from agent_system.tools.content.copy_tools import generate_candidates
    summary = {'ids':['0775825001'], 'candidates':[{'label':'색상별 스타일링 선택'}, {'label':'상품별 디자인 상세 비교'}],
               'verified_designs':[{'label':'스탠드칼라','matched_ids':['0775825001'],'products':1}]}
    campaign = {'values':{'category':'아우터','subtype':'경량패딩','colors':'Black','products':'0775825001',
                          'selling_points':json.dumps({'points':['색상별 스타일링 선택','상품별 디자인 상세 비교']})}}
    result = generate_candidates(summary, campaign)
    assert '스탠드칼라' in result['candidates'][1]['description']
    assert '후드' not in result['candidates'][1]['description']
