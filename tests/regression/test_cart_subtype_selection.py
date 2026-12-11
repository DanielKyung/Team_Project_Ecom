"""외부 DB 없이 세부 유형 추천 및 상품 선택 회귀 검사 (합성 데이터)."""
import pandas as pd
import pytest
from agent_system.tools.campaign.subtype_selection import build_options, parse_selection, ranked_keywords
from agent_system.tools.campaign.product_selection_tools import choose_products
from agent_system.tools.campaign.selection_request_tools import parse_category_review
from agent_system.tools.campaign.category_approval import validated_updates

@pytest.fixture
def sample():
    records = [
        ('1','a','Lightweight padded jacket','Black',100),
        ('2','a','Lightweight padded jacket','Light Beige',80),
        ('3','b','Pile jacket with zip down the front','Black',500),
        ('4','c','Long coat','Black',200),
        ('5','d','Lightweight jacket with zip down the front','Black',400),
        ('6','e','Padded jacket','White',300),
    ]
    articles = pd.DataFrame([dict(article_id=i, product_code=m, prod_name=n, detail_desc=n, colour_group_name=c, product_type_name='Coat' if 'coat' in n else 'Jacket', garment_group_name='Outdoor', index_group_name='Ladieswear') for i,m,n,c,p in records])
    purchases = pd.DataFrame([dict(article_id=i, winter_online_purchases=p, winter_online_customers=1) for i,m,n,c,p in records])
    return articles,purchases


def test_only_collected_keyword_is_recommended(sample):
    opts=build_options('아우터', {'경량패딩':{'recent_growth':.2}}, *sample)
    assert [o['keyword'] for o in opts]==['경량패딩']
    assert opts[0]['purchases']==180
    assert [c['name'] for c in opts[0]['colors']]==['Black','Light Beige']


def test_new_higher_growth_keyword_wins(sample):
    opts=build_options('아우터', {'경량패딩':{'recent_growth':.2},'코트':{'recent_growth':.3}},*sample)
    assert [o['keyword'] for o in opts]==['코트','경량패딩']


def test_insufficient_or_missing_match_not_recommended(sample):
    assert build_options('아우터', {'경량패딩':{'recent_growth':.09},'플리스':{'recent_growth':.5},'미분류':{'recent_growth':1}},*sample)==[]
    assert ranked_keywords({'x':{'recent_growth':None},'y':{'recent_growth':float('nan')}})==[]


def test_subtype_color_filter_and_zip_not_down(sample):
    rows=choose_products(*sample,'아우터',subtype='경량패딩',colors=['Black','Light Beige'])
    assert rows.article_id.tolist()==['0000000001','0000000002']


def test_category_question():
    assert parse_category_review('아우터로 할게. 어떤 종류의 아우터가 좋을까?')=='아우터'


def test_natural_selection(sample):
    opts=build_options('아우터', {'경량패딩':{'recent_growth':.2}},*sample)
    assert parse_selection('경량패딩으로 갈게. 어떤 색상이 좋아?',opts)=={'subtype':'경량패딩','colors':[]}
    assert parse_selection('좋아 경량패딩으로 갈게 블랙이랑 라이트 베이지로. 그러면 무신사 후기 참고해서 공통 소구점 좀 찾아줄래?',opts)=={'subtype':'경량패딩','colors':['Black','Light Beige']}
    assert parse_selection('경량패딩으로 갈게. 추천 색상으로 할게',opts)['colors']==['Black','Light Beige']
    assert parse_selection('경량패딩으로 갈게 하지 마',opts) is None
    with pytest.raises(ValueError): parse_selection('경량패딩으로 갈게. 블랙이랑 빨강으로 할게',opts)


def test_approval_uses_selected_type_not_market_top(sample):
    rows=choose_products(*sample,'아우터',subtype='경량패딩',colors=['Black','Light Beige'])
    rows['selected_subtype']='경량패딩'; rows['keyword_match_verified']=True
    run={'review_category':'아우터','subtype_flow':True,'selected_subtype':'경량패딩','selected_colors':['Black','Light Beige'],'verified_candidate_ids':rows.article_id.tolist(),'verified_candidate_rows':rows.to_dict('records'),'category_market':{'category':'아우터','theme_candidate':'코트'}}
    assert validated_updates(run,'아우터')['theme']=='경량패딩'
    with pytest.raises(ValueError): validated_updates(run,'아우터',['0000000001'])
    run['verified_candidate_rows'][0]['keyword_match_verified']=False
    with pytest.raises(ValueError): validated_updates(run,'아우터')


def test_new_csv_is_discovered_and_ranked(tmp_path, monkeypatch, sample):
    from agent_system.common_tools.external_data import trend_files
    from shared_analysis.market.category_recommendation import summarize_naver
    from shared_analysis.market.category_comparison import KEYWORD_CATEGORY
    monkeypatch.setenv('CART_SIGNAL_NAVER_DIR', str(tmp_path))
    dates = pd.date_range('2026-09-07', periods=8, freq='7D')
    pd.DataFrame({'날짜':dates,'경량패딩':[40]*4+[50]*4}).to_csv(tmp_path/'first.csv',index=False)
    def options():
        frame=trend_files.load_naver()
        metrics=summarize_naver(frame,[{'naver_keywords':frame.keyword.unique().tolist()}], KEYWORD_CATEGORY)
        return build_options('아우터',metrics,*sample)
    assert options()[0]['keyword']=='경량패딩'
    pd.DataFrame({'날짜':dates,'코트':[40]*4+[60]*4}).to_csv(tmp_path/'second.csv',index=False)
    assert options()[0]['keyword']=='코트'
