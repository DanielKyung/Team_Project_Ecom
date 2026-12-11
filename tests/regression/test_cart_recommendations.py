"""V4.19: 추천 근거·색상/유형 중복·미수집 키워드의 순수 로직 검증."""
import pandas as pd
from agent_system.tools.campaign.subtype_selection import build_inventory, review_options, guide
from shared_analysis.market.category_recommendation import recommend_with_evidence


def _sample():
    base = dict(product_type_name='Jacket', garment_group_name='Outdoor', index_group_name='Ladieswear')
    rows = [
        ('1','a','Lightweight padded jacket','Black',50),
        ('2','a','Lightweight padded jacket','Black',10),
        ('3','b','Lightweight padded jacket','Greenish Khaki',25),
        ('4','c','Padded coat','Beige',100),
        ('5','d','Lightweight padded jacket','Unknown',7),
    ]
    articles = pd.DataFrame([dict(base, article_id=i, product_code=p, prod_name=n, detail_desc=n,
                                  colour_group_name=c) for i,p,n,c,v in rows])
    purchases = pd.DataFrame([{'article_id':i,'winter_online_purchases':v,'winter_online_customers':1}
                              for i,p,n,c,v in rows])
    return articles, purchases


def test_color_counts_and_unknown_are_separate():
    inventory = build_inventory('아우터', *_sample())
    lightweight = inventory['경량패딩']
    assert lightweight['purchases'] == 92
    assert lightweight['article_count'] == 4
    assert lightweight['unknown_color_purchases'] == 7
    assert lightweight['colors'][0] == {'name':'Black', 'purchases':60, 'article_count':2,
                                         'purchase_share_percent':65.22}
    assert lightweight['colors'][1]['purchases'] == 25


def test_subtypes_overlap_but_do_not_get_added_as_market_total():
    inventory = build_inventory('아우터', *_sample())
    assert inventory['경량패딩']['purchases'] == 92
    assert inventory['패딩']['purchases'] == 192
    assert inventory['재킷']['purchases'] == 92
    assert inventory['경량패딩']['overlap_possible'] is True
    assert '유형별 구매 건수를 더해 전체 매출로 해석하지 않습니다' in guide(
        review_options('아우터', {}, inventory))


def test_naver_missing_does_not_mean_negative():
    rows=[{'category':'아우터','hm_purchases':10,'hm_product_count':2},
          {'category':'니트·스웨터','hm_purchases':20,'hm_product_count':4}]
    out=recommend_with_evidence(rows, {'경량패딩':{'category':'아우터','recent_growth':.2,'growth_percent':20}}, {})
    assert [r['category'] for r in out] == ['아우터', '니트·스웨터']
    assert out[1]['naver_observed_keyword_count'] == 0
    assert '키워드 없음' in out[1]['naver_evidence_status']
    assert '관심도가 낮다는 의미 아님' in ' '.join(out[1]['reasons'])


def test_non_finite_growth_is_not_positive():
    rows=[{'category':'아우터','hm_purchases':10,'hm_product_count':1}]
    for bad in [float('nan'),float('inf'),float('-inf'),None]:
        out=recommend_with_evidence(rows, {'경량패딩':{'category':'아우터','recent_growth':bad}}, {})
        assert not out[0]['recent_positive_signal']
        assert out[0]['naver_observed_keyword_count'] == 0


def test_primary_and_reference_separate_and_color_counts_labeled():
    inv=build_inventory('아우터',*_sample())
    options=review_options('아우터',{'경량패딩':{'category':'아우터','recent_growth':.3}}, inv)
    assert options[0]['keyword']=='경량패딩'
    assert options[0]['evidence_level']=='naver_hm'
    assert options[1]['evidence_level']=='hm_only'
    output=guide(options)
    assert '거래 확인 상품 4개' in output
    assert '색상 미상 구매: 7건' in output
    assert '네이버 상승 근거 없음/미수집' in output
    assert '색상별 과거 구매(상품 수):' not in output
