"""V4.23: 승인 콘텐츠와 저장된 시장 근거만 문서에 옮기는지 검증."""
import json

from agent_system.tools.reporting.builders import _approved_copy_blocks, _cross_evidence_blocks, _market_detail_blocks, build_campaign_report
from agent_system.tools.reporting.document import Paragraph, Table


def _data():
    aid = '0775825001'
    campaign = {'values': {
        'category': '아우터', 'subtype': '경량패딩', 'theme': '아우터 컬렉션',
        'colors': ['Black'], 'products': aid,
        'page': json.dumps({'headline': '겨울, 나다운 실루엣',
                            'subcopies': ['블랙으로 완성하는 겨울의 워드로브.', '일상의 컬러를 만나보세요.'],
                            'keywords': ['윈터 워드로브', '컬러 스타일링', '아우터 큐레이션',
                                         '상품별 디테일', '데일리 무드']}, ensure_ascii=False),
        'selling_points': json.dumps({'points': ['색상별 스타일링 선택']}, ensure_ascii=False),
    }}
    stats = {'sample_products': 1, 'metrics': {
        key: {'median': 156800, 'q1': 120000, 'q3': 178000, 'valid': 1}
        for key in ('price', 'best_price', 'original_price', 'discount_rate', 'rating', 'review_count')},
        'discount_check': {'comparable': 1, 'difference_over_1pp': 0},
        'linked_reviews': 2, 'items_with_linked_reviews': 1, 'note': '수집 표본의 기술통계'}
    run = {'verified_candidate_rows': [{'article_id': aid, 'prod_name': 'Judge Judy Padded',
            'colour_group_name': 'Black', 'winter_online_purchases': 285}],
           'category_market': {'category': '아우터', 'ranked_evidence': {
                'total_products': 1, 'eligible_products': 1, 'related_products': 1,
                'related_reviews': 2, 'market_metrics': stats,
                'aspects': [{'label': '색감', 'mentions': 1, 'denominator': 2}]}},
           'campaign_summary': {'cross_evidence': [{
                'cross_verified': True, 'label': '색상별 스타일링 선택',
                'hm_matched_ids': [aid], 'scope': 'common',
                'musinsa_aspect': '색감', 'musinsa_mentions': 1,
                'musinsa_related_reviews': 2}]}}
    return run, campaign


def _content(doc):
    text = []
    for section in doc.sections:
        text.append(section.heading)
        for block in section.blocks:
            if isinstance(block, Paragraph):
                text.append(block.text)
            elif isinstance(block, Table):
                text.extend(str(v) for row in block.rows for v in row)
    return '\n'.join(text)


def test_approved_copy_set_and_saved_market_evidence_in_report():
    run, campaign = _data()
    report = build_campaign_report(campaign, run, [])
    content = _content(report)
    assert '겨울, 나다운 실루엣' in content
    assert '블랙으로 완성하는 겨울의 워드로브.' in content
    assert '일상의 컬러를 만나보세요.' in content
    assert '윈터 워드로브 · 컬러 스타일링' in content
    assert '3.4 관련 상품 가격·할인·평점·리뷰 통계' in content
    assert '표시 가격 중앙값' in content
    assert '3.5 관련 상품 수집 리뷰 관심 표현' in content
    assert '5.2 H&M × 무신사 소구점 교차 근거' in content
    assert '0775825001' in content
    assert '6.6 발송 전 검증' in content
    assert '285건' in content


def test_cross_evidence_does_not_leak_other_run_product():
    run, _ = _data()
    run['campaign_summary']['cross_evidence'][0]['hm_matched_ids'] = ['0999999999']
    assert _cross_evidence_blocks(run, ['0775825001']) == []


def test_no_invented_market_or_copy_fields():
    assert _market_detail_blocks({}) == []
    content = _approved_copy_blocks({'headline': '승인 헤드라인'})
    assert len(content) == 2
    assert '서브 카피' not in '\n'.join(x.text for x in content)


def test_cross_requires_valid_review_denominator():
    run, _ = _data()
    run['campaign_summary']['cross_evidence'][0]['musinsa_related_reviews'] = 0
    assert _cross_evidence_blocks(run, ['0775825001']) == []
