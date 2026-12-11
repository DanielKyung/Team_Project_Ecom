"""R42.7: 연령 조건의 실제 SQL 전파 및 일치 검사. 사용자 DB 호출 없음."""
import pytest
from agent_system.tools.targeting import audience_tools as audience
from agent_system.tools.campaign import audience_analysis_scope as scope
from test_cart_campaign_month_workflow import plan, synthetic_db

@pytest.mark.parametrize('text,expected', [('20~30대',(20,39)),('30대',(30,39)),('40대',(40,49)),('25~35세',(25,35)),('50대 이상',(50,120)),('전체 연령',(0,120))])
def test_parse_and_bridge(text,expected):
    from agent_system.tools.campaign.workflow_bridge import parse_scope
    result=parse_scope(text+' 온라인 고객')
    assert (result['age_min'],result['age_max'])==expected
    assert tuple(audience.parse_age(text).values())==expected

@pytest.mark.parametrize('text,expected', [('20~30대',5),('50대',10),('50대 이상',10),('전체 연령',15)])
def test_real_sql_category_type_product(plan,synthetic_db,text,expected):
    from agent_system.common_tools.local_data.category_sales import category_sales
    from agent_system.tools.campaign.period_context import build_period_product_result
    from agent_system.tools.campaign.product_selection_tools import build_verified_step8
    age=audience.parse_age(text); p=scope.bind_plan(plan,age)
    result=category_sales(period_plan=p)
    assert next(r['purchases'] for r in result['rows'] if r['category']=='아우터')==expected
    detail=build_period_product_result('아우터',p,True)
    assert detail['period_comparison']['core_purchases']==expected
    assert detail['subtype_inventory']['경량패딩']['purchases']==expected
    products=build_verified_step8('아우터',subtype='경량패딩',period_plan=p)
    assert products['dataframe'].winter_online_purchases.sum()==expected
    assert set(products['dataframe'].analysis_age_min)=={age['age_min']}
    assert audience.label(age) in products['final_answer']
    assert synthetic_db[0][1][1:3]==list(age.values())
    assert synthetic_db[-1][1][:2]==list(age.values())

def test_mismatch_fails_closed(plan):
    age=audience.parse_age('40대'); p=scope.bind_plan(plan,age)
    with pytest.raises(ValueError,match='새 분석'): scope.bind_plan(p,audience.parse_age('30대'))
    with pytest.raises(ValueError,match='새 분석'): scope.run_scope({'period_plan':p,'request':'30대 고객'})
    assert scope.run_scope({'period_plan':p,'request':'40대 고객'})==age
    assert scope.report_label({'period_plan':p})=='40~49세'

def test_month_week_queries_receive_scope(plan,synthetic_db):
    from agent_system.tools.campaign.purchase_evidence_tools import load_monthly_purchases, load_aligned_weekly_purchases
    p=scope.bind_plan(plan,audience.parse_age('50대'))
    # SQLite는 DuckDB DATE CAST와 동작이 달라 집계 결과가 아니라 실제 바인딩을 검증한다.
    for fn in (load_monthly_purchases,load_aligned_weekly_purchases):
        before=len(synthetic_db)
        try: fn(p)
        except (ValueError,AttributeError): pass
        assert len(synthetic_db)==before+1
        sql,args=synthetic_db[-1]
        assert 'c.age BETWEEN ? AND ?' in sql and args[:2]==[50,59]

def test_product_approval_rejects_wrong_age(plan,synthetic_db):
    from agent_system.tools.campaign.product_selection_tools import build_verified_step8
    from agent_system.tools.campaign.category_approval import validated_updates
    p=scope.bind_plan(plan,audience.parse_age('50대'))
    rows=build_verified_step8('아우터',subtype='경량패딩',period_plan=p)['product_result']['search_products']['rows']
    run={'request':'50대 고객','period_plan':p,'review_category':'아우터','verified_candidate_ids':[r['article_id'] for r in rows],'verified_candidate_rows':rows}
    assert validated_updates(run,'아우터')['products']
    rows[0]['analysis_age_min']=20
    with pytest.raises(ValueError,match='연령'): validated_updates(run,'아우터')
