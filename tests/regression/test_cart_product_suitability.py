"""V4.20 상품 유형 검토·자동 승인 차단: DB/Slack 없이 합성 데이터로 검증."""
import pandas as pd
import pytest

from agent_system.tools.campaign.product_selection_tools import evaluate_suitability
from agent_system.tools.campaign.product_selection_tools import choose_products, build_verified_step8
from agent_system.tools.campaign.category_approval import validated_updates


def data():
    specs = [
        ('1', 'AA', 'Lightweight padded jacket', 'Lightweight padded jacket', 'Black', 40),
        ('2', 'BB', 'Warm shacket', 'Lightly padded outer jacket', 'Black', 900),
        ('3', 'CC', 'Classic parka', 'Lightweight padded jacket with hood', 'Greenish Khaki', 500),
        ('4', 'DD', 'Lightweight padded jacket', 'Lightly padded jacket', 'Greenish Khaki', 30),
        ('5', 'EE', 'Heavyweight padded coat', 'Heavily padded lightweight coat', 'Black', 1000),
        ('6', 'FF', 'Lightweight jacket', 'Zip down the front only', 'Black', 800),
    ]
    articles = pd.DataFrame([{'article_id': i, 'product_code': code, 'prod_name': name,
        'detail_desc': detail, 'colour_group_name': color, 'product_type_name': 'Jacket',
        'garment_group_name': 'Outdoor', 'index_group_name': 'Ladieswear'}
        for i, code, name, detail, color, amount in specs])
    purchases = pd.DataFrame([{'article_id':i, 'winter_online_purchases': amount,
                               'winter_online_customers': 10} for i,_,_,_,_,amount in specs])
    return articles, purchases


def test_conflicting_names_separate_from_high_sales():
    rows = choose_products(*data(), '아우터', subtype='경량패딩', colors=['Black','Greenish Khaki'])
    assert rows.article_id.tolist() == ['0000000001', '0000000004']
    assert set(rows.suitability_status) == {'rule_matched'}
    assert rows.winter_online_purchases.tolist() == [40,30]


def test_ambiguity_is_not_claimed_as_lightweight_performance():
    reason = evaluate_suitability({'prod_name':'Classic parka',
                'detail_desc':'Lightweight padded jacket with hood'}, '경량패딩')
    assert reason['suitability_status'] == 'review_required'
    assert '충돌' in reason['suitability_evidence']
    assert evaluate_suitability({'prod_name':'Lightweight jacket',
                 'detail_desc':'Zip down the front'}, '경량패딩')['suitability_status'] == 'review_required'


def test_non_subtype_candidate_remains_category_only():
    rows = choose_products(*data(),'아우터',limit=2)
    assert len(rows) == 2
    assert set(rows.suitability_status) == {'category_only'}


def test_review_rows_preserved_with_no_unverified_auto_approval(monkeypatch):
    from agent_system.tools.campaign import product_selection_tools as verified_products
    monkeypatch.setattr(verified_products, 'load_purchase_inputs', lambda **kw: data())
    result = build_verified_step8('아우터', subtype='경량패딩',colors=['Black','Greenish Khaki'])
    assert len(result['review_candidate_rows']) == 2
    assert {r['article_id'] for r in result['review_candidate_rows']} == {'0000000002','0000000003'}
    assert len(result['product_result']['search_products']['rows']) == 2
    assert '유형 확인 필요' in result['final_answer']


def test_missing_color_blocks_without_filling_from_reviews(monkeypatch):
    from agent_system.tools.campaign import product_selection_tools as verified_products
    articles, purchases = data()
    articles = articles.loc[articles.article_id != '4']
    purchases = purchases.loc[purchases.article_id != '4']
    monkeypatch.setattr(verified_products, 'load_purchase_inputs', lambda **kw: (articles,purchases))
    result = build_verified_step8('아우터',subtype='경량패딩',colors=['Black','Greenish Khaki'])
    assert result['product_result']['search_products']['rows'] == []
    assert 'Greenish Khaki' in result['final_answer']
    assert result['review_candidate_rows']


def test_review_required_cannot_pass_approval_gate():
    run = {'review_category':'아우터','subtype_flow':True,'selected_subtype':'경량패딩',
           'selected_colors':['Black'],'verified_candidate_ids':['0000000002'],
           'verified_candidate_rows':[{'article_id':'0000000002','selected_subtype':'경량패딩',
                'keyword_match_verified':True,'suitability_status':'review_required',
                'colour_group_name':'Black'}]}
    with pytest.raises(ValueError, match='검증'):
        validated_updates(run,'아우터')
