import pandas as pd
from shared_analysis.market.price_quality import analyze_metrics, render_metrics


def test_metrics_separate_prices_and_review_counts():
    p = pd.DataFrame([dict(item_id='1', price=80, best_price=70, original_price=100, discount_rate=20, rating=4.5, review_count=100), dict(item_id='2', price=100, best_price=90, original_price=200, discount_rate=40, rating=6, review_count=20)])
    r = pd.DataFrame([dict(item_id='1', review_id='a'), dict(item_id='1', review_id='a'), dict(item_id='3', review_id='b')])
    e = analyze_metrics(p, r)
    assert e['metrics']['price']['median'] == 90
    assert e['metrics']['best_price']['median'] == 80
    assert e['metrics']['rating']['valid'] == 1
    assert e['metrics']['review_count']['sum'] == 120
    assert e['linked_reviews'] == 1
    assert e['discount_check'] == {'comparable': 2, 'difference_over_1pp': 1}
    assert '수집·연결 리뷰 1건' in '\n'.join(render_metrics(e))


def test_missing_and_invalid_are_not_zero():
    e = analyze_metrics(pd.DataFrame({'item_id':['1','1','2'], 'price':[0,100,-1], 'discount_rate':[0,0,101]}))
    assert e['sample_products'] == 2
    assert e['metrics']['price']['median'] is None
    assert e['metrics']['discount_rate']['median'] == 0
    assert e['metrics']['rating']['missing_or_invalid'] == 2
    assert e['linked_reviews'] is None


def test_empty_sample():
    e = analyze_metrics(pd.DataFrame(columns=['item_id']))
    assert e['sample_products'] == 0
    assert e['metrics']['price']['valid'] == 0
    assert render_metrics(e)
